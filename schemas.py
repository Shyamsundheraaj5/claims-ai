from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Literal
from pydantic import BaseModel, ConfigDict, EmailStr, Field, computed_field, field_validator

from rules import evaluate_policy_checks, get_rules


class ClaimStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class UserRole(str, Enum):
    EMPLOYEE = "employee"
    REVIEWER = "reviewer"
    ADMIN = "admin"


class DetailEntry(BaseModel):
    key: str = Field(..., min_length=1, max_length=60, examples=["pnr"])
    value: str = Field(..., min_length=1, max_length=200, examples=["UE747D"])


class TimelineEvent(BaseModel):
    event: str = Field(..., min_length=1, max_length=100, examples=["towing_receipt"])
    event_date: date = Field(..., examples=["2026-11-08"])


class LineItem(BaseModel):
    description: str = Field(..., min_length=1, max_length=200)
    amount: Decimal = Field(..., description="Line item amount (negative for credits/refunds)")
    source: Literal["invoice", "ancillary", "credit_note"] = Field(
        default="invoice",
        description=(
            "'invoice' for primary workshop/repair invoice lines, "
            "'ancillary' for separate receipts like towing or parking, "
            "'credit_note' for refunds/discounts/credit notes."
        ),
    )


# 1. What the user sends in POST /claims
class ClaimCreate(BaseModel):
    title: str = Field(..., min_length=3, max_length=100, examples=["Team Lunch"])
    claim_number: str | None = Field(
        default=None,
        max_length=100,
        description="Claim reference number if present on the document (e.g., MTR/26/0917/00482)",
        examples=["MTR/26/0917/00482"],
    )
    amount: Decimal = Field(
        ...,
        gt=0,
        le=10_000_000,
        description="Total amount claimed (not estimated repair cost or indicative net amount)",
        examples=[40000.0],
    )
    estimated_repair_cost: Decimal | None = Field(
        default=None,
        gt=0,
        le=10_000_000,
        description=(
            "Final repair invoice total if present; otherwise the estimated repair cost. "
            "If both an initial estimate and a final invoice exist, always prefer the final invoice total."
        ),
        examples=[44840.0],
    )
    indicative_net_amount: Decimal | None = Field(
        default=None,
        gt=0,
        le=10_000_000,
        description="Indicative net amount if listed separately on the document",
        examples=[38000.0],
    )
    currency: str = Field(default="INR", pattern=r"^[A-Z]{3}$", examples=["INR"])
    category: str = Field(..., examples=["Food", "Travel", "Medical"])
    expense_date: date = Field(
        ...,
        description=(
            "Date the incident or expense occurred. Do not use the claim submission date, "
            "declaration date, document generation date, or processing date."
        ),
        examples=["2026-12-12"],
    )
    incident_date: date | None = Field(
        default=None,
        description="Date of the incident if listed separately from expense_date or submission_date",
        examples=["2026-12-12"],
    )
    submission_date: date | None = Field(
        default=None,
        description="Date the claim was submitted or filed if listed separately",
        examples=["2026-12-18"],
    )
    declaration_date: date | None = Field(
        default=None,
        description="Date in the claimant declaration section if listed separately",
        examples=["2026-12-18"],
    )
    driving_licence_number: str | None = Field(
        default=None,
        max_length=50,
        description=(
            "Driving licence number only. Return null if marked NOT PROVIDED, N/A, or absent. "
            "Do not copy the vehicle registration number."
        ),
    )
    police_report_reference: str | None = Field(
        default=None,
        max_length=100,
        description=(
            "Official FIR/police report reference number only. Return null if not provided "
            "or if the document states no police report was made."
        ),
    )
    signature_present: bool | None = Field(
        default=None,
        description=(
            "True only if an actual claimant signature is present. Return false or null for "
            "blank signature lines or placeholder text such as '[SYNTHETIC SIGNATURE PLACEHOLDER]'."
        ),
    )
    timeline: list[TimelineEvent] = Field(
        default_factory=list,
        description=(
            "All dated events in the packet (e.g., accident, towing_receipt, initial_estimate, "
            "repairs_completed, final_invoice, inspection, claim_submitted, declaration_signed, "
            "assessment_worksheet)."
        ),
    )
    details: dict[str, str] = Field(default_factory=dict)

    @field_validator("driving_licence_number", "police_report_reference", mode="before")
    @classmethod
    def normalize_placeholders(cls, v: object) -> object:
        if isinstance(v, str):
            cleaned = v.strip()
            lowered = cleaned.lower()
            if not cleaned or lowered in {"not provided", "n/a", "na", "none", "null", "unknown"}:
                return None
            if "no police report" in lowered or "not provided" in lowered:
                return None
        return v


