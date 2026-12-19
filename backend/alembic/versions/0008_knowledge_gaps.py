"""knowledge_gaps：知识盲区雷达记录表

Revision ID: 0008_knowledge_gaps
Revises: 0007_ai_handoff
Create Date: 2026-12-19
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0008_knowledge_gaps"
down_revision: Union[str, None] = "0007_ai_handoff"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS ai_knowledge_gaps (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL,
            bot_id INTEGER NOT NULL REFERENCES bots(id) ON DELETE CASCADE,
            question TEXT NOT NULL,
            source_reason VARCHAR(24) NOT NULL,
            kb_mode VARCHAR(16) NOT NULL DEFAULT 'off',
            status VARCHAR(16) NOT NULL DEFAULT 'open',
            note VARCHAR(500) NULL,
            created_at TIMESTAMP NOT NULL DEFAULT now(),
            updated_at TIMESTAMP NULL,
            CONSTRAINT ck_ai_knowledge_gap_source
                CHECK (source_reason IN ('miss', 'handoff_keyword', 'handoff_ai')),
            CONSTRAINT ck_ai_knowledge_gap_status
                CHECK (status IN ('open', 'resolved', 'ignored'))
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_ai_knowledge_gaps_id "
        "ON ai_knowledge_gaps (id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_ai_knowledge_gaps_bot_id "
        "ON ai_knowledge_gaps (bot_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_ai_knowledge_gap_bot_created "
        "ON ai_knowledge_gaps (bot_id, created_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_ai_knowledge_gap_user_created "
        "ON ai_knowledge_gaps (user_id, created_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_ai_knowledge_gap_status_created "
        "ON ai_knowledge_gaps (status, created_at)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS ai_knowledge_gaps")
