"""ai_handoff：机器人级人工接管通知配置（飞书机器人 webhook / 邮件）

Revision ID: 0007_ai_handoff
Revises: 0006_tokendance_integration
Create Date: 2026-12-19
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0007_ai_handoff"
down_revision: Union[str, None] = "0006_tokendance_integration"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS ai_handoff_configs (
            id SERIAL PRIMARY KEY,
            bot_id INTEGER NOT NULL REFERENCES bots(id) ON DELETE CASCADE,
            enabled BOOLEAN NOT NULL DEFAULT FALSE,
            feishu_webhook_encrypted TEXT NOT NULL DEFAULT '',
            feishu_secret_encrypted TEXT NOT NULL DEFAULT '',
            emails VARCHAR(1000) NOT NULL DEFAULT '',
            keywords VARCHAR(1000) NOT NULL DEFAULT '',
            ai_detect_enabled BOOLEAN NOT NULL DEFAULT TRUE,
            reply_text VARCHAR(500) NOT NULL DEFAULT '这个问题需要人工同事进一步处理，我已经帮您转给人工，请稍等。',
            created_at TIMESTAMP NOT NULL DEFAULT now(),
            updated_at TIMESTAMP NULL,
            CONSTRAINT uq_ai_handoff_bot UNIQUE (bot_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_ai_handoff_configs_id "
        "ON ai_handoff_configs (id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_ai_handoff_configs_bot_id "
        "ON ai_handoff_configs (bot_id)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS ai_handoff_configs")
