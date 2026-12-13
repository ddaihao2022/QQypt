from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class PresetCreate(BaseModel):
    kind: str = Field(..., pattern="^(keyboard|markdown|card)$")
    name: str = Field(..., min_length=1, max_length=80)
    description: Optional[str] = Field(None, max_length=200)
    payload: str = Field(..., description="JSON 字符串，直接塞进回复的 extra_json")


class PresetUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    payload: Optional[str] = None


class PresetOut(BaseModel):
    id: int
    user_id: Optional[int] = None
    kind: str
    name: str
    description: Optional[str] = None
    payload: str
    builtin: bool = False
    use_count: int = 0
    created_at: datetime
    updated_at: Optional[datetime] = None
