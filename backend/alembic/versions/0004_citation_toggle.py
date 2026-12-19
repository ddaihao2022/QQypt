"""citation_toggle：机器人级「输出参考资料」开关

Revision ID: 0004_citation_toggle
Revises: 0003_knowledge_rag_ops
Create Date: 2026-12-19

给 bot_ai_configs 增加 citation_enabled（默认 TRUE）。老机器人保持原有引用行为；
关闭只影响回答给用户看的 [S#] 标注与「参考资料」脚注，知识库检索本身照常运行。
使用 IF NOT EXISTS，兼容 0001_baseline 在新环境已按最新模型建好该列的情况。
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0004_citation_toggle"
down_revision: Union[str, None] = "0003_knowledge_rag_ops"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE bot_ai_configs "
        "ADD COLUMN IF NOT EXISTS citation_enabled BOOLEAN NOT NULL DEFAULT TRUE"
    )
    op.execute(
        "UPDATE bot_ai_configs SET citation_enabled = TRUE "
        "WHERE citation_enabled IS NULL"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE bot_ai_configs DROP COLUMN IF EXISTS citation_enabled"
    )
