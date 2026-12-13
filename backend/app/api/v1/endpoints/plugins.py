"""插件：市场、上传、审核、安装、配置。

一个插件就是 ``PLUGIN_DIR/<slug>/`` 目录，里面有 ``manifest.json`` 和代码。
运行方式由 manifest 的 ``runtime`` 决定（process / http / container），
具体执行在 ``app/services/plugin_runtime.py``，这里只负责生命周期与元数据。
"""
from __future__ import annotations

import io
import ipaddress
import json
import logging
import re
import shutil
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import settings
from app.db.base import get_db
from app.models.bot import Bot
from app.models.plugin import (
    Plugin,
    PluginFeedback,
    PluginInstall,
    PluginRating,
    PluginStatus,
)
from app.models.user import User
from app.schemas.plugin import (
    FeedbackIn,
    FeedbackOut,
    FeedbackReplyIn,
    InstallCreate,
    InstallOut,
    InstallUpdate,
    MyRatingOut,
    PluginDetail,
    PluginListOut,
    PluginOptionItem,
    PluginOptionsIn,
    PluginOptionsOut,
    PluginOut,
    RatingIn,
    RatingOut,
    RatingSummary,
)
from app.services.plugin_runtime import (
    MANIFEST_FILE,
    load_manifest,
    log_buffer,
    plugin_root,
    reset_instance,
    shutdown_all as shutdown_plugins,
)

logger = logging.getLogger(__name__)
router = APIRouter()

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_FILES = 500


def _status_value(value) -> str:
    return value.value if hasattr(value, "value") else str(value or "reviewing")


def _loads(raw, default):
    if raw is None:
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        value = json.loads(raw)
        return value if isinstance(value, type(default)) else default
    except (TypeError, ValueError):
        return default


def _to_out(row: Plugin) -> PluginOut:
    return PluginOut(
        id=row.id,
        name=row.name,
        slug=getattr(row, "slug", None),
        author=row.author,
        version=row.version or "1.0.0",
        description=row.description,
        icon=row.icon,
        category=getattr(row, "category", None) or "general",
        tags=getattr(row, "tags", None),
        runtime=getattr(row, "runtime", None) or "process",
        entry=getattr(row, "entry", None),
        endpoint=getattr(row, "endpoint", None),
        permissions=_loads(getattr(row, "permissions", None), []),
        status=_status_value(row.status),
        price=row.price or 0.0,
        is_free=bool(row.is_free),
        official=bool(getattr(row, "official", False)),
        install_count=row.install_count or 0,
        rating=row.rating or 0.0,
        rating_count=row.rating_count or 0,
        created_at=row.created_at,
    )


async def _owned_bot(bot_id: int, user: User, db: AsyncSession) -> Bot:
    bot = (
        await db.execute(select(Bot).where(Bot.id == bot_id, Bot.user_id == user.id))
    ).scalar_one_or_none()
    if bot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="机器人不存在")
    return bot


# ---------------------------------------------------------------- 运行时说明


@router.get("/runtimes")
async def runtimes(current_user: User = Depends(get_current_user)):
    """三种插件运行方式，给上传页/市场页做说明。"""
    return {
        "items": [
            {
                "runtime": "process",
                "name": "子进程（推荐）",
                "desc": "平台拉起你的脚本，stdio 行分隔 JSON 一问一答。可写 Python / Node，能用本地依赖。",
                "manifest": {
                    "runtime": "process",
                    "entry": "main.py",
                    "command": ["python", "main.py"],
                },
            },
            {
                "runtime": "http",
                "name": "HTTP 声明式",
                "desc": "插件自己托管服务，平台 POST 过去。适合跨机部署、多机器人共用。",
                "manifest": {
                    "runtime": "http",
                    "endpoint": "https://your-plugin.example.com/hook",
                },
            },
            {
                "runtime": "container",
                "name": "容器隔离（预留）",
                "desc": "每个插件一个容器，最强隔离，冷启动与运维成本最高。",
                "manifest": {"runtime": "container"},
            },
        ],
        "protocol": {
            "request": {
                "id": "uuid",
                "type": "message",
                "bot": {"appid": "1020xxxx", "name": "我的机器人", "id": 1},
                "config": "安装时用户填的配置",
                "event": {
                    "type": "message",
                    "scene": "group|c2c|channel",
                    "event_type": "GROUP_AT_MESSAGE_CREATE",
                    "content": "用户发的话",
                    "msg_id": "...",
                    "group_openid": "...",
                    "user_openid": "...",
                    "author": "昵称",
                },
            },
            "response": {
                "id": "uuid",
                "reply": {"kind": "text|markdown|card|ark|media", "content": "回复内容"},
            },
            "note": "reply 为 null 表示「这条不处理」，交给下一个插件",
        },
    }


