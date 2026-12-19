"""knowledge_rag_ops：知识库启停、FAQ、引用与质量反馈

Revision ID: 0003_knowledge_rag_ops
Revises: 0002_conversation_reads
Create Date: 2026-12-19

这次升级把知识库从「能检索」补到「可核对、可撤回、可量化」：

- ai_knowledge_files：enabled / content_hash / updated_at（文件级启停、摄取幂等）
- ai_knowledge_chunks：faq_indexed_at（FAQ 增量生成进度）
- ai_knowledge_faqs：自动生成的 FAQ（挂原始文件与分块，随文件撤回）
- ai_usage_logs：知识模式、命中、来源快照、重排与检索耗时
- ai_answer_feedback：人工正确性标注，供准确率报表使用

全部 DDL 都带 IF NOT EXISTS：0001_baseline 在新环境会按最新模型先 create_all，
这里再重放不能报错。迁移不依赖应用代码里的业务常量。
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0003_knowledge_rag_ops"
down_revision: Union[str, None] = "0002_conversation_reads"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ---- 文件级启停 / 内容指纹 ----
    op.execute(
        "ALTER TABLE ai_knowledge_files "
        "ADD COLUMN IF NOT EXISTS enabled BOOLEAN NOT NULL DEFAULT TRUE"
    )
    op.execute(
        "ALTER TABLE ai_knowledge_files "
        "ADD COLUMN IF NOT EXISTS content_hash VARCHAR(64)"
    )
    op.execute(
        "ALTER TABLE ai_knowledge_files "
        "ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP NULL"
    )
    # 老数据没有更新时间，用上传时间回填，列表里不必出现空值
    op.execute(
        "UPDATE ai_knowledge_files SET updated_at = created_at "
        "WHERE updated_at IS NULL"
    )

    # ---- FAQ 生成进度 ----
    op.execute(
        "ALTER TABLE ai_knowledge_chunks "
        "ADD COLUMN IF NOT EXISTS faq_indexed_at TIMESTAMP NULL"
    )

    # ---- 问答可观测性 ----
    op.execute(
        "ALTER TABLE ai_usage_logs "
        "ADD COLUMN IF NOT EXISTS kb_mode VARCHAR(16) NOT NULL DEFAULT 'off'"
    )
    op.execute(
        "ALTER TABLE ai_usage_logs "
        "ADD COLUMN IF NOT EXISTS kb_hit BOOLEAN NOT NULL DEFAULT FALSE"
    )
    op.execute(
        "ALTER TABLE ai_usage_logs "
        "ADD COLUMN IF NOT EXISTS kb_chunks INTEGER NOT NULL DEFAULT 0"
    )
    op.execute(
        "ALTER TABLE ai_usage_logs "
        "ADD COLUMN IF NOT EXISTS kb_citations TEXT NULL"
    )
    op.execute(
        "ALTER TABLE ai_usage_logs "
        "ADD COLUMN IF NOT EXISTS rerank_used BOOLEAN NOT NULL DEFAULT FALSE"
    )
    op.execute(
        "ALTER TABLE ai_usage_logs "
        "ADD COLUMN IF NOT EXISTS retrieval_ms INTEGER NULL"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_ai_usage_kb_mode_created "
        "ON ai_usage_logs (kb_mode, created_at)"
    )

    # ---- 自动生成的 FAQ ----
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS ai_knowledge_faqs (
            id SERIAL PRIMARY KEY,
            bot_id INTEGER NOT NULL REFERENCES bots(id) ON DELETE CASCADE,
            file_id INTEGER NOT NULL REFERENCES ai_knowledge_files(id) ON DELETE CASCADE,
            source_chunk_id INTEGER NULL
                REFERENCES ai_knowledge_chunks(id) ON DELETE SET NULL,
            question TEXT NOT NULL,
            answer TEXT NOT NULL,
            tokens TEXT NULL,
            created_at TIMESTAMP NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_ai_knowledge_faqs_bot_id "
        "ON ai_knowledge_faqs (bot_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_ai_knowledge_faqs_file_id "
        "ON ai_knowledge_faqs (file_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_ai_kb_faq_bot_file "
        "ON ai_knowledge_faqs (bot_id, file_id)"
    )

    # ---- 人工正确性标注 ----
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS ai_answer_feedback (
            id SERIAL PRIMARY KEY,
            log_id INTEGER NOT NULL REFERENCES ai_usage_logs(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL,
            label VARCHAR(16) NOT NULL,
            note VARCHAR(500) NULL,
            created_at TIMESTAMP NOT NULL DEFAULT now(),
            updated_at TIMESTAMP NULL,
            CONSTRAINT uq_ai_answer_feedback_log UNIQUE (log_id),
            CONSTRAINT ck_ai_answer_feedback_label
                CHECK (label IN ('correct', 'incorrect'))
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_ai_answer_feedback_log_id "
        "ON ai_answer_feedback (log_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_ai_answer_feedback_user_created "
        "ON ai_answer_feedback (user_id, created_at)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS ai_answer_feedback")
    op.execute("DROP TABLE IF EXISTS ai_knowledge_faqs")
    op.execute("DROP INDEX IF EXISTS ix_ai_usage_kb_mode_created")
    for column in (
        "retrieval_ms",
        "rerank_used",
        "kb_citations",
        "kb_chunks",
        "kb_hit",
        "kb_mode",
    ):
        op.execute(f"ALTER TABLE ai_usage_logs DROP COLUMN IF EXISTS {column}")
    op.execute(
        "ALTER TABLE ai_knowledge_chunks DROP COLUMN IF EXISTS faq_indexed_at"
    )
    for column in ("updated_at", "content_hash", "enabled"):
        op.execute(
            f"ALTER TABLE ai_knowledge_files DROP COLUMN IF EXISTS {column}"
        )
