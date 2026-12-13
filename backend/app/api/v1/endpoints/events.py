"""事件目录与 Intents 选项。

给前端的「事件订阅」页用：让用户看清开放平台支持哪些事件、
每个事件需要哪个 intents、是否需要申请权限。
"""
from __future__ import annotations

from fastapi import APIRouter

from app.core.events import (
    DEFAULT_INTENTS,
    EVENT_SPECS,
    INTENT_FLAGS,
    INTENT_LABELS,
    PRIVILEGED_INTENTS,
    catalog,
)

router = APIRouter()


@router.get("/catalog")
async def event_catalog():
    """开放平台支持的全部事件。"""
    events = catalog()
    categories: dict[str, int] = {}
    for item in events:
        categories[item["category"]] = categories.get(item["category"], 0) + 1
    return {
        "total": len(events),
        "categories": categories,
        "events": events,
    }


@router.get("/intents")
async def intent_options():
    """可订阅的能力位，以及哪些需要先在开放平台申请。"""
    return {
        "default_intents": DEFAULT_INTENTS,
        "options": [
            {
                "name": name,
                "bit": bit,
                "label": INTENT_LABELS.get(name, name),
                "privileged": bit in PRIVILEGED_INTENTS,
                "events": [t for t, s in EVENT_SPECS.items() if s.intent == bit],
            }
            for name, bit in INTENT_FLAGS.items()
        ],
    }
