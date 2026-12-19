"""conversation_reads：会话已读游标

Revision ID: 0002_conversation_reads
Revises: 0001_baseline
Create Date: 2026-12-14

会话列表的红点原本是「入站总条数」，打开会话也不会消失——因为根本没有「读到哪了」
这个状态。这张表补上它：一行 = 一个（机器人 + 场景 + 目标）读到了哪条 bot_events.id。

两处刻意的写法：

- 建表/建索引都用 ``IF NOT EXISTS``：``0001_baseline`` 是 ``create_all()``，
  全新环境跑基线时就已经按当前模型把这张表建好了，再跑本迁移不能报错。
- 迁移时顺手给既有会话补一行「已读」基线（把当前最新事件当作读过）：否则升级后
  每个老会话都会顶着几十个红点，而那些其实是历史总量，不是未读。
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0002_conversation_reads"
down_revision: Union[str, None] = "0001_baseline"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

#: 与 app.api.v1.endpoints.chat.INBOUND_TYPES 保持一致（迁移里不 import 应用代码，
#: 免得以后改了业务常量把历史迁移改出第二种结果）
INBOUND_TYPES = (
    "GROUP_AT_MESSAGE_CREATE",
    "GROUP_MESSAGE_CREATE",
    "C2C_MESSAGE_CREATE",
    "AT_MESSAGE_CREATE",
    "DIRECT_MESSAGE_CREATE",
    "MESSAGE_CREATE",
)


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS conversation_reads (
            id SERIAL PRIMARY KEY,
            bot_id INTEGER NOT NULL REFERENCES bots(id) ON DELETE CASCADE,
            scene VARCHAR(16) NOT NULL DEFAULT 'group',
            target VARCHAR(256) NOT NULL,
            last_read_event_id INTEGER NOT NULL DEFAULT 0,
            last_read_at TIMESTAMP NULL,
            updated_at TIMESTAMP NULL,
            CONSTRAINT uq_conversation_read UNIQUE (bot_id, scene, target)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_conversation_reads_bot"
        " ON conversation_reads (bot_id)"
    )

    types = ", ".join(f"'{t}'" for t in INBOUND_TYPES)
    op.execute(
        f"""
        INSERT INTO conversation_reads
            (bot_id, scene, target, last_read_event_id, last_read_at, updated_at)
        SELECT bot_id, scene, target, MAX(id), now(), now()
        FROM (
            SELECT id, bot_id, scene,
                   CASE scene
                       WHEN 'group' THEN group_openid
                       WHEN 'c2c' THEN user_openid
                       ELSE channel_id
                   END AS target
            FROM bot_events
            WHERE event_type IN ({types})
        ) AS conv
        WHERE target IS NOT NULL AND target <> ''
        GROUP BY bot_id, scene, target
        ON CONFLICT (bot_id, scene, target) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS conversation_reads")
