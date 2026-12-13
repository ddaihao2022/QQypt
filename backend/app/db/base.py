"""数据库引擎与会话工厂。

只用 PostgreSQL + asyncpg。``DATABASE_URL`` 已在 `core.config` 里强制要求
postgresql 前缀，所以这里不再做方言分支。

写多读多时的几个取舍：
- `pool_size + max_overflow` 不要超过 PG 的 max_connections（默认 200）：
  每个连接都是一个 PG 后端进程，开太多反而抢 CPU；
- `pool_use_lifo=True`：连接先进后出，空闲连接会自然老化回收，
  突发流量过后不会长期占着几十个后端进程；
- `pool_pre_ping`：兜住中间件/防火墙掐断连接后的第一条请求；
- `jit=off`：这套业务全是短 OLTP 查询，PG 的 JIT 编译往往比省下的执行时间更贵；
- `work_mem=8MB`：单条排序/哈希的上限，防止一条统计 SQL 把 4G 的机器打满。
"""
from sqlalchemy.exc import ArgumentError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import declarative_base

from app.core.config import settings

_ENGINE_KWARGS: dict = {
    "echo": settings.SQL_ECHO,
    "future": True,
    "pool_size": settings.DB_POOL_SIZE,
    "max_overflow": settings.DB_MAX_OVERFLOW,
    "pool_timeout": settings.DB_POOL_TIMEOUT,
    "pool_recycle": settings.DB_POOL_RECYCLE,
    # 连接被中间件/防火墙掐断后自动重建，避免隔夜第一个请求报错
    "pool_pre_ping": True,
    # 优先复用最近用过的连接，空闲连接自然老化
    "pool_use_lifo": True,
    "connect_args": {
        "server_settings": {
            "application_name": "ypt-backend",
            "jit": "off",
            "work_mem": "8MB",
        },
    },
}

try:
    engine = create_async_engine(settings.DATABASE_URL, **_ENGINE_KWARGS)
except ArgumentError as exc:  # 驱动没装时给一句人话
    raise RuntimeError(
        f"数据库引擎创建失败（{settings.DATABASE_URL}）。"
        "请确认已安装 asyncpg：pip install asyncpg"
    ) from exc

AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    # 提交后不自动过期，省掉大量后续查询
    autoflush=False,
)

Base = declarative_base()


async def get_db():
    """依赖注入：获取数据库会话。"""
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()


async def init_db():
    """初始化数据库（创建所有表）。

    仅用于本地开发与首次部署；生产变更请用 ``alembic upgrade head``。
    """
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


def run_db(coro):
    """在同步脚本（测试 / 工具）里跑一次数据库操作，跑完把连接池丢掉。

    为什么需要它：``asyncio.run()`` 每次都新建并关闭一个事件循环，而 asyncpg
    的连接是**绑定在创建它的事件循环上**的。同一个进程里第二次 ``asyncio.run``
    再去复用上一轮池里的连接，就会拿到已经属于死循环的 transport
    （Windows 上的表现是 ``AttributeError: 'NoneType' object has no attribute 'send'``）。
    SQLite 时代靠 aiosqlite 的线程模型侥幸躲过了这个问题，换成 PG 就必须显式处理。

    用法：

        run_db(promote("admin"))        # 等价于 asyncio.run，但会 dispose 连接池
    """
    import asyncio

    async def _wrapped():
        try:
            return await coro
        finally:
            await engine.dispose()

    return asyncio.run(_wrapped())
