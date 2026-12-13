"""
数据库初始化脚本
"""
import asyncio
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.db.base import engine, async_session_maker
from app.models import *  # noqa
from app.core.security import get_password_hash


async def create_tables():
    """创建所有表"""
    from app.db.base import Base
    
    async with engine.begin() as conn:
        # 删除所有表（开发环境）
        # await conn.run_sync(Base.metadata.drop_all)
        
        # 创建所有表
        await conn.run_sync(Base.metadata.create_all)
    
    print("✓ 数据库表创建成功")


async def create_default_admin():
    """创建默认管理员账号"""
    async with async_session_maker() as db:
        # 检查是否已存在管理员
        result = await db.execute(
            select(User).where(User.role == "admin")
        )
        admin = result.scalar_one_or_none()
        
        if not admin:
            admin = User(
                username="admin",
                email="admin@example.com",
                hashed_password=get_password_hash("admin123"),
                role="admin",
                is_active=True,
                balance=10000.0,
            )
            db.add(admin)
            await db.commit()
            print("✓ 默认管理员账号创建成功")
            print("  用户名: admin")
            print("  密码: admin123")
            print("  ⚠️  请在生产环境中立即修改密码！")
        else:
            print("✓ 管理员账号已存在")


async def create_default_agent_levels():
    """创建默认代理等级"""
    from app.models.agent import AgentLevel
    
    async with async_session_maker() as db:
        # 检查是否已存在代理等级
        result = await db.execute(select(AgentLevel))
        levels = result.scalars().all()
        
        if not levels:
            default_levels = [
                AgentLevel(
                    name="普通代理",
                    level=1,
                    discount=90,  # 9折
                    commission_rate=10,  # 10% 佣金
                    price=99.0,
                    description="基础代理等级，享受9折优惠和10%佣金",
                ),
                AgentLevel(
                    name="高级代理",
                    level=2,
                    discount=85,  # 8.5折
                    commission_rate=15,  # 15% 佣金
                    price=299.0,
                    description="高级代理等级，享受8.5折优惠和15%佣金",
                ),
                AgentLevel(
                    name="金牌代理",
                    level=3,
                    discount=80,  # 8折
                    commission_rate=20,  # 20% 佣金
                    price=999.0,
                    description="金牌代理等级，享受8折优惠和20%佣金",
                ),
            ]
            
            for level in default_levels:
                db.add(level)
            
            await db.commit()
            print("✓ 默认代理等级创建成功")
        else:
            print("✓ 代理等级已存在")


async def create_sample_plugins():
    """创建示例插件"""
    from app.models.plugin import Plugin
    
    async with async_session_maker() as db:
        # 检查是否已存在插件
        result = await db.execute(select(Plugin))
        plugins = result.scalars().all()
        
        if not plugins:
            sample_plugins = [
                Plugin(
                    name="天气查询",
                    slug="weather",
                    author="官方",
                    version="1.0.0",
                    description="查询全国城市的天气信息",
                    status="online",
                    price=0.0,
                    is_free=True,
                    download_count=1000,
                    rating=4.8,
                ),
                Plugin(
                    name="GPT 对话",
                    slug="gpt-chat",
                    author="官方",
                    version="1.0.0",
                    description="接入 OpenAI GPT 进行智能对话",
                    status="online",
                    price=9.9,
                    is_free=False,
                    download_count=500,
                    rating=4.9,
                ),
                Plugin(
                    name="群管理",
                    slug="group-admin",
                    author="官方",
                    version="1.0.0",
                    description="群组管理工具：踢人、禁言、欢迎语等",
                    status="online",
                    price=0.0,
                    is_free=True,
                    download_count=800,
                    rating=4.7,
                ),
            ]
            
            for plugin in sample_plugins:
                db.add(plugin)
            
            await db.commit()
            print("✓ 示例插件创建成功")
        else:
            print("✓ 插件已存在")


async def init_db():
    """完整的数据库初始化流程"""
    print("开始初始化数据库...")
    print("=" * 50)
    
    # 1. 创建表
    await create_tables()
    
    # 2. 创建默认管理员
    await create_default_admin()
    
    # 3. 创建默认代理等级
    await create_default_agent_levels()
    
    # 4. 创建示例插件
    await create_sample_plugins()
    
    print("=" * 50)
    print("✓ 数据库初始化完成！")


if __name__ == "__main__":
    asyncio.run(init_db())