# ---------------------------------------------------------------- 市场


@router.get("/market", response_model=PluginListOut)
async def market(
    query: str | None = None,
    category: str | None = None,
    skip: int = 0,
    limit: int = Query(40, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    """只看已上架的插件。"""
    cond = [Plugin.status == PluginStatus.ONLINE]
    if query:
        cond.append(Plugin.name.ilike(f"%{query}%"))
    if category and category != "all":
        cond.append(Plugin.category == category)

    total = (await db.execute(select(func.count(Plugin.id)).where(*cond))).scalar_one()
    rows = (
        await db.execute(
            select(Plugin)
            .where(*cond)
            .order_by(Plugin.install_count.desc(), Plugin.id.desc())
            .offset(skip)
            .limit(limit)
        )
    ).scalars().all()
    return PluginListOut(total=total, items=[_to_out(r) for r in rows])


@router.get("/market/{plugin_id}", response_model=PluginDetail)
async def market_detail(
    plugin_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(Plugin, plugin_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="插件不存在")

    base = _to_out(row)
    installed_on = (
        await db.execute(
            select(PluginInstall.bot_id)
            .join(Bot, Bot.id == PluginInstall.bot_id)
            .where(PluginInstall.plugin_id == row.id, Bot.user_id == current_user.id)
        )
    ).scalars().all()

    return PluginDetail(
        **base.model_dump(),
        manifest=_loads(getattr(row, "manifest_json", None), {}),
        config_schema=_loads(row.config_schema, {}),
        installed_on=list(installed_on),
    )


# ---------------------------------------------------------------- 上传


def _safe_extract(archive: zipfile.ZipFile, dest: Path) -> None:
    """防 zip slip + 限数量，别让一个压缩包把服务器写穿。"""
    infos = archive.infolist()
    if len(infos) > MAX_FILES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f"压缩包文件数超过 {MAX_FILES}"
        )

    root = dest.resolve()
    for info in infos:
        target = (dest / info.filename).resolve()
        if root != target and root not in target.parents:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"压缩包包含非法路径：{info.filename}",
            )
    archive.extractall(dest)


def _locate_manifest_dir(extract_dir: Path) -> Path:
    """manifest.json 可能在根目录，也可能在唯一的子目录里。"""
    if (extract_dir / MANIFEST_FILE).is_file():
        return extract_dir
    for folder in extract_dir.iterdir():
        if folder.is_dir() and (folder / MANIFEST_FILE).is_file():
            return folder
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=f"插件包里没有找到 {MANIFEST_FILE}",
    )