# 1b. Extended schema used only for AI document extraction
class ClaimExtract(ClaimCreate):
    vendor: str | None = Field(
        default=None,
        max_length=150,
        description="Merchant, store, airline, hotel, restaurant, or service provider name (e.g., 'Sample Stationery Mart').",
    )
    payment_method: str | None = Field(
        default=None,
        max_length=60,
        description="Payment method shown on the receipt (e.g., 'Cash', 'UPI', 'Credit Card', 'Debit Card', 'Net Banking').",
    )
    details: list[DetailEntry] = Field(
        default_factory=list,
        description=(
            "Category-specific key/value details visible on the document. "
            "For travel: passenger_name, pnr, airline, flight_number, origin, destination, payment_method. "
            "For motor: vehicle_registration, policy_number, garage_name. "
            "For medical: patient_name, hospital, doctor. "
            "For general: vendor, payment_method."
        ),
    )
    subtotal: Decimal | None = Field(
        default=None,
        description="Printed pre-tax subtotal on the invoice if listed separately",
    )
    tax_amount: Decimal | None = Field(
        default=None,
        description="Printed GST/tax amount on the invoice if listed separately",
    )
    line_items: list[LineItem] = Field(
        default_factory=list,
        description=(
            "Individual line items across all pages, including embedded or rotated ancillary receipts "
            "(such as towing, parking, or credit notes)."
        ),
    )


class ClaimPacketExtract(BaseModel):
    document_type: Literal["claim", "invoice", "receipt", "other"] = Field(
        default="claim",
        description=(
            "Classify the document first. Use 'claim', 'invoice', or 'receipt' for genuine "
            "expense/insurance claims, bills, payment receipts, and travel/flight/hotel tickets "
            "or booking confirmations showing an amount paid. Use 'other' for offer letters, "
            "appointment letters, grade reports, resumes, contracts, ID cards, or unrelated documents."
        ),
    )
    claims: list[ClaimExtract] = Field(
        default_factory=list,
        description=(
            "One entry per distinct claim, vehicle, or separate reimbursement receipt in the packet. "
            "Do not merge unrelated claims; return an empty list if document_type is 'other'."
        ),
    )


# 2. What the API returns in GET /claims and POST /claims
class AttachmentResponse(BaseModel):
    id: int
    filename: str
    label: str = "supporting"
    content_type: str
    uploaded_by: int
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class RequestedItem(BaseModel):
    id: str
    label: str
    kind: Literal["text", "file"]
    accepted_types: list[Literal["pdf", "png", "jpeg"]] | None = None
    fulfilled: bool = False
    value: str | None = None


class ClaimRequestInfoBody(BaseModel):
    label: str = Field(..., min_length=1, max_length=100)
    kind: Literal["text", "file"] = "file"
    accepted_types: list[Literal["pdf", "png", "jpeg"]] | None = None


class ClaimResponse(ClaimCreate):
    id: int
    user_id: int
    status: ClaimStatus = ClaimStatus.PENDING
    is_closed: bool = False
    version: int = 1
    details: dict[str, str] = Field(default_factory=dict)
    requested_items: list[RequestedItem] = Field(default_factory=list)
    review_warnings: list[str] = Field(default_factory=list)
    verification_report: list[dict] = Field(default_factory=list)
    last_verified_at: datetime | None = None
    last_verified_status: str | None = None
    file_key: str | None = None
    attachments: list[AttachmentResponse] = Field(default_factory=list)
    review_note: str | None = None
    reviewed_by: int | None = None
    reviewed_by_email: str | None = None
    reviewed_at: datetime | None = None
    created_at: datetime

    @computed_field
    @property
    def policy_checks(self) -> list[dict[str, str]]:
        return evaluate_policy_checks(
            category=self.category,
            title=self.title,
            amount=self.amount,
            currency=self.currency,
            expense_date=self.expense_date,
            submitted_on=self.created_at,
            incident_date=self.incident_date,
            submission_date=self.submission_date,
        )

    @computed_field
    @property
    def missing_fields(self) -> list[str]:
        required = get_rules(self.category, self.title)["required_fields"]
        checks = {
            "claim_number": bool(self.claim_number),
            "driving_licence_number": self.driving_licence_number is not None,
            "police_report_reference": self.police_report_reference is not None,
            "signature": bool(self.signature_present),
        }
        return [field for field in required if not checks.get(field, False)]

    # This lets Pydantic read directly from SQLAlchemy models later in Stage 2!
    model_config = ConfigDict(from_attributes=True)

class ClaimReviewRequest(BaseModel):
    status: Literal[ClaimStatus.APPROVED, ClaimStatus.REJECTED]
    review_note: str | None = Field(default=None, max_length=500)
    expected_version: int | None = Field(default=None, ge=1)


class ClaimFollowupRequest(BaseModel):
    note: str = Field(..., min_length=1, max_length=500)


class ClaimUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=100)
    claim_number: str | None = Field(default=None, max_length=100)
    amount: Decimal | None = Field(default=None, gt=0, le=10_000_000)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    category: str | None = None
    expense_date: date | None = None
    driving_licence_number: str | None = Field(default=None, max_length=50)
    police_report_reference: str | None = Field(default=None, max_length=100)
    details: dict[str, str] | None = None


class ClaimProceedRequest(BaseModel):
    reason: str = Field(..., min_length=1, max_length=500)


class AuditLogResponse(BaseModel):
    id: int
    claim_id: int
    actor_id: int
    actor_email: str | None = None
    action: str
    old_status: str | None = None
    new_status: str | None = None
    note: str | None = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=6)


class UserResponse(BaseModel):
    id: int
    email: EmailStr
    role: UserRole = UserRole.EMPLOYEE
    model_config = ConfigDict(from_attributes=True)

class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"