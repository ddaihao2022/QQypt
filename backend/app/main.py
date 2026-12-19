from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
import uvicorn

from app.api import api_router
from app.core.config import settings
from app.db.base import engine, init_db
from app.db.migrate import run_migrations
from app.services.plugin_runtime import shutdown_all as shutdown_plugins
from app.services.http_pool import close_http_client
from app.services.qq_api import shutdown_http
from app.services.qq_gateway import manager as gateway_manager
from app.services.retention import start_retention, stop_retention
from app.services.scheduler import start_scheduler, stop_scheduler

logging.basicConfig(
    level=logging.DEBUG if settings.DEBUG else logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
)
# 库的调试日志太吵，压到 WARNING，只看自己的日志
for noisy in (
    "asyncpg",
    "sqlalchemy.engine",
    "websockets",
    "httpx",
    "httpcore",
):
    logging.getLogger(noisy).setLevel(logging.WARNING)
logger = logging.getLogger("ypt")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 连不上库时给一句人话，而不是让 SQLAlchemy 的 traceback 糊一屏
    try:
        await init_db()
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "数据库初始化失败：%s\n"
            "当前 DATABASE_URL = %s\n"
            "请确认 PostgreSQL 已启动、库已建好（alembic upgrade head），"
            "并且 DATABASE_URL 用的是 postgresql+asyncpg:// 前缀。",
            exc,
            settings.DATABASE_URL,
        )
        raise

    # 首次启动写入内置套餐（按 code 幂等；失败不拦启动）
    try:
        from app.db.base import AsyncSessionLocal
        from app.services.plans import ensure_default_plans

        async with AsyncSessionLocal() as session:
            await ensure_default_plans(session)
    except Exception as exc:  # noqa: BLE001
        logger.warning("套餐初始化失败：%s", exc)

    applied = await run_migrations(engine)
    if applied:
        logger.info("启动迁移完成，共 %d 条", len(applied))
    logger.info(
        "回调地址模板：%s/{appid}",
        f"{settings.PUBLIC_BASE_URL.rstrip('/')}{settings.CALLBACK_PATH}",
    )
    # 拉起所有走 WebSocket 通道的机器人
    try:
        await gateway_manager.start_all()
    except Exception as exc:  # noqa: BLE001
        logger.error("恢复 WebSocket 连接失败：%s", exc)
    # 定时消息调度器（常驻任务，每 30 秒扫一次到期规则）
    try:
        await start_scheduler()
    except Exception as exc:  # noqa: BLE001
        logger.error("启动定时消息调度器失败：%s", exc)
    # 老数据清理（每天一次，按配置保留天数）
    try:
        await start_retention()
    except Exception as exc:  # noqa: BLE001
        logger.error("启动数据清理任务失败：%s", exc)
    yield
    await stop_retention()
    await stop_scheduler()
    await gateway_manager.stop_all()
    await shutdown_plugins()
    await shutdown_http()
    await close_http_client()


app = FastAPI(
    title="QQ 机器人分发平台",
    description="多用户托管 QQ 官方机器人：凭据代持 + 插件体系 + 快捷回复 + 自定义 API",
    version="2.0.0",
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix="/api")


@app.get("/")
async def root():
    return {
        "message": "QQ 机器人分发平台 API",
        "version": "2.0.0",
        "docs": "/api/docs",
        "callback_pattern": f"{settings.PUBLIC_BASE_URL.rstrip('/')}"
        f"{settings.CALLBACK_PATH}/{{appid}}",
    }


if __name__ == "__main__":
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, reload=True)
