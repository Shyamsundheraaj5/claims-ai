from datetime import date, datetime
from enum import Enum
from pydantic import BaseModel, Field, ConfigDict, EmailStr


class ClaimStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


# 1. What the user sends in POST /claims
class ClaimCreate(BaseModel):
    title: str = Field(..., min_length=3, max_length=100, examples=["Team Lunch"])
    amount: float = Field(..., gt=0, examples=[450.50])
    category: str = Field(..., examples=["Food", "Travel", "Medical"])
    expense_date: date = Field(..., examples=["2026-12-24"])


# 2. What the API returns in GET /claims and POST /claims
class ClaimResponse(ClaimCreate):
    id: int
    status: ClaimStatus = ClaimStatus.PENDING
    created_at: datetime

    # This lets Pydantic read directly from SQLAlchemy models later in Stage 2!
    model_config = ConfigDict(from_attributes=True)

class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=6)

class UserResponse(BaseModel):
    id: int
    email: EmailStr
    model_config = ConfigDict(from_attributes=True)

class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"