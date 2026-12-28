from datetime import date, datetime, timezone
from decimal import Decimal
from sqlalchemy import (
    Boolean,
    DDL,
    Date,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    event,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from database import Base
from schemas import ClaimStatus, UserRole


class Claim(Base):
    __tablename__ = "claims"
    __table_args__ = (
        Index(
            "ix_claims_claim_number_active",
            "claim_number",
            unique=True,
            postgresql_where=text("is_deleted = false"),
            sqlite_where=text("is_deleted = 0"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    title: Mapped[str] = mapped_column(String(100))
    claim_number: Mapped[str | None] = mapped_column(String(100), index=True, nullable=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    estimated_repair_cost: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    indicative_net_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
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
    details: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    requested_items: Mapped[list[dict]] = mapped_column(JSON, default=list)
    review_warnings: Mapped[list[str]] = mapped_column(JSON, default=list)
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_verified_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    verification_report: Mapped[list[dict]] = mapped_column(JSON, default=list)
    file_hash: Mapped[str | None] = mapped_column(
        String(64), index=True, nullable=True
    )
    file_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[ClaimStatus] = mapped_column(
        SAEnum(ClaimStatus), default=ClaimStatus.PENDING
    )
    is_closed: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    review_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))

    user: Mapped["User"] = relationship(back_populates="claims", foreign_keys=[user_id])
    reviewer: Mapped["User | None"] = relationship(foreign_keys=[reviewed_by])
    audit_logs: Mapped[list["AuditLog"]] = relationship(
        back_populates="claim", order_by="AuditLog.created_at"
    )
    attachments: Mapped[list["ClaimAttachment"]] = relationship(
        back_populates="claim", order_by="ClaimAttachment.created_at"
    )

    @property
    def reviewed_by_email(self) -> str | None:
        return self.reviewer.email if self.reviewer else None


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    hashed_password: Mapped[str] = mapped_column(String(255))
    role: Mapped[UserRole] = mapped_column(
        SAEnum(UserRole, name="userrole"),
        default=UserRole.EMPLOYEE,
        server_default=UserRole.EMPLOYEE.name,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    claims: Mapped[list["Claim"]] = relationship(
        back_populates="user", foreign_keys=[Claim.user_id]
    )


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    claim_id: Mapped[int] = mapped_column(ForeignKey("claims.id"), index=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    action: Mapped[str] = mapped_column(String(50))
    old_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    new_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    claim: Mapped["Claim"] = relationship(back_populates="audit_logs")
    actor: Mapped["User"] = relationship(foreign_keys=[actor_id])

    @property
    def actor_email(self) -> str | None:
        return self.actor.email if self.actor else None


class ClaimAttachment(Base):
    __tablename__ = "claim_attachments"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    claim_id: Mapped[int] = mapped_column(ForeignKey("claims.id"), index=True)
    file_key: Mapped[str] = mapped_column(String(255))
    filename: Mapped[str] = mapped_column(String(255))
    label: Mapped[str] = mapped_column(String(100), default="supporting", server_default="supporting")
    content_type: Mapped[str] = mapped_column(String(100))
    file_hash: Mapped[str] = mapped_column(String(64), index=True)
    uploaded_by: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    claim: Mapped["Claim"] = relationship(back_populates="attachments")


class PolicyLimit(Base):
    __tablename__ = "policy_limits"

    category: Mapped[str] = mapped_column(String(30), primary_key=True)
    max_amount_inr: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    submission_deadline_days: Mapped[int] = mapped_column(Integer)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


# Database-level immutability for audit_logs (append-only)
event.listen(
    AuditLog.__table__,
    "after_create",
    DDL(
        "CREATE OR REPLACE FUNCTION prevent_audit_log_mutation() "
        "RETURNS TRIGGER AS $$ "
        "BEGIN "
        "RAISE EXCEPTION 'audit_logs is append-only: %% is not allowed', TG_OP; "
        "END; "
        "$$ LANGUAGE plpgsql;"
    ).execute_if(dialect="postgresql"),
)
event.listen(
    AuditLog.__table__,
    "after_create",
    DDL(
        "DROP TRIGGER IF EXISTS trg_audit_logs_immutable ON audit_logs; "
        "CREATE TRIGGER trg_audit_logs_immutable "
        "BEFORE UPDATE OR DELETE ON audit_logs "
        "FOR EACH ROW EXECUTE FUNCTION prevent_audit_log_mutation();"
    ).execute_if(dialect="postgresql"),
)
event.listen(
    AuditLog.__table__,
    "after_create",
    DDL(
        "CREATE TRIGGER IF NOT EXISTS trg_audit_logs_no_update "
        "BEFORE UPDATE ON audit_logs "
        "BEGIN SELECT RAISE(ABORT, 'audit_logs is append-only'); END;"
    ).execute_if(dialect="sqlite"),
)
event.listen(
    AuditLog.__table__,
    "after_create",
    DDL(
        "CREATE TRIGGER IF NOT EXISTS trg_audit_logs_no_delete "
        "BEFORE DELETE ON audit_logs "
        "BEGIN SELECT RAISE(ABORT, 'audit_logs is append-only'); END;"
    ).execute_if(dialect="sqlite"),
)

    
