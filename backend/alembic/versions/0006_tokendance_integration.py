"""tokendance_integration：TokenDance OAuth 授权与替代 AI 额度购买

Revision ID: 0006_tokendance_integration
Revises: 0005_ai_source_default
Create Date: 2026-12-19

说明：本文件是 TokenDance 接入的第二步迁移（见 0005_ai_source_default）。
- tokendance_authorizations：每用户一行，保存加密的 OAuth API Key、脱敏提示与恢复动作
- tokendance_oauth_states：一次性 PKCE state + 加密 code_verifier（10 分钟有效）
- bot_ai_configs.ai_source 默认值由 0005 设置，这里不改已有列。

全部 DDL 使用 IF NOT EXISTS，兼容 0001_baseline 在新环境按最新模型直接 create_all。
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0006_tokendance_integration"
down_revision: Union[str, None] = "0005_ai_source_default"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS tokendance_authorizations (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            api_key_encrypted TEXT NOT NULL,
            key_masked VARCHAR(32) NOT NULL DEFAULT '',
            status VARCHAR(24) NOT NULL DEFAULT 'connected',
            recovery_action VARCHAR(32) NOT NULL DEFAULT '',
            recovery_detail VARCHAR(300) NOT NULL DEFAULT '',
            app_url VARCHAR(300) NOT NULL DEFAULT '',
            authorized_at TIMESTAMP NOT NULL DEFAULT now(),
            last_used_at TIMESTAMP NULL,
            updated_at TIMESTAMP NULL,
            CONSTRAINT uq_tokendance_auth_user UNIQUE (user_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_tokendance_authorizations_user_id "
        "ON tokendance_authorizations (user_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_tokendance_authorizations_id "
        "ON tokendance_authorizations (id)"
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS tokendance_oauth_states (
            id SERIAL PRIMARY KEY,
            state_hash VARCHAR(64) NOT NULL,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            code_verifier_encrypted TEXT NOT NULL,
            callback_url VARCHAR(500) NOT NULL,
            expires_at TIMESTAMP NOT NULL,
            created_at TIMESTAMP NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_tokendance_oauth_states_state_hash "
        "ON tokendance_oauth_states (state_hash)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_tokendance_oauth_states_user_id "
        "ON tokendance_oauth_states (user_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_tokendance_oauth_states_id "
        "ON tokendance_oauth_states (id)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS tokendance_oauth_states")
    op.execute("DROP TABLE IF EXISTS tokendance_authorizations")
