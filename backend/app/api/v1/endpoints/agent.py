from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from typing import List, Optional
from datetime import datetime

from app.db.base import get_db
from app.models.agent import AgentLevel, AgentCard, AgentBalanceLog
from app.models.user import User, UserRole
from app.api.deps import get_current_user, require_admin
from app.schemas.agent import (
    AgentLevelCreate, AgentLevelInfo,
    AgentCardCreate, AgentCardInfo, AgentCardBatch,
    AgentBalanceLogInfo
)

router = APIRouter()


# ========== 代理等级管理（管理员） ==========

@router.get("/levels", response_model=List[AgentLevelInfo])
async def list_agent_levels(
    db: Session = Depends(get_db)
):
    """获取代理等级列表（公开）"""
    levels = db.query(AgentLevel).order_by(AgentLevel.level.asc()).all()
    return levels


@router.post("/levels", response_model=AgentLevelInfo, status_code=status.HTTP_201_CREATED)
async def create_agent_level(
    level_data: AgentLevelCreate,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db)
):
    """创建代理等级（管理员）"""
    # 检查等级是否已存在
    existing = db.query(AgentLevel).filter(AgentLevel.level == level_data.level).first()
    
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="等级已存在"
        )
    
    new_level = AgentLevel(**level_data.dict())
    
    db.add(new_level)
    db.commit()
    db.refresh(new_level)
    
    return new_level


@router.put("/levels/{level_id}", response_model=AgentLevelInfo)
async def update_agent_level(
    level_id: int,
    level_data: AgentLevelCreate,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db)
):
    """更新代理等级"""
    level = db.query(AgentLevel).filter(AgentLevel.id == level_id).first()
    
    if not level:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="等级不存在"
        )
    
    for key, value in level_data.dict(exclude_unset=True).items():
        setattr(level, key, value)
    
    db.commit()
    db.refresh(level)
    
    return level


@router.delete("/levels/{level_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_agent_level(
    level_id: int,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db)
):
    """删除代理等级"""
    level = db.query(AgentLevel).filter(AgentLevel.id == level_id).first()
    
    if not level:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="等级不存在"
        )
    
    db.delete(level)
    db.commit()


# ========== 卡密管理 ==========

@router.get("/cards", response_model=List[AgentCardInfo])
async def list_agent_cards(
    skip: int = 0,
    limit: int = 50,
    used: Optional[bool] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """获取我的卡密列表（代理）"""
    if current_user.role != UserRole.AGENT and current_user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="仅代理可查看"
        )
    
    query = db.query(AgentCard)
    
    # 管理员查看全部，代理仅查看自己的
    if current_user.role == UserRole.AGENT:
        query = query.filter(AgentCard.agent_id == current_user.id)
    
    # 筛选
    if used is not None:
        query = query.filter(AgentCard.used == used)
    
    cards = query.order_by(AgentCard.created_at.desc()).offset(skip).limit(limit).all()
    
    return cards


@router.post("/cards/batch", response_model=dict, status_code=status.HTTP_201_CREATED)
async def create_agent_cards_batch(
    batch_data: AgentCardBatch,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db)
):
    """批量生成卡密（管理员）"""
    import random
    import string
    
    cards = []
    
    for _ in range(batch_data.count):
        # 生成卡密（格式：YPT-XXXX-XXXX-XXXX）
        code = "YPT-" + "-".join([
            "".join(random.choices(string.ascii_uppercase + string.digits, k=4))
            for _ in range(3)
        ])
        
        new_card = AgentCard(
            code=code,
            agent_id=batch_data.agent_id,
            balance=batch_data.balance,
            expire_days=batch_data.expire_days,
            used=False
        )
        
        cards.append(new_card)
        db.add(new_card)
    
    db.commit()
    
    return {
        "message": f"成功生成 {batch_data.count} 张卡密",
        "cards": [{"code": card.code, "balance": card.balance} for card in cards]
    }


@router.post("/cards/use", response_model=dict)
async def use_agent_card(
    code: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """使用卡密充值"""
    card = db.query(AgentCard).filter(AgentCard.code == code).first()
    
    if not card:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="卡密不存在"
        )
    
    if card.used:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="卡密已被使用"
        )
    
    # 标记已使用
    card.used = True
    card.used_by = current_user.id
    card.used_at = datetime.utcnow()
    
    # 充值余额
    current_user.balance += card.balance
    
    # 记录日志
    log = AgentBalanceLog(
        user_id=current_user.id,
        amount=card.balance,
        type="recharge",
        description=f"卡密充值: {code}"
    )
    
    db.add(log)
    db.commit()
    
    return {
        "message": "充值成功",
        "amount": card.balance,
        "new_balance": current_user.balance
    }


# ========== 余额日志 ==========

@router.get("/balance/logs", response_model=List[AgentBalanceLogInfo])
async def list_balance_logs(
    skip: int = 0,
    limit: int = 50,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """获取余额变动日志"""
    logs = db.query(AgentBalanceLog).filter(
        AgentBalanceLog.user_id == current_user.id
    ).order_by(AgentBalanceLog.created_at.desc()).offset(skip).limit(limit).all()
    
    return logs


# ========== 代理申请 ==========

@router.post("/apply")
async def apply_agent(
    level_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """申请成为代理"""
    if current_user.role == UserRole.AGENT:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="您已是代理"
        )
    
    # 获取等级
    level = db.query(AgentLevel).filter(AgentLevel.id == level_id).first()
    
    if not level:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="等级不存在"
        )
    
    # 检查余额
    if current_user.balance < level.price:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="余额不足"
        )
    
    # 扣费
    current_user.balance -= level.price
    current_user.role = UserRole.AGENT
    current_user.agent_level_id = level.id
    
    # 记录日志
    log = AgentBalanceLog(
        user_id=current_user.id,
        amount=-level.price,
        type="purchase",
        description=f"购买代理等级: {level.name}"
    )
    
    db.add(log)
    db.commit()
    
    return {
        "message": "申请成功",
        "level": level.name,
        "discount": level.discount
    }


# ========== 代理统计 ==========

@router.get("/stats")
async def get_agent_stats(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """获取代理统计数据"""
    if current_user.role != UserRole.AGENT:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="仅代理可查看"
        )
    
    # 统计卡密数量
    total_cards = db.query(AgentCard).filter(AgentCard.agent_id == current_user.id).count()
    used_cards = db.query(AgentCard).filter(
        AgentCard.agent_id == current_user.id,
        AgentCard.used == True
    ).count()
    
    # 统计收益
    earnings = db.query(AgentBalanceLog).filter(
        AgentBalanceLog.user_id == current_user.id,
        AgentBalanceLog.type == "commission"
    ).all()
    
    total_earnings = sum(log.amount for log in earnings)
    
    return {
        "total_cards": total_cards,
        "used_cards": used_cards,
        "unused_cards": total_cards - used_cards,
        "total_earnings": total_earnings,
        "current_balance": current_user.balance
    }
