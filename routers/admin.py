"""Admin-only endpoints for role management, expense policy limits, and audit history."""

from datetime import datetime, timezone
from decimal import Decimal
import logging

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from auth import require_role
from database import get_db
from models import AuditLog, PolicyLimit, User
import rules
from schemas import AuditLogResponse, UserResponse, UserRole

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/admin", tags=["Admin"])


class RoleUpdateRequest(BaseModel):
    role: UserRole


class LimitUpdateRequest(BaseModel):
    max_amount_inr: Decimal = Field(..., gt=0, le=10_000_000)
    submission_deadline_days: int = Field(..., ge=1, le=365)


@router.get("/users", response_model=list[UserResponse])
def list_users(
    db: Session = Depends(get_db),
    _: User = Depends(require_role(UserRole.ADMIN)),
):
    return db.scalars(select(User).order_by(User.id.asc())).all()


@router.patch("/users/{user_id}/role", response_model=UserResponse)
def update_user_role(
    user_id: int,
    body: RoleUpdateRequest,
    db: Session = Depends(get_db),
    current_admin: User = Depends(require_role(UserRole.ADMIN)),
):
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if target.id == current_admin.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Admins cannot change their own role.",
        )
    if target.role == UserRole.ADMIN and body.role != UserRole.ADMIN:
        admin_count = db.scalar(
            select(func.count()).select_from(User).where(User.role == UserRole.ADMIN)
        )
        if (admin_count or 0) <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot remove the last admin.",
            )

    old_role = target.role.value
    target.role = body.role
    db.commit()
    db.refresh(target)
    logger.info(
        "Admin role change: actor_id=%s actor_email=%s target_id=%s target_email=%s %s -> %s",
        current_admin.id,
        current_admin.email,
        target.id,
        target.email,
        old_role,
        body.role.value,
    )
    return target


@router.get("/limits")
def get_expense_limits(
    db: Session = Depends(get_db),
    _: User = Depends(require_role(UserRole.ADMIN)),
):
    saved = {row.category: row for row in db.scalars(select(PolicyLimit)).all()}
    result = []
    for cat, cfg in rules.CATEGORY_RULES.items():
        if cat in saved:
            row = saved[cat]
            cfg["max_amount_inr"] = row.max_amount_inr
            cfg["submission_deadline_days"] = row.submission_deadline_days
            result.append({
                "category": cat,
                "max_amount_inr": str(row.max_amount_inr),
                "submission_deadline_days": row.submission_deadline_days,
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            })
        else:
            result.append({
                "category": cat,
                "max_amount_inr": str(cfg["max_amount_inr"]),
                "submission_deadline_days": cfg["submission_deadline_days"],
                "updated_at": None,
            })
    return result


@router.patch("/limits/{category}")
def update_expense_limit(
    category: str,
    body: LimitUpdateRequest,
    db: Session = Depends(get_db),
    current_admin: User = Depends(require_role(UserRole.ADMIN)),
):
    key = category.strip().lower()
    if key not in rules.CATEGORY_RULES:
        raise HTTPException(status_code=404, detail=f"Unknown category '{category}'.")
    cfg = rules.CATEGORY_RULES[key]
    old_amt = str(cfg["max_amount_inr"])
    old_days = cfg["submission_deadline_days"]
    new_amt = body.max_amount_inr.quantize(Decimal("0.01"))
    new_days = body.submission_deadline_days
    effective_at = datetime.now(timezone.utc)

    row = db.get(PolicyLimit, key)
    if row is None:
        row = PolicyLimit(
            category=key,
            max_amount_inr=new_amt,
            submission_deadline_days=new_days,
            updated_by=current_admin.id,
            updated_at=effective_at,
        )
        db.add(row)
    else:
        row.max_amount_inr = new_amt
        row.submission_deadline_days = new_days
        row.updated_by = current_admin.id
        row.updated_at = effective_at
    db.commit()

    cfg["max_amount_inr"] = new_amt
    cfg["submission_deadline_days"] = new_days
    logger.info(
        "Admin limit change: actor_id=%s actor_email=%s category=%s max_inr=%s->%s deadline_days=%s->%s effective_at=%s",
        current_admin.id,
        current_admin.email,
        key,
        old_amt,
        new_amt,
        old_days,
        new_days,
        effective_at.isoformat(),
    )
    return {
        "category": key,
        "max_amount_inr": str(new_amt),
        "submission_deadline_days": new_days,
        "effective_at": effective_at.isoformat(),
    }


@router.get("/audit", response_model=list[AuditLogResponse])
def list_all_audit_logs(
    db: Session = Depends(get_db),
    _: User = Depends(require_role(UserRole.ADMIN)),
):
    return db.scalars(
        select(AuditLog).order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(200)
    ).all()
