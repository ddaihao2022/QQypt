"""ai_source_default：内置 AI 默认走 TokenDance，替代 QBot AI 额度购买

Revision ID: 0005_ai_source_default
Revises: 0004_citation_toggle
Create Date: 2026-12-19

给 bot_ai_configs 增加 ai_source（默认 tokendance），并把历史已有机器人配置也迁到
tokendance：上线后现有机器人都用机器人主人自己的 TokenDance OAuth 授权，不再扣旧
QBot AI 额度。platform 仅作为内部兼容路径保留，前端不再提供购买或选择入口。
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0005_ai_source_default"
down_revision: Union[str, None] = "0004_citation_toggle"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE bot_ai_configs "
        "ADD COLUMN IF NOT EXISTS ai_source VARCHAR(16) NOT NULL DEFAULT 'tokendance'"
    )
    op.execute(
        "UPDATE bot_ai_configs SET ai_source = 'tokendance' "
        "WHERE ai_source IS NULL OR ai_source = ''"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE bot_ai_configs DROP COLUMN IF EXISTS ai_source")