@router.post("/upload", response_model=PluginDetail, status_code=status.HTTP_201_CREATED)
async def upload_plugin(
    file: UploadFile = File(..., description="插件 zip，含 manifest.json"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not (file.filename or "").lower().endswith(".zip"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="只接受 .zip")

    raw = await file.read()
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="插件包超过 20MB")

    root = plugin_root()
    staging = root / f".staging-{current_user.id}-{int(datetime.utcnow().timestamp())}"
    staging.mkdir(parents=True, exist_ok=True)

    try:
        try:
            archive = zipfile.ZipFile(io.BytesIO(raw))
        except zipfile.BadZipFile as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="不是有效的 zip 文件"
            ) from exc

        _safe_extract(archive, staging)
        plugin_dir = _locate_manifest_dir(staging)

        try:
            manifest = load_manifest(plugin_dir)
        except (json.JSONDecodeError, ValueError, FileNotFoundError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=f"manifest.json 不合法：{exc}"
            ) from exc

        slug = manifest.id
        existing = (
            await db.execute(select(Plugin).where(Plugin.slug == slug))
        ).scalar_one_or_none()
        if existing is not None and existing.author_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"插件标识 {slug} 已被其他开发者占用",
            )

        target = root / slug
        if target.exists():
            shutil.rmtree(target)
        shutil.move(str(plugin_dir), str(target))

        config_schema = manifest.config_schema or {}
        payload = dict(
            name=manifest.name,
            slug=slug,
            author=current_user.username,
            author_id=current_user.id,
            version=manifest.version,
            description=manifest.description or (existing.description if existing else None),
            zip_url=f"local://{slug}",
            config_schema=json.dumps(config_schema, ensure_ascii=False),
            runtime=manifest.runtime,
            entry=manifest.entry,
            endpoint=manifest.endpoint or None,
            manifest_json=json.dumps(
                {
                    "id": manifest.id,
                    "name": manifest.name,
                    "version": manifest.version,
                    "runtime": manifest.runtime,
                    "entry": manifest.entry,
                    "endpoint": manifest.endpoint,
                    "description": manifest.description,
                    "permissions": manifest.permissions,
                    "triggers": manifest.triggers,
                },
                ensure_ascii=False,
            ),
            permissions=json.dumps(manifest.permissions, ensure_ascii=False),
            category=manifest.triggers.get("category") or "general",
            status=PluginStatus.REVIEWING,
        )

        if existing is None:
            row = Plugin(**payload, install_count=0, download_count=0,
                         rating=0.0, rating_count=0, is_free=True, price=0.0)
            db.add(row)
        else:
            row = existing
            for key, value in payload.items():
                setattr(row, key, value)

        await db.commit()
        await db.refresh(row)

        base = _to_out(row)
        return PluginDetail(
            **base.model_dump(),
            manifest=_loads(getattr(row, "manifest_json", None), {}),
            config_schema=config_schema,
            installed_on=[],
        )
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


@router.post("/{plugin_id}/review", response_model=PluginOut)
async def submit_review(
    plugin_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """把插件重新提交审核（管理员通过后才会上架）。"""
    row = await db.get(Plugin, plugin_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="插件不存在")
    if row.author_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="只能提交自己的插件")
    if row.status == PluginStatus.ONLINE:
        return _to_out(row)

    row.status = PluginStatus.REVIEWING
    await db.commit()
    await db.refresh(row)
    return _to_out(row)


@router.get("/my", response_model=PluginListOut)
async def my_plugins(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(Plugin).where(Plugin.author_id == current_user.id).order_by(Plugin.id.desc())
        )
    ).scalars().all()
    return PluginListOut(total=len(rows), items=[_to_out(r) for r in rows])


# ---------------------------------------------------------------- 安装


