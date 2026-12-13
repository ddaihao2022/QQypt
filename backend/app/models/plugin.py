from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from datetime import datetime
import enum
from app.db.base import Base


class PluginStatus(str, enum.Enum):
    REVIEWING = "reviewing"  # 审核中
    ONLINE = "online"        # 已上线
    OFFLINE = "offline"      # 已下线
    REJECTED = "rejected"    # 已拒绝


class Plugin(Base):
    """插件市场"""
    __tablename__ = "plugins"

    id = Column(Integer, primary_key=True, index=True)
    
    # 基本信息
    name = Column(String(100), nullable=False, index=True)
    author = Column(String(100), nullable=False)
    # 作者删号后插件留在市场里，只置空不级联删
    author_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    version = Column(String(20), nullable=False)
    description = Column(Text)
    icon = Column(String(500))
    
    # 文件与配置
    zip_url = Column(String(500), nullable=False)  # 插件 ZIP 包地址
    config_schema = Column(Text)  # JSON Schema，定义配置表单

    # 运行时描述（由 manifest.json 解析而来，运行时每次从磁盘重新读，DB 只是索引）
    slug = Column(String(80), unique=True, nullable=True, index=True)  # 插件目录名
    runtime = Column(String(20), default="process")  # process | http | container
    entry = Column(String(200), default="main.py")
    endpoint = Column(String(500), nullable=True)  # runtime=http 时的回调地址
    manifest_json = Column(Text, nullable=True)  # manifest 原文，便于列表页展示
    permissions = Column(Text, default="[]")  # JSON 数组
    category = Column(String(40), default="general")
    tags = Column(String(200), nullable=True)
    priority = Column(Integer, default=0)  # 同一条消息多个插件命中时，大的先跑
    official = Column(Boolean, default=False)
    
    # 状态与定价
    status = Column(Enum(PluginStatus), default=PluginStatus.REVIEWING)
    price = Column(Float, default=0.0)
    is_free = Column(Boolean, default=True)
    
    # 统计
    download_count = Column(Integer, default=0)
    install_count = Column(Integer, default=0)
    rating = Column(Float, default=0.0)  # 评分
    rating_count = Column(Integer, default=0)
    
    # 代理分成
    agent_commission_rate = Column(Float, default=0.0)  # 代理分成比例

    # 审核留痕
    reviewed_at = Column(DateTime, nullable=True)
    reviewed_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reject_reason = Column(Text, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # 关系
    installs = relationship("PluginInstall", back_populates="plugin", cascade="all, delete-orphan")
    ratings = relationship("PluginRating", back_populates="plugin", cascade="all, delete-orphan")


class PluginInstall(Base):
    """机器人已安装的插件"""
    __tablename__ = "plugin_installs"
    __table_args__ = (
        # 一个机器人对同一插件只能装一次；没有这个约束，
        # 并发点两次「安装」或重复支付会插出两条记录
        UniqueConstraint("bot_id", "plugin_id", name="uq_plugin_install"),
    )

    id = Column(Integer, primary_key=True, index=True)
    bot_id = Column(Integer, ForeignKey("bots.id", ondelete="CASCADE"), nullable=False)
    plugin_id = Column(Integer, ForeignKey("plugins.id", ondelete="CASCADE"), nullable=False)
    
    config_json = Column(Text)  # 插件配置（JSON）
    enabled = Column(Boolean, default=True)
    
    # 自动更新
    auto_update = Column(Boolean, default=False)
    installed_version = Column(String(20))
    
    installed_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # 关系
    bot = relationship("Bot", back_populates="plugin_installs")
    plugin = relationship("Plugin", back_populates="installs")


class PluginRating(Base):
    """插件评分"""
    __tablename__ = "plugin_ratings"

    id = Column(Integer, primary_key=True, index=True)
    plugin_id = Column(Integer, ForeignKey("plugins.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    
    rating = Column(Integer, nullable=False)  # 1-5 星
    comment = Column(Text)
    
    created_at = Column(DateTime, default=datetime.utcnow)

    # 关系
    plugin = relationship("Plugin", back_populates="ratings")


class PluginReview(Base):
    """插件审核记录"""
    __tablename__ = "plugin_reviews"

    id = Column(Integer, primary_key=True, index=True)
    plugin_id = Column(Integer, ForeignKey("plugins.id", ondelete="CASCADE"), nullable=False)
    reviewer_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    
    status = Column(Enum(PluginStatus), nullable=False)
    comment = Column(Text)  # 审核意见
    
    created_at = Column(DateTime, default=datetime.utcnow)


class PluginProxy(Base):
    """插件代理分成记录"""
    __tablename__ = "plugin_proxies"

    id = Column(Integer, primary_key=True, index=True)
    plugin_id = Column(Integer, ForeignKey("plugins.id", ondelete="CASCADE"), nullable=False)
    agent_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    buyer_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    
    amount = Column(Float, nullable=False)  # 插件售价
    commission = Column(Float, nullable=False)  # 代理佣金
    commission_rate = Column(Float, nullable=False)  # 佣金比例
    
    created_at = Column(DateTime, default=datetime.utcnow)


class PluginFeedback(Base):
    """用户给插件作者的问题反馈。

    只有真正把插件装到自己机器人上的人才能提（接口层校验），
    作者在「我的插件」里回复，回复后状态自动置为 resolved。
    """
    __tablename__ = "plugin_feedbacks"

    id = Column(Integer, primary_key=True, index=True)
    plugin_id = Column(
        Integer, ForeignKey("plugins.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # 反馈是基于哪一次安装提的；卸载后留空，反馈本身保留
    install_id = Column(
        Integer, ForeignKey("plugin_installs.id", ondelete="SET NULL"), nullable=True
    )

    title = Column(String(120), nullable=False)
    content = Column(Text, nullable=False)
    status = Column(String(16), default="open")  # open / resolved
    reply = Column(Text, nullable=True)           # 作者回复
    replied_at = Column(DateTime, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
