from pydantic import BaseModel, Field
from typing import Optional
from datetime import datetime


class AgentLevelCreate(BaseModel):
    level: int = Field(..., description="等级（1-5）")
    name: str = Field(..., description="等级名称")
    discount: float = Field(..., ge=0, le=1, description="折扣（0-1）")
    price: float = Field(..., ge=0, description="价格")
    description: Optional[str] = Field(None, description="描述")


class AgentLevelInfo(BaseModel):
    id: int
    level: int
    name: str
    discount: float
    price: float
    description: Optional[str]
    created_at: datetime
    
    class Config:
        from_attributes = True


class AgentCardCreate(BaseModel):
    code: str = Field(..., description="卡密")
    balance: float = Field(..., ge=0, description="充值金额")
    expire_days: Optional[int] = Field(None, description="有效天数")


class AgentCardBatch(BaseModel):
    count: int = Field(..., ge=1, le=1000, description="生成数量")
    agent_id: int = Field(..., description="代理 ID")
    balance: float = Field(..., ge=0, description="充值金额")
    expire_days: Optional[int] = Field(None, description="有效天数")


class AgentCardInfo(BaseModel):
    id: int
    code: str
    agent_id: int
    balance: float
    expire_days: Optional[int]
    used: bool
    used_by: Optional[int]
    used_at: Optional[datetime]
    created_at: datetime
    
    class Config:
        from_attributes = True


class AgentBalanceLogInfo(BaseModel):
    id: int
    user_id: int
    amount: float
    type: str
    description: Optional[str]
    created_at: datetime
    
    class Config:
        from_attributes = True
