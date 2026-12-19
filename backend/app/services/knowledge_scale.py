"""知识库规模评估：明确什么时候才值得迁 pgvector。

当前向量存 JSON、检索时把单台机器人启用分块读进内存算余弦。几千块完全够用，
上 pgvector 会带来扩展、索引调参、备份恢复和部署镜像的复杂度。因此不提前迁移，
但把阈值写进代码和接口，避免「等慢到用户投诉才想起来」：

    启用分块 ≥ 30,000（默认 KB_PGVECTOR_MIGRATE_CHUNKS）→ level="migrate"
    启用分块 ≥ 20,000（默认 KB_PGVECTOR_WARN_CHUNKS）    → level="near"
    其余                                                  → level="ok"

按「单台机器人 + 启用文件」计：停用文件根本不进入检索，不应提前触发迁移。
本模块只给评估与建议，不会自动切库，也不会在阈值以下偷偷引入 pgvector。
"""
from __future__ import annotations

from app.core.config import settings


def _thresholds() -> tuple[int, int]:
    """读取阈值，保证 warn < migrate；配置写反时也不产生矛盾的提示。"""
    migrate = max(1, int(settings.KB_PGVECTOR_MIGRATE_CHUNKS or 30_000))
    warn = int(settings.KB_PGVECTOR_WARN_CHUNKS or 20_000)
    warn = max(0, min(warn, migrate - 1))
    return warn, migrate


def assess_scale(active_chunks: int) -> dict:
    """按单台机器人的启用分块数给出容量等级与下一步建议。"""
    count = max(0, int(active_chunks or 0))
    warn, migrate = _thresholds()

    if count >= migrate:
        level = "migrate"
        message = (
            f"当前 {count:,} 个启用分块，已达到 {migrate:,} 块的 pgvector 迁移阈值。"
            "请按 docs/KNOWLEDGE-RAG.md 完成迁移，不继续扩大内存暴力检索。"
        )
    elif count >= warn:
        level = "near"
        message = (
            f"当前 {count:,} 个启用分块，已接近 {migrate:,} 块的 pgvector 迁移阈值。"
            "现在只需准备迁移方案，不需要提前切库。"
        )
    else:
        level = "ok"
        message = (
            f"当前 {count:,} 个启用分块，内存检索足够；"
            f"达到 {migrate:,} 块时再迁移 pgvector。"
        )

    return {
        "active_chunks": count,
        "threshold": migrate,
        "warn_threshold": warn,
        "level": level,
        "engine": "memory_cosine",
        "pgvector_enabled": False,
        "message": message,
    }


__all__ = ["assess_scale"]
