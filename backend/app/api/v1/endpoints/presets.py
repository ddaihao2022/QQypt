"""消息预设：键盘 / Markdown / 图文卡片的可复用模板。

平台自带几套常用模板（签到、确认、图文卡片），用户也可以存自己的。
"""
from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.base import get_db
from app.models.preset import MessagePreset
from app.models.user import User
from app.schemas.preset import PresetCreate, PresetOut, PresetUpdate

logger = logging.getLogger(__name__)
router = APIRouter()


# ---------------------------------------------------------------- 内置模板

BUILTIN_PRESETS: list[dict] = [
    {
        "kind": "keyboard",
        "name": "签到按钮（指令型）",
        "description": "一个按钮，点击后自动在输入框填入 /签到 并发送",
        "payload": json.dumps(
            {
                "keyboard": {
                    "content": {
                        "rows": [
                            {
                                "buttons": [
                                    {
                                        "id": "btn_checkin",
                                        "render_data": {
                                            "label": "签到",
                                            "visited_label": "已签到",
                                            "style": 1,
                                        },
                                        "action": {
                                            "type": 2,
                                            "permission": {"type": 2},
                                            "data": "/签到",
                                            "enter": True,
                                            "reply": True,
                                        },
                                    }
                                ]
                            }
                        ]
                    }
                }
            },
            ensure_ascii=False,
        ),
    },
    {
        "kind": "keyboard",
        "name": "二次确认按钮（弹窗型）",
        "description": "点按钮先弹确认框，适合不可撤销的操作",
        "payload": json.dumps(
            {
                "keyboard": {
                    "content": {
                        "rows": [
                            {
                                "buttons": [
                                    {
                                        "id": "btn_confirm",
                                        "render_data": {"label": "确认清空", "style": 3},
                                        "action": {
                                            "type": 1,
                                            "permission": {"type": 2},
                                            "data": "action=clear_all",
                                            "modal": {
                                                "content": "确定要清空全部记录吗？",
                                                "confirm_text": "确定",
                                                "cancel_text": "取消",
                                            },
                                        },
                                    }
                                ]
                            }
                        ]
                    }
                }
            },
            ensure_ascii=False,
        ),
    },
    {
        "kind": "keyboard",
        "name": "链接跳转按钮",
        "description": "点击打开网页，适合放文档、活动页",
        "payload": json.dumps(
            {
                "keyboard": {
                    "content": {
                        "rows": [
                            {
                                "buttons": [
                                    {
                                        "id": "btn_link",
                                        "render_data": {"label": "查看详情", "style": 4},
                                        "action": {
                                            "type": 0,
                                            "permission": {"type": 2},
                                            "data": "https://example.com",
                                        },
                                    }
                                ]
                            }
                        ]
                    }
                }
            },
            ensure_ascii=False,
        ),
    },
    {
        "kind": "markdown",
        "name": "签到成功（带进度）",
        "description": "标题 + 加粗数字 + 分割线，适合结果反馈",
        "payload": json.dumps(
            {
                "markdown": {
                    "content": (
                        "## ✅ 签到成功\n\n"
                        "本次获得 **50** 积分，已连续签到 **7** 天\n\n"
                        "***\n\n"
                        "当前总积分：**1250**"
                    )
                }
            },
            ensure_ascii=False,
        ),
    },
    {
        "kind": "markdown",
        "name": "图文并排（图片带尺寸）",
        "description": "Markdown 里插一张限定宽高的图",
        "payload": json.dumps(
            {
                "markdown": {
                    "content": (
                        "## 本周活动\n\n"
                        "![活动图 #800px #400px](https://example.com/banner.png)\n\n"
                        "1. 时间：周一至周五\n"
                        "2. 参与方式：发送「参加」"
                    )
                }
            },
            ensure_ascii=False,
        ),
    },
    {
        "kind": "card",
        "name": "图文卡片（tuwen）",
        "description": "左图右文的卡片，适合推送文章或商品",
        "payload": json.dumps(
            {
                "card": {
                    "type": "tuwen",
                    "content": {
                        "title": "标题（1-50 字）",
                        "description": "描述（1-200 字）",
                        "url": "https://example.com/article",
                        "pic_url": "https://example.com/cover.png",
                    },
                }
            },
            ensure_ascii=False,
        ),
    },
]


