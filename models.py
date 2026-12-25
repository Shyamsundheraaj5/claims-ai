from datetime import date, datetime, timezone
from sqlalchemy import Date, DateTime, Enum as SAEnum, Float, ForeignKey, JSON, String
from sqlalchemy.orm import Mapped, mapped_column, relationship
from database import Base
from schemas import ClaimStatus


class Claim(Base):
    __tablename__ = "claims"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    title: Mapped[str] = mapped_column(String(100))
    claim_number: Mapped[str | None] = mapped_column(
        String(100), unique=True, index=True, nullable=True
    )
    amount: Mapped[float] = mapped_column(Float)
    estimated_repair_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    indicative_net_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    category: Mapped[str] = mapped_column(String(50))
    expense_date: Mapped[date] = mapped_column(Date)
    incident_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    submission_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    declaration_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    driving_licence_number: Mapped[str | None] = mapped_column(String(50), nullable=True)
    police_report_reference: Mapped[str | None] = mapped_column(String(100), nullable=True)
    signature_present: Mapped[bool | None] = mapped_column(nullable=True)
    timeline: Mapped[list[dict]] = mapped_column(JSON, default=list)
    review_warnings: Mapped[list[str]] = mapped_column(JSON, default=list)
    file_hash: Mapped[str | None] = mapped_column(
        String(64), unique=True, index=True, nullable=True
    )
    status: Mapped[ClaimStatus] = mapped_column(
        SAEnum(ClaimStatus), default=ClaimStatus.PENDING
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))

    user: Mapped["User"] = relationship(back_populates="claims")

class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    hashed_password: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    claims: Mapped[list["Claim"]] = relationship(back_populates="user")

    
