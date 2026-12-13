"""baseline: 按当前模型建立全部表

Revision ID: 0001_baseline
Revises:
Create Date: 2026-12-12

这是**基线迁移**，用于让全新环境一条命令建好库：

    alembic upgrade head

实现上它调用 ``Base.metadata.create_all()``，绑定的是「生成这个文件时的模型结构」。
因此约定：
- 首次部署跑它就够了；
- 之后任何结构变更，都必须 ``alembic revision -m "..."`` 新增独立迁移文件，
  **不要再修改本文件**，否则重放到空库时会建出与历史不一致的结构。
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0001_baseline"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    from app.db.base import Base
    import app.models  # noqa: F401  确保所有模型注册到 metadata

    Base.metadata.create_all(bind=op.get_bind(), checkfirst=True)


def downgrade() -> None:
    from app.db.base import Base
    import app.models  # noqa: F401

    Base.metadata.drop_all(bind=op.get_bind(), checkfirst=True)