async def ensure_builtin(db: AsyncSession) -> None:
    """首次访问时把内置模板灌进去（幂等）。"""
    existing = (
        await db.execute(
            select(MessagePreset.name).where(MessagePreset.builtin.is_(True))
        )
    ).scalars().all()
    names = set(existing)

    added = False
    for item in BUILTIN_PRESETS:
        if item["name"] in names:
            continue
        db.add(
            MessagePreset(
                user_id=None,
                kind=item["kind"],
                name=item["name"],
                description=item.get("description"),
                payload=item["payload"],
                builtin=True,
                use_count=0,
            )
        )
        added = True
    if added:
        await db.commit()


def _out(row: MessagePreset) -> PresetOut:
    return PresetOut(
        id=row.id,
        user_id=row.user_id,
        kind=row.kind,
        name=row.name,
        description=row.description,
        payload=row.payload,
        builtin=bool(row.builtin),
        use_count=row.use_count or 0,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _validate_payload(kind: str, payload: str) -> str:
    """粗校验：必须是 JSON 对象，且顶层键要和 kind 对得上。"""
    try:
        data = json.loads(payload or "{}")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="payload 不是合法 JSON") from exc
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="payload 必须是 JSON 对象")

    expected = {"keyboard": "keyboard", "markdown": "markdown", "card": "card"}[kind]
    if expected not in data and kind != "markdown":
        # markdown 允许只放 {"markdown": {...}}，也允许直接给 content
        raise HTTPException(
            status_code=400, detail=f'{kind} 预设的 payload 需要包含 "{expected}" 字段'
        )
    return payload


# ---------------------------------------------------------------- 接口


@router.get("", response_model=list[PresetOut])
async def list_presets(
    kind: str | None = Query(None, pattern="^(keyboard|markdown|card)$"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await ensure_builtin(db)

    cond = [(MessagePreset.builtin.is_(True)) | (MessagePreset.user_id == current_user.id)]
    if kind:
        cond.append(MessagePreset.kind == kind)

    rows = (
        await db.execute(
            select(MessagePreset)
            .where(*cond)
            .order_by(MessagePreset.builtin.desc(), MessagePreset.id.asc())
        )
    ).scalars().all()
    return [_out(r) for r in rows]


@router.post("", response_model=PresetOut, status_code=status.HTTP_201_CREATED)
async def create_preset(
    payload: PresetCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _validate_payload(payload.kind, payload.payload)

    row = MessagePreset(
        user_id=current_user.id,
        kind=payload.kind,
        name=payload.name,
        description=payload.description,
        payload=payload.payload,
        builtin=False,
        use_count=0,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return _out(row)


@router.patch("/{preset_id}", response_model=PresetOut)
async def update_preset(
    preset_id: int,
    payload: PresetUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(MessagePreset, preset_id)
    if row is None:
        raise HTTPException(status_code=404, detail="预设不存在")
    if row.builtin or row.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="内置预设和其他用户的预设不能修改")

    data = payload.model_dump(exclude_unset=True)
    if "payload" in data and data["payload"] is not None:
        _validate_payload(row.kind, data["payload"])
    for key, value in data.items():
        setattr(row, key, value)

    await db.commit()
    await db.refresh(row)
    return _out(row)


@router.delete("/{preset_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_preset(
    preset_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(MessagePreset, preset_id)
    if row is None:
        return
    if row.builtin or row.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="内置预设不能删除")
    await db.delete(row)
    await db.commit()


@router.post("/{preset_id}/use", response_model=PresetOut)
async def mark_used(
    preset_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """前端点「使用此预设」时调一次，用来统计热度。"""
    row = await db.get(MessagePreset, preset_id)
    if row is None:
        raise HTTPException(status_code=404, detail="预设不存在")
    row.use_count = (row.use_count or 0) + 1
    await db.commit()
    await db.refresh(row)
    return _out(row)
