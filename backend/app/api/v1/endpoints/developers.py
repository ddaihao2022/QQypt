"""开发者中心：SDK 下载、manifest 规范、运行时限制。

为什么后端要管这些
------------------
- **SDK 版本必须有唯一来源**：页面写「v1.0.0」但包里是 1.0.1 是最容易出的低级错误，
  所以版本从 `ypt_plugin.__version__` 读，下载包现场打包；
- **manifest 规范可校验**：给一份 JSON Schema，用户能在 IDE 里边写边校验，
  比读一堆表格准确；
- **限制要能查**：超时、内存、闲置回收这些数字散在配置里，页面上直接读当前值，
  后台调了配置页面自动跟着变。
"""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from sqlalchemy import func, select

from app.api.deps import get_current_user
from app.core.config import settings
from app.db.base import get_db
from app.models.plugin import Plugin, PluginStatus
from app.models.user import User
from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter()

BACKEND_ROOT = Path(__file__).resolve().parents[4]  # backend/
SDK_DIR = BACKEND_ROOT / "sdk" / "python"
EXAMPLES_DIR = SDK_DIR / "examples"
DEMO_DIR = BACKEND_ROOT / "plugins" / "demo-sdk"

#: manifest 里必填字段（与 plugin_runtime.load_manifest 对齐）
MANIFEST_REQUIRED = ["id", "name", "version", "entry"]
MANIFEST_FIELDS = [
    {
        "name": "id",
        "required": True,
        "type": "string",
        "desc": "插件唯一标识（小写字母/数字/短横线），上传后不能改",
        "example": "weather-bot",
    },
    {
        "name": "name",
        "required": True,
        "type": "string",
        "desc": "展示名称，市场列表里显示这个",
        "example": "天气查询",
    },
    {
        "name": "version",
        "required": True,
        "type": "string",
        "desc": "语义化版本；同 id 再次上传即为更新",
        "example": "1.0.0",
    },
    {
        "name": "entry",
        "required": True,
        "type": "string",
        "desc": "入口文件，相对插件根目录",
        "example": "main.py",
    },
    {
        "name": "runtime",
        "required": False,
        "type": "process | http | container",
        "desc": "怎么跑；默认 process（平台拉起子进程，用 stdio 通信）",
        "example": "process",
    },
    {
        "name": "timeout",
        "required": False,
        "type": "number",
        "desc": "单次调用超时秒数，留空用平台默认",
        "example": 10,
    },
    {
        "name": "description",
        "required": False,
        "type": "string",
        "desc": "一句话说明，市场详情页展示",
        "example": "输入城市名返回天气",
    },
    {
        "name": "permissions",
        "required": False,
        "type": "string[]",
        "desc": "声明的能力，如 message.read / message.send",
        "example": ["message.read", "message.send"],
    },
    {
        "name": "triggers",
        "required": False,
        "type": "object",
        "desc": "commands / keywords / category，用于市场搜索与指令冲突提示",
        "example": {"commands": ["/weather"], "category": "tool"},
    },
    {
        "name": "config_schema",
        "required": False,
        "type": "object",
        "desc": "JSON Schema，平台据此渲染配置表单",
        "example": {"type": "object", "properties": {}},
    },
]

MANIFEST_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "QBot 插件 manifest",
    "type": "object",
    "required": MANIFEST_REQUIRED,
    "additionalProperties": True,
    "properties": {
        "id": {"type": "string", "pattern": "^[a-z0-9][a-z0-9-]{1,48}$"},
        "name": {"type": "string", "minLength": 1, "maxLength": 60},
        "version": {"type": "string", "pattern": r"^\d+\.\d+\.\d+([\-+].+)?$"},
        "entry": {"type": "string", "minLength": 1},
        "runtime": {"enum": ["process", "http", "container"]},
        "timeout": {"type": "number", "minimum": 1, "maximum": 120},
        "description": {"type": "string", "maxLength": 400},
        "permissions": {"type": "array", "items": {"type": "string"}},
        "triggers": {
            "type": "object",
            "properties": {
                "commands": {"type": "array", "items": {"type": "string"}},
                "keywords": {"type": "array", "items": {"type": "string"}},
                "category": {"type": "string"},
            },
        },
        "config_schema": {"type": "object"},
    },
}