@router.get("/installed", response_model=list[InstallOut])
async def installed(
    bot_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_bot(bot_id, current_user, db)
    rows = (
        await db.execute(
            select(PluginInstall, Plugin)
            .join(Plugin, Plugin.id == PluginInstall.plugin_id)
            .where(PluginInstall.bot_id == bot_id)
            .order_by(PluginInstall.id.desc())
        )
    ).all()

    out = []
    for install, plugin in rows:
        slug = getattr(plugin, "slug", None) or f"plugin-{plugin.id}"
        out.append(
            InstallOut(
                id=install.id,
                bot_id=install.bot_id,
                plugin_id=install.plugin_id,
                plugin_name=plugin.name,
                plugin_slug=slug,
                runtime=getattr(plugin, "runtime", None) or "process",
                config=_loads(install.config_json, {}),
                enabled=bool(install.enabled),
                auto_update=bool(install.auto_update),
                installed_version=install.installed_version,
                installed_at=install.installed_at,
                manifest_ok=(plugin_root() / slug / MANIFEST_FILE).is_file(),
            )
        )
    return out


@router.post("/install", response_model=InstallOut, status_code=status.HTTP_201_CREATED)
async def install_plugin(
    payload: InstallCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await _owned_bot(payload.bot_id, current_user, db)
    plugin = await db.get(Plugin, payload.plugin_id)
    if plugin is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="插件不存在")
    if plugin.status != PluginStatus.ONLINE and plugin.author_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="该插件尚未上架")

    # 套餐的插件数量上限（0 表示不限）；本地 DEBUG 不拦，生产才生效
    from app.services import plans as plan_service

    plan, _sub = await plan_service.plan_of(db, current_user.id)
    if plan is None:
        plan = await plan_service.free_plan(db)
    plugin_limit = int(getattr(plan, "plugin_limit", 0) or 0) if plan else 0
    is_admin = getattr(current_user.role, "value", current_user.role) == "admin"
    if settings.PLAN_ENFORCE_LIMITS and not settings.DEBUG and plugin_limit > 0 and not is_admin:
        owned_bots = (
            await db.execute(select(Bot.id).where(Bot.user_id == current_user.id))
        ).scalars().all()
        installed = 0
        if owned_bots:
            installed = int(
                (
                    await db.execute(
                        select(func.count(PluginInstall.id)).where(
                            PluginInstall.bot_id.in_(owned_bots)
                        )
                    )
                ).scalar_one()
                or 0
            )
        if installed >= plugin_limit:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"当前套餐（{plan.name}）最多安装 {plugin_limit} 个插件，"
                    "可以在「账户 → 套餐」里升级后再安装"
                ),
            )
    existing = (
        await db.execute(
            select(PluginInstall).where(
                PluginInstall.bot_id == bot.id, PluginInstall.plugin_id == plugin.id
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="已经装过这个插件了")

    row = PluginInstall(
        bot_id=bot.id,
        plugin_id=plugin.id,
        config_json=json.dumps(payload.config, ensure_ascii=False),
        enabled=True,
        auto_update=False,
        installed_version=plugin.version,
    )
    db.add(row)
    plugin.install_count = (plugin.install_count or 0) + 1
    await db.commit()
    await db.refresh(row)

    # 新安装的 id 可能是被删记录腾出来的（SQLite 复用 rowid）：
    # 先把上一条安装留下的运行时进程与日志清掉，否则新手机会答旧插件的话
    await reset_instance(row.id)
    log_buffer.clear(row.id)

    return InstallOut(
        id=row.id,
        bot_id=row.bot_id,
        plugin_id=row.plugin_id,
        plugin_name=plugin.name,
        plugin_slug=getattr(plugin, "slug", None),
        runtime=getattr(plugin, "runtime", None) or "process",
        config=payload.config,
        enabled=True,
        auto_update=False,
        installed_version=row.installed_version,
        installed_at=row.installed_at,
        manifest_ok=True,
    )


@router.patch("/installed/{install_id}", response_model=InstallOut)
async def update_install(
    install_id: int,
    payload: InstallUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(PluginInstall, install_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未安装该插件")
    await _owned_bot(row.bot_id, current_user, db)
    plugin = await db.get(Plugin, row.plugin_id)

    if payload.config is not None:
        row.config_json = json.dumps(payload.config, ensure_ascii=False)
    if payload.enabled is not None:
        row.enabled = payload.enabled
    if payload.auto_update is not None:
        row.auto_update = payload.auto_update

    await db.commit()
    await db.refresh(row)

    slug = getattr(plugin, "slug", None) if plugin else None
    return InstallOut(
        id=row.id,
        bot_id=row.bot_id,
        plugin_id=row.plugin_id,
        plugin_name=plugin.name if plugin else None,
        plugin_slug=slug,
        runtime=(getattr(plugin, "runtime", None) or "process") if plugin else "process",
        config=_loads(row.config_json, {}),
        enabled=bool(row.enabled),
        auto_update=bool(row.auto_update),
        installed_version=row.installed_version,
        installed_at=row.installed_at,
        manifest_ok=bool(slug) and (plugin_root() / slug / MANIFEST_FILE).is_file(),
    )


@router.delete("/installed/{install_id}", status_code=status.HTTP_204_NO_CONTENT)
async def uninstall(
    install_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(PluginInstall, install_id)
    if row is None:
        return
    await _owned_bot(row.bot_id, current_user, db)

    plugin = await db.get(Plugin, row.plugin_id)
    if plugin is not None:
        plugin.install_count = max(0, (plugin.install_count or 0) - 1)

    await db.delete(row)
    await db.commit()

    # 清掉可能还活着的子进程，避免卸载后仍在吃内存
    await shutdown_plugins()


# ---------------------------------------------------------------- 配置项候选值
#
# 有些配置项的可选值不在插件里，而在插件要连的那个服务上（最典型的是「模型名」：
# 先填 API Key，再让用户从这家站点的模型列表里挑）。平台的做法是让 manifest 自己
# 声明怎么取，由后端代理请求 —— 浏览器直连第三方接口会被 CORS 和 key 泄露卡死。
#
# manifest 里的声明（properties.<字段>.x-options）：
#
#   {
#     "endpoints": [
#       {"when": "api_key", "url": "{api_base}/v1/models",
#        "auth": "Bearer {api_key}", "items": "data[].id"},
#       {"url": "{api_base}/api/pricing", "items": "data[].model_name"}
#     ],
#     "limit": 300
#   }
#
# 按顺序尝试：`when` 指向的字段为空就跳过；URL 里 {字段} 用当前配置草稿替换；
# `items` 是极简取值路径（`data[].id` = 取 data 数组每个元素的 id）。

OPTIONS_TIMEOUT = 8.0
OPTIONS_MAX_BYTES = 2 * 1024 * 1024
OPTIONS_LIMIT = 500

_PLACEHOLDER = re.compile(r"\{([A-Za-z0-9_]+)\}")


def _norm_base_url(value: str) -> str:
    """把用户粘进来的 Base URL 归一化：去尾斜杠、剥掉多余的 `/v1`。

    URL 模板里已经写好了 `/v1/models`，用户填 `https://x.com/v1/` 时不处理
    就会拼成 `/v1/v1/models` —— 这是这类插件最常见的踩坑点。
    """
    value = (value or "").strip()
    if not value.lower().startswith(("http://", "https://")):
        return value
    value = value.rstrip("/")
    if value.lower().endswith("/v1"):
        value = value[:-3].rstrip("/")
    return value


def _render_tpl(template: str, config: dict) -> str:
    """把 `{api_base}` 这类占位符换成配置里的值；取不到就留空，让上层判空。

    值是 URL 形态时按 Base URL 规则归一化（`{api_key}` 这种不是 URL，原样替换）。
    """

    def repl(match: re.Match) -> str:
        value = config.get(match.group(1))
        return "" if value is None else _norm_base_url(str(value))

    return _PLACEHOLDER.sub(repl, str(template or ""))


def _squeeze_slashes(url: str) -> str:
    """合并路径里的重复斜杠，但别动 `https://` 里的那两个。"""
    scheme, mark, rest = url.partition("://")
    if not mark:
        return re.sub(r"/{2,}", "/", url)
    squeezed = re.sub(r"/{2,}", "/", rest)
    return f"{scheme}://{squeezed}"


def _pick_values(data, path: str) -> list[str]:
    """从任意 JSON 里按 `data[].id` 这种路径取出一串标量值。"""
    nodes: list = [data]
    for part in [p for p in str(path or "").split(".") if p]:
        is_list = part.endswith("[]")
        key = part[:-2] if is_list else part
        nxt: list = []
        for node in nodes:
            value = node
            if key:
                if isinstance(value, dict):
                    value = value.get(key)
                elif isinstance(value, list) and key.isdigit():
                    index = int(key)
                    value = value[index] if index < len(value) else None
                else:
                    value = None
            if value is None:
                continue
            if is_list:
                if isinstance(value, list):
                    nxt.extend(value)
            else:
                nxt.append(value)
        nodes = nxt
        if not nodes:
            return []
    return [str(n) for n in nodes if isinstance(n, (str, int, float)) and not isinstance(n, bool)]


def _url_problem(url: str) -> str:
    """返回拒绝原因，空串表示通过。"""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return "只支持 http/https"
    host = (parsed.hostname or "").lower()
    if not host:
        return "地址里没有域名"
    if host in ("localhost", "localhost.localdomain") or host.endswith(".local"):
        return "不允许指向本机"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return ""  # 域名交给系统解析：插件本来就能出网，这里只挡明显的本机/内网 IP
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
        return "不允许指向内网地址"
    return ""


@router.post("/{plugin_id}/options", response_model=PluginOptionsOut)
async def plugin_field_options(
    plugin_id: int,
    payload: PluginOptionsIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """按 manifest 声明的 `x-options` 去第三方接口拉候选值。"""
    row = await _plugin_or_404(plugin_id, db)

    schema = _loads(getattr(row, "config_schema", None), {})
    slug = getattr(row, "slug", None) or f"plugin-{row.id}"
    try:
        # 以目录里的 manifest 为准（作者可能刚更新过 schema）
        schema = load_manifest(plugin_root() / slug).config_schema or schema
    except Exception:  # noqa: BLE001 - 目录没了就用库里那份
        pass

    properties = (schema or {}).get("properties") or {}
    spec = (properties.get(payload.field) or {}).get("x-options")
    if not isinstance(spec, dict):
        return PluginOptionsOut(
            field=payload.field, ok=False, error="这个配置项没有声明候选来源，直接填即可"
        )

    # 前端可能只提交用户改过的字段（新装的插件连 api_base 都没有），
    # 缺的先用 schema 里的 default 补齐 —— `api_base` 的含义本来就是「不填等于默认值」，
    # 不补的话会拼出 `/v1/models` 这种残地址，用户只看到一个莫名其妙的 404。
    config: dict = {
        key: (definition or {}).get("default")
        for key, definition in properties.items()
        if isinstance(definition, dict) and definition.get("default") not in (None, "")
    }
    for key, value in (payload.config or {}).items():
        if value not in (None, ""):
            config[key] = value

    endpoints = spec.get("endpoints")
    if not isinstance(endpoints, list):
        endpoints = [spec] if spec.get("url") else []
    try:
        limit = max(1, min(OPTIONS_LIMIT, int(spec.get("limit") or OPTIONS_LIMIT)))
    except (TypeError, ValueError):
        limit = OPTIONS_LIMIT

    last_error = ""
    async with httpx.AsyncClient(
        timeout=OPTIONS_TIMEOUT,
        trust_env=settings.HTTP_TRUST_ENV,
        follow_redirects=False,
    ) as client:
        for index, endpoint in enumerate(endpoints, start=1):
            if not isinstance(endpoint, dict):
                continue
            when = str(endpoint.get("when") or "").strip()
            if when and not str(config.get(when) or "").strip():
                last_error = f"先填 {when} 再拉取"
                continue

            url_template = str(endpoint.get("url") or "")
            missing = [
                name
                for name in _PLACEHOLDER.findall(url_template)
                if not str(config.get(name) or "").strip()
            ]
            if missing:
                last_error = "先填 " + "、".join(dict.fromkeys(missing)) + " 再拉取"
                continue

            url = _squeeze_slashes(_render_tpl(url_template, config))
            if not url:
                last_error = "地址为空（配置里缺了地址字段）"
                continue
            problem = _url_problem(url)
            if problem:
                last_error = f"{url}：{problem}"
                continue

            headers = {"Accept": "application/json", "User-Agent": "ypt-plugin-options/1.0"}
            auth = _render_tpl(endpoint.get("auth"), config).strip()
            if auth:
                headers["Authorization"] = auth

            try:
                response = await client.get(url, headers=headers)
            except Exception as exc:  # noqa: BLE001 - 第三方接口怎么挂都算"拉取失败"
                last_error = f"请求失败：{type(exc).__name__}"
                continue

            if response.status_code >= 400:
                snippet = response.text.strip().replace("\n", " ")[:120]
                last_error = f"HTTP {response.status_code}：{snippet or '空响应'}"
                continue
            if len(response.content) > OPTIONS_MAX_BYTES:
                last_error = "接口返回内容过大"
                continue
            try:
                data = response.json()
            except ValueError:
                last_error = "接口返回的不是 JSON"
                continue

            values = _pick_values(data, endpoint.get("items") or "data[].id")
            items: list[PluginOptionItem] = []
            seen: set[str] = set()
            for value in values:
                text = str(value).strip()
                if not text or text in seen:
                    continue
                seen.add(text)
                items.append(PluginOptionItem(label=text, value=text))
                if len(items) >= limit:
                    break

            if items:
                return PluginOptionsOut(
                    field=payload.field, ok=True, items=items, source=f"endpoint#{index}"
                )
            last_error = "接口里没取到候选值（检查 x-options.items 路径）"

    return PluginOptionsOut(
        field=payload.field, ok=False, error=last_error or "没有拉到候选值，直接手填即可"
    )


# ---------------------------------------------------------------- 评分与反馈
#
# 评分、反馈的准入条件都一样：**你得真的把这个插件装到自己某个机器人上**。
# 光路过看一眼就能打分，评分就废了。


async def _plugin_or_404(plugin_id: int, db: AsyncSession) -> Plugin:
    row = await db.get(Plugin, plugin_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="插件不存在")
    return row


async def _my_install(plugin_id: int, user: User, db: AsyncSession) -> PluginInstall | None:
    """当前用户是否有机器人装过这个插件；返回最早那条安装记录。"""
    return (
        (
            await db.execute(
                select(PluginInstall)
                .join(Bot, Bot.id == PluginInstall.bot_id)
                .where(PluginInstall.plugin_id == plugin_id, Bot.user_id == user.id)
                .order_by(PluginInstall.id.asc())
            )
        )
        .scalars()
        .first()
    )


async def _recalc_rating(plugin: Plugin, db: AsyncSession) -> None:
    """把 plugins 表上的平均分/评分人数重算一遍（调用方负责 commit）。"""
    scores = (
        (await db.execute(select(PluginRating.rating).where(PluginRating.plugin_id == plugin.id)))
        .scalars()
        .all()
    )
    count = len(scores)
    plugin.rating_count = count
    plugin.rating = round(sum(scores) / count, 1) if count else 0.0


def _rating_out(row: PluginRating, username: str | None) -> RatingOut:
    return RatingOut(
        id=row.id,
        plugin_id=row.plugin_id,
        user_id=row.user_id,
        username=username,
        rating=row.rating,
        comment=row.comment,
        created_at=row.created_at,
    )


def _feedback_out(
    row: PluginFeedback, plugin_name: str | None, username: str | None
) -> FeedbackOut:
    return FeedbackOut(
        id=row.id,
        plugin_id=row.plugin_id,
        plugin_name=plugin_name,
        user_id=row.user_id,
        username=username,
        title=row.title,
        content=row.content,
        status=row.status or "open",
        reply=row.reply,
        replied_at=row.replied_at,
        created_at=row.created_at,
    )


@router.post("/{plugin_id}/ratings", response_model=RatingOut)
async def rate_plugin(
    plugin_id: int,
    payload: RatingIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """打分：一人一插件只留一条，重复提交就是改分。"""
    plugin = await _plugin_or_404(plugin_id, db)
    if await _my_install(plugin.id, current_user, db) is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="安装后才能评分"
        )

    row = (
        await db.execute(
            select(PluginRating).where(
                PluginRating.plugin_id == plugin.id,
                PluginRating.user_id == current_user.id,
            )
        )
    ).scalar_one_or_none()

    if row is None:
        row = PluginRating(
            plugin_id=plugin.id,
            user_id=current_user.id,
            rating=payload.rating,
            comment=payload.comment or None,
        )
        db.add(row)
    else:
        row.rating = payload.rating
        row.comment = payload.comment or None

    await db.flush()
    await _recalc_rating(plugin, db)
    await db.commit()
    await db.refresh(row)
    return _rating_out(row, current_user.username)


@router.get("/{plugin_id}/ratings", response_model=RatingSummary)
async def plugin_ratings(plugin_id: int, db: AsyncSession = Depends(get_db)):
    """评分汇总：平均分 + 1-5 星分布 + 最新 20 条评论。"""
    plugin = await _plugin_or_404(plugin_id, db)
    rows = (
        await db.execute(
            select(PluginRating, User.username)
            .join(User, User.id == PluginRating.user_id)
            .where(PluginRating.plugin_id == plugin.id)
            .order_by(PluginRating.created_at.desc(), PluginRating.id.desc())
        )
    ).all()

    distribution = {star: 0 for star in range(1, 6)}
    total = 0
    for rating_row, _username in rows:
        score = rating_row.rating or 0
        if 1 <= score <= 5:
            distribution[score] += 1
        total += score

    count = len(rows)
    return RatingSummary(
        average=round(total / count, 1) if count else 0.0,
        count=count,
        distribution=distribution,
        items=[_rating_out(r, name) for r, name in rows[:20]],
    )


@router.delete("/{plugin_id}/ratings", status_code=status.HTTP_204_NO_CONTENT)
async def unrate_plugin(
    plugin_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """撤回自己的评分。"""
    plugin = await _plugin_or_404(plugin_id, db)
    row = (
        await db.execute(
            select(PluginRating).where(
                PluginRating.plugin_id == plugin.id,
                PluginRating.user_id == current_user.id,
            )
        )
    ).scalar_one_or_none()

    if row is not None:
        await db.delete(row)
        await db.flush()
    await _recalc_rating(plugin, db)
    await db.commit()
    return None


@router.get("/ratings/mine", response_model=list[MyRatingOut])
async def my_ratings(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """我给过的全部评分，带插件名，前端「我的评分」列表用。"""
    rows = (
        await db.execute(
            select(PluginRating, Plugin.name)
            .join(Plugin, Plugin.id == PluginRating.plugin_id)
            .where(PluginRating.user_id == current_user.id)
            .order_by(PluginRating.created_at.desc(), PluginRating.id.desc())
        )
    ).all()

    return [
        MyRatingOut(
            id=r.id,
            plugin_id=r.plugin_id,
            plugin_name=name,
            user_id=r.user_id,
            username=current_user.username,
            rating=r.rating,
            comment=r.comment,
            created_at=r.created_at,
        )
        for r, name in rows
    ]


@router.post("/feedbacks", response_model=FeedbackOut, status_code=status.HTTP_201_CREATED)
async def create_feedback(
    payload: FeedbackIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """给作者提问题反馈；同样要求装过这个插件。"""
    plugin = await _plugin_or_404(payload.plugin_id, db)
    install = await _my_install(plugin.id, current_user, db)
    if install is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="安装后才能提交反馈"
        )

    row = PluginFeedback(
        plugin_id=plugin.id,
        user_id=current_user.id,
        install_id=install.id,
        title=payload.title.strip(),
        content=payload.content.strip(),
        status="open",
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return _feedback_out(row, plugin.name, current_user.username)


@router.get("/feedbacks", response_model=list[FeedbackOut])
async def list_feedbacks(
    plugin_id: int | None = Query(None, description="不传则返回我全部插件的反馈"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """作者视角：只能看到自己开发的那些插件收到的反馈。"""
    cond = [Plugin.author_id == current_user.id]
    if plugin_id is not None:
        plugin = await _plugin_or_404(plugin_id, db)
        if plugin.author_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="只能查看自己插件的反馈"
            )
        cond.append(PluginFeedback.plugin_id == plugin.id)

    rows = (
        await db.execute(
            select(PluginFeedback, Plugin.name, User.username)
            .join(Plugin, Plugin.id == PluginFeedback.plugin_id)
            .join(User, User.id == PluginFeedback.user_id)
            .where(*cond)
            .order_by(PluginFeedback.created_at.desc(), PluginFeedback.id.desc())
        )
    ).all()

    return [_feedback_out(row, name, username) for row, name, username in rows]


@router.patch("/feedbacks/{feedback_id}", response_model=FeedbackOut)
async def reply_feedback(
    feedback_id: int,
    payload: FeedbackReplyIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """作者回复，回复完状态直接置 resolved。"""
    row = await db.get(PluginFeedback, feedback_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="反馈不存在")

    plugin = await db.get(Plugin, row.plugin_id)
    if plugin is None or plugin.author_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="只有插件作者能回复"
        )

    row.reply = payload.reply.strip()
    row.status = "resolved"
    row.replied_at = datetime.utcnow()
    await db.commit()
    await db.refresh(row)

    author = await db.get(User, row.user_id)
    return _feedback_out(row, plugin.name, author.username if author else None)