def _sdk_version() -> str:
    init = SDK_DIR / "ypt_plugin" / "__init__.py"
    try:
        for line in init.read_text(encoding="utf-8").splitlines():
            if line.startswith("__version__"):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return "1.0.0"


@router.get("/overview")
async def overview(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """开发者中心首屏要的数字、限制和规范。"""
    total = int((await db.execute(select(func.count(Plugin.id)))).scalar_one() or 0)
    online = int(
        (
            await db.execute(
                select(func.count(Plugin.id)).where(Plugin.status == PluginStatus.ONLINE)
            )
        ).scalar_one()
        or 0
    )
    mine = int(
        (
            await db.execute(
                select(func.count(Plugin.id)).where(Plugin.author_id == current_user.id)
            )
        ).scalar_one()
        or 0
    )
    share = 0.7
    from app.api.v1.endpoints.billing import _config_value

    try:
        share = float(await _config_value(db, "plugin_author_share", "0.7"))
    except Exception:  # noqa: BLE001 - 配置读不到就用默认
        pass

    return {
        "sdk_version": _sdk_version(),
        "limits": {
            "timeout_seconds": settings.PLUGIN_TIMEOUT_SECONDS,
            "memory_mb": settings.PLUGIN_MAX_MEMORY_MB,
            "idle_recycle_seconds": 600,
            "max_zip_mb": 20,
        },
        "market": {"total": total, "online": online, "mine": mine},
        "revenue_share": round(share, 2),
        "manifest": {"required": MANIFEST_REQUIRED, "fields": MANIFEST_FIELDS},
        "sdk": {
            "download": "/api/v1/developers/sdk.zip",
            "schema": "/api/v1/developers/manifest.schema.json",
        },
        "links": {
            "upload": "/plugins/mine",
            "console": "/plugins/console",
            "rules": "/custom-api/rules",
            "events": "/events",
        },
    }


@router.get("/manifest.schema.json")
async def manifest_schema():
    """给 IDE / CI 用的 manifest JSON Schema。"""
    return Response(
        content=json.dumps(MANIFEST_SCHEMA, ensure_ascii=False, indent=2),
        media_type="application/schema+json",
        headers={"Content-Disposition": 'inline; filename="qbot-plugin-manifest.schema.json"'},
    )


@router.get("/sdk.zip")
async def download_sdk(current_user: User = Depends(get_current_user)):
    """现场打包 SDK + 示例插件，保证下载到的永远是当前版本。"""
    if not SDK_DIR.exists():
        raise HTTPException(status_code=500, detail="SDK 目录不存在")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(SDK_DIR.rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            # examples 单独打（下面那段），避免同一份文件进包两次
            if EXAMPLES_DIR in path.parents:
                continue
            arc = Path("qbot-plugin-sdk") / path.relative_to(SDK_DIR)
            zf.write(path, arc.as_posix())

        # 示例插件：优先用 SDK 目录里的 examples/（跟着 SDK 一起走版本），
        # 老部署里 plugins/demo-sdk 还在的话作为兜底
        demo_root = EXAMPLES_DIR if EXAMPLES_DIR.exists() else DEMO_DIR
        if demo_root.exists():
            for path in sorted(demo_root.rglob("*")):
                if not path.is_file() or "__pycache__" in path.parts:
                    continue
                arc = Path("qbot-plugin-sdk") / "examples" / path.relative_to(demo_root)
                zf.write(path, arc.as_posix())

        # 附一份 manifest schema，方便 IDE 补全
        zf.writestr(
            "qbot-plugin-sdk/manifest.schema.json",
            json.dumps(MANIFEST_SCHEMA, ensure_ascii=False, indent=2),
        )

    data = buffer.getvalue()
    version = _sdk_version()
    return Response(
        content=data,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="qbot-plugin-sdk-{version}.zip"',
            "Content-Length": str(len(data)),
        },
    )
