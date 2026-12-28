import csv
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import io
from pathlib import Path
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from google import genai
from google.genai import types
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from auth import get_current_user, require_role
from database import get_db
from models import AuditLog, Claim, ClaimAttachment, User
from rules import evaluate_policy_checks
from schemas import (
    AttachmentResponse,
    AuditLogResponse,
    ClaimCreate,
    ClaimFollowupRequest,
    ClaimProceedRequest,
    ClaimRequestInfoBody,
    ClaimResponse,
    ClaimReviewRequest,
    ClaimStatus,
    ClaimUpdate,
    UserRole,
)
from services.extraction import (
    extract_claim_packet,
    validate_and_build_claim,
    verify_proofs_with_ai,
)
from services.files import (
    DEFAULT_UPLOAD_DIR,
    EXT_BY_TYPE,
    MIME_TO_SHORT,
    read_and_validate_upload,
    remove_upload,
    save_upload,
    serve_stored_file,
)

router = APIRouter(prefix="/claims", tags=["Claims"])

UPLOAD_DIR = DEFAULT_UPLOAD_DIR


VENDOR_DETAIL_KEYS = ("vendor", "merchant", "airline", "hospital", "garage_name", "hotel", "provider")


def _vendor_key(claim: Claim) -> str:
    details = claim.details or {}
    lowered = {str(k).strip().lower(): str(v).strip().lower() for k, v in details.items() if v}
    for key in VENDOR_DETAIL_KEYS:
        if lowered.get(key):
            return lowered[key]
    return (claim.title or "").strip().lower()


def _find_duplicate_warnings(db: Session, claim: Claim) -> list[str]:
    candidates = db.scalars(
        select(Claim).where(
            Claim.id != claim.id,
            Claim.is_deleted.is_(False),
            Claim.expense_date == claim.expense_date,
            Claim.amount == claim.amount,
            Claim.currency == claim.currency,
        )
    ).all()
    target_vendor = _vendor_key(claim)
    if not target_vendor:
        return []
    matches = [c.id for c in candidates if _vendor_key(c) == target_vendor]
    if not matches:
        return []
    ids_str = ", ".join(f"#{cid}" for cid in matches[:5])
    return [f"Possible duplicate: matches claim {ids_str} (same vendor/title, date, and amount)."]


def _merge_warnings(existing: list[str], extra: list[str]) -> list[str]:
    base = [w for w in (existing or []) if not w.startswith("Possible duplicate:")]
    return [*base, *extra]


def _csv_cell(value: object) -> str:
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{text}"
    return text


def get_genai_client(request: Request) -> genai.Client:
    return request.state.llm


@router.post("/{claim_id}/verify", response_model=ClaimResponse)
async def verify_claim_proofs(
    claim_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    client: genai.Client = Depends(get_genai_client),
):
    """Extract fields from attached proof(s) and compare against user-submitted claim values."""
    claim = db.get(Claim, claim_id)
    if not claim or claim.is_deleted:
        raise HTTPException(status_code=404, detail="Claim not found")
    if current_user.role == UserRole.EMPLOYEE and claim.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to verify this claim.",
        )
    if not claim.attachments:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No attached proofs to verify. Attach a PDF or image first.",
        )

    parts = []
    base_dir = UPLOAD_DIR.resolve()
    for att in claim.attachments:
        file_path = (base_dir / att.file_key).resolve()
        if base_dir in file_path.parents and file_path.exists():
            data = await run_in_threadpool(file_path.read_bytes)
            parts.append(types.Part.from_bytes(data=data, mime_type=att.content_type))
    if not parts:
        raise HTTPException(status_code=404, detail="Attached files not found on disk.")

    mismatches, report = await verify_proofs_with_ai(client, claim, parts)
    dup_warnings = _find_duplicate_warnings(db, claim)

    claim.review_warnings = [*mismatches, *dup_warnings]
    claim.verification_report = report
    claim.last_verified_at = datetime.now(timezone.utc)
    claim.last_verified_status = "mismatch" if mismatches else "verified"
    note = (
        "Proof verified: claimed values match attached proof(s)."
        if not mismatches
        else f"Proof check found {len(mismatches)} mismatch(es)."
    )
    db.add(
        AuditLog(
            claim_id=claim.id,
            actor_id=current_user.id,
            action="verified",
            old_status=claim.status.value,
            new_status=claim.status.value,
            note=note,
        )
    )
    db.commit()
    db.refresh(claim)
    return claim


@router.post("/prefill")
async def prefill_claim_from_receipt(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    client: genai.Client = Depends(get_genai_client),
):
    """Extract fields from a receipt for employee review before submitting (does not save)."""
    file_bytes = await read_and_validate_upload(file)
    packet = await extract_claim_packet(client, file_bytes, file.content_type)
    first = packet.claims[0]
    details_dict = {entry.key: entry.value for entry in first.details}
    if first.vendor:
        details_dict["vendor"] = first.vendor.strip()
    if first.payment_method:
        details_dict["payment_method"] = first.payment_method.strip()
    return {
        "document_type": packet.document_type,
        "title": first.title,
        "claim_number": first.claim_number,
        "amount": str(first.amount.quantize(Decimal("0.01"))) if hasattr(first.amount, "quantize") else str(first.amount),
        "currency": first.currency,
        "category": first.category,
        "expense_date": str(first.expense_date),
        "vendor": first.vendor,
        "payment_method": first.payment_method,
        "details": details_dict,
    }


@router.post("/upload", response_model=list[ClaimResponse], status_code=status.HTTP_201_CREATED)
async def upload_claim_receipt(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    client: genai.Client = Depends(get_genai_client),
):
    file_bytes = await read_and_validate_upload(file)
    file_hash = hashlib.sha256(file_bytes).hexdigest()
    existing_claim = db.scalar(
        select(Claim).where(Claim.file_hash == file_hash, Claim.is_deleted.is_(False))
    )
    if existing_claim:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Duplicate document: already uploaded as claim #{existing_claim.id}.",
        )

    packet = await extract_claim_packet(client, file_bytes, file.content_type)

    file_key = await run_in_threadpool(save_upload, file_bytes, file.content_type, UPLOAD_DIR)
    new_claims = [
        validate_and_build_claim(item, current_user.id, file_hash, file_key)
        for item in packet.claims
    ]
    db.add_all(new_claims)
    try:
        db.flush()
        for c in new_claims:
            dups = _find_duplicate_warnings(db, c)
            if dups:
                c.review_warnings = _merge_warnings(c.review_warnings, dups)
            db.add(
                ClaimAttachment(
                    claim_id=c.id,
                    file_key=file_key,
                    filename=file.filename or f"document{EXT_BY_TYPE[file.content_type]}",
                    label="main",
                    content_type=file.content_type,
                    file_hash=file_hash,
                    uploaded_by=current_user.id,
                )
            )
            db.add(
                AuditLog(
                    claim_id=c.id,
                    actor_id=current_user.id,
                    action="uploaded",
                    old_status=None,
                    new_status=c.status.value,
                    note=f"Uploaded via {file.filename or 'document'}",
                )
            )
        db.commit()
    except IntegrityError:
        db.rollback()
        await run_in_threadpool(remove_upload, file_key, UPLOAD_DIR)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Duplicate claim detected: a claim with the same claim number already exists.",
        )
    for c in new_claims:
        db.refresh(c)
    return new_claims


@router.get("", response_model=list[ClaimResponse])
def get_claims(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    stmt = select(Claim).where(Claim.is_deleted.is_(False))
    if current_user.role == UserRole.EMPLOYEE:
        stmt = stmt.where(Claim.user_id == current_user.id)
    return db.scalars(stmt.order_by(Claim.id.desc())).all()


@router.post("", response_model=ClaimResponse, status_code=status.HTTP_201_CREATED)
def create_claim(
    claim: ClaimCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    new_claim = Claim(**claim.model_dump(), user_id=current_user.id)
    db.add(new_claim)
    try:
        db.flush()
        dups = _find_duplicate_warnings(db, new_claim)
        if dups:
            new_claim.review_warnings = _merge_warnings(new_claim.review_warnings, dups)
        db.add(
            AuditLog(
                claim_id=new_claim.id,
                actor_id=current_user.id,
                action="created",
                old_status=None,
                new_status=new_claim.status.value,
                note="Created manually",
            )
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Duplicate claim detected: a claim with the same claim number already exists.",
        )
    db.refresh(new_claim)
    return new_claim


@router.get("/export")
def export_claims_csv(
    status_filter: ClaimStatus | None = Query(default=None, alias="status"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Export visible active claims as CSV (formula-injection safe)."""
    stmt = select(Claim).where(Claim.is_deleted.is_(False))
    if current_user.role == UserRole.EMPLOYEE:
        stmt = stmt.where(Claim.user_id == current_user.id)
    if status_filter is not None:
        stmt = stmt.where(Claim.status == status_filter)
    claims = db.scalars(stmt.order_by(Claim.id.desc())).all()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "id",
        "claim_number",
        "title",
        "category",
        "amount",
        "currency",
        "expense_date",
        "status",
        "is_closed",
        "last_verified_status",
        "policy_violations",
        "warnings",
        "reviewed_by_email",
        "reviewed_at",
        "created_at",
    ])
    for c in claims:
        checks = evaluate_policy_checks(
            category=c.category,
            title=c.title,
            amount=c.amount,
            currency=c.currency,
            expense_date=c.expense_date,
            submitted_on=c.created_at,
            incident_date=c.incident_date,
            submission_date=c.submission_date,
        )
        violations = "; ".join(ch["detail"] for ch in checks if ch["status"] == "failed")
        warnings = "; ".join(c.review_warnings or [])
        writer.writerow([
            _csv_cell(c.id),
            _csv_cell(c.claim_number),
            _csv_cell(c.title),
            _csv_cell(c.category),
            _csv_cell(c.amount),
            _csv_cell(c.currency),
            _csv_cell(c.expense_date),
            _csv_cell(c.status.value),
            _csv_cell(c.is_closed),
            _csv_cell(c.last_verified_status),
            _csv_cell(violations),
            _csv_cell(warnings),
            _csv_cell(c.reviewed_by_email),
            _csv_cell(c.reviewed_at.isoformat() if c.reviewed_at else ""),
            _csv_cell(c.created_at.isoformat() if c.created_at else ""),
        ])

    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="claims_export.csv"'},
    )


@router.get("/{claim_id}", response_model=ClaimResponse)
def get_claim(
    claim_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    claim = db.get(Claim, claim_id)
    if not claim or claim.is_deleted:
        raise HTTPException(status_code=404, detail="Claim not found")
    if current_user.role == UserRole.EMPLOYEE and claim.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Claim not found")
    return claim


@router.patch("/{claim_id}", response_model=ClaimResponse)
def update_claim(
    claim_id: int,
    updates: ClaimUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    claim = db.get(Claim, claim_id)
    if not claim or claim.is_deleted:
        raise HTTPException(status_code=404, detail="Claim not found")
    if claim.is_closed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Claim is permanently closed and cannot be updated.",
        )
    if current_user.role != UserRole.ADMIN and claim.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the claim owner or an admin can update this claim.",
        )
    data = updates.model_dump(exclude_unset=True)
    if not data:
        return claim
    for field, value in data.items():
        if field == "details" and value is not None:
            claim.details = {**(claim.details or {}), **value}
            # Auto-fulfill any matching text requests from reviewer/admin
            if claim.requested_items:
                lowered = {k.strip().lower(): v for k, v in value.items()}
                updated_reqs = []
                for req in claim.requested_items:
                    if not req.get("fulfilled") and req.get("kind") == "text":
                        match_val = lowered.get(req.get("label", "").strip().lower())
                        if match_val is not None:
                            req = {**req, "fulfilled": True, "value": str(match_val)}
                    updated_reqs.append(req)
                claim.requested_items = updated_reqs
        else:
            setattr(claim, field, value)
    if claim.last_verified_status is not None:
        claim.last_verified_status = "stale"
    claim.version = (claim.version or 1) + 1
    claim.review_warnings = _merge_warnings(claim.review_warnings, _find_duplicate_warnings(db, claim))
    db.add(
        AuditLog(
            claim_id=claim.id,
            actor_id=current_user.id,
            action="updated",
            old_status=claim.status.value,
            new_status=claim.status.value,
            note=f"Updated fields: {', '.join(sorted(data.keys()))}",
        )
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Duplicate claim detected: a claim with the same claim number already exists.",
        )
    db.refresh(claim)
    return claim


@router.post("/{claim_id}/request-info", response_model=ClaimResponse)
def request_claim_info(
    claim_id: int,
    body: ClaimRequestInfoBody,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.REVIEWER, UserRole.ADMIN)),
):
    """Allow a reviewer or admin to request an extra text field or document proof."""
    claim = db.get(Claim, claim_id)
    if not claim or claim.is_deleted:
        raise HTTPException(status_code=404, detail="Claim not found")
    if claim.is_closed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Claim is permanently closed.",
        )
    label = body.label.strip()
    if not label:
        raise HTTPException(status_code=422, detail="Label cannot be empty.")

    new_item = {
        "id": uuid.uuid4().hex[:8],
        "label": label,
        "kind": body.kind,
        "accepted_types": body.accepted_types if body.kind == "file" else None,
        "fulfilled": False,
        "value": None,
    }
    claim.requested_items = [*(claim.requested_items or []), new_item]
    db.add(
        AuditLog(
            claim_id=claim.id,
            actor_id=current_user.id,
            action="info_requested",
            old_status=claim.status.value,
            new_status=claim.status.value,
            note=f"Requested {body.kind}: {label}",
        )
    )
    db.commit()
    db.refresh(claim)
    return claim


@router.patch("/{claim_id}/review", response_model=ClaimResponse)
def review_claim(
    claim_id: int,
    review: ClaimReviewRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.REVIEWER, UserRole.ADMIN)),
):
    claim = db.get(Claim, claim_id)
    if not claim or claim.is_deleted:
        raise HTTPException(status_code=404, detail="Claim not found")
    if claim.is_closed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Claim is permanently closed and cannot be modified.",
        )
    if claim.user_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Users cannot approve, reject, or override their own claims.",
        )
    if claim.status != ClaimStatus.PENDING and current_user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only an admin can change an already-reviewed claim.",
        )
    note = review.review_note.strip() if review.review_note else ""
    if review.status == ClaimStatus.REJECTED and not note:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A non-empty review_note is required when rejecting a claim.",
        )

    expected_v = review.expected_version if review.expected_version is not None else claim.version
    if claim.version != expected_v:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Claim was modified by another reviewer. Refresh and try again.",
        )

    old_status = claim.status.value
    res = db.execute(
        update(Claim)
        .where(
            Claim.id == claim_id,
            Claim.version == expected_v,
            Claim.is_deleted.is_(False),
            Claim.is_closed.is_(False),
        )
        .values(
            status=review.status,
            review_note=note or None,
            reviewed_by=current_user.id,
            reviewed_at=datetime.now(timezone.utc),
            version=expected_v + 1,
        )
    )
    if res.rowcount != 1:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Claim was modified by another reviewer. Refresh and try again.",
        )
    db.add(
        AuditLog(
            claim_id=claim.id,
            actor_id=current_user.id,
            action=review.status.value,
            old_status=old_status,
            new_status=review.status.value,
            note=note or None,
        )
    )
    db.commit()
    db.refresh(claim)
    return claim


@router.post("/{claim_id}/followup", response_model=ClaimResponse)
def followup_claim(
    claim_id: int,
    body: ClaimFollowupRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    claim = db.get(Claim, claim_id)
    if not claim or claim.is_deleted:
        raise HTTPException(status_code=404, detail="Claim not found")
    if claim.is_closed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Claim is permanently closed and cannot be appealed.",
        )
    if claim.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the claim owner can submit a follow-up.",
        )
    if claim.status != ClaimStatus.REJECTED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Follow-ups can only be submitted on rejected claims.",
        )
    note = body.note.strip()
    if not note:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A non-empty follow-up note is required.",
        )

    old_status = claim.status.value
    claim.status = ClaimStatus.PENDING
    claim.version = (claim.version or 1) + 1
    db.add(
        AuditLog(
            claim_id=claim.id,
            actor_id=current_user.id,
            action="followup",
            old_status=old_status,
            new_status=ClaimStatus.PENDING.value,
            note=note,
        )
    )
    db.commit()
    db.refresh(claim)
    return claim


@router.post("/{claim_id}/close", response_model=ClaimResponse)
def close_claim(
    claim_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.ADMIN)),
):
    claim = db.get(Claim, claim_id)
    if not claim or claim.is_deleted:
        raise HTTPException(status_code=404, detail="Claim not found")
    if claim.is_closed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Claim is already permanently closed.",
        )
    if claim.status == ClaimStatus.PENDING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot close a pending claim. Approve or reject it first.",
        )
    if claim.user_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admins cannot close their own claims.",
        )
    claim.is_closed = True
    claim.version = (claim.version or 1) + 1
    db.add(
        AuditLog(
            claim_id=claim.id,
            actor_id=current_user.id,
            action="closed",
            old_status=claim.status.value,
            new_status=claim.status.value,
            note="Permanently closed by admin",
        )
    )
    db.commit()
    db.refresh(claim)
    return claim


@router.post("/{claim_id}/proceed", response_model=ClaimResponse)
def proceed_without_proof(
    claim_id: int,
    body: ClaimProceedRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Explicitly record the claimer's decision to proceed despite missing proof(s)."""
    claim = db.get(Claim, claim_id)
    if not claim or claim.is_deleted:
        raise HTTPException(status_code=404, detail="Claim not found")
    if claim.is_closed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Claim is permanently closed.",
        )
    if claim.user_id != current_user.id and current_user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the claim owner or an admin can confirm proceeding without proof.",
        )
    reason = body.reason.strip()
    if not reason:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Please provide a reason for proceeding without the missing proof.",
        )
    db.add(
        AuditLog(
            claim_id=claim.id,
            actor_id=current_user.id,
            action="proceeded_without_proof",
            old_status=claim.status.value,
            new_status=claim.status.value,
            note=reason,
        )
    )
    db.commit()
    db.refresh(claim)
    return claim


@router.post("/{claim_id}/attachments", response_model=AttachmentResponse, status_code=status.HTTP_201_CREATED)
async def add_claim_attachment(
    claim_id: int,
    file: UploadFile = File(...),
    label: str = Form(default="supporting"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    claim = db.get(Claim, claim_id)
    if not claim or claim.is_deleted:
        raise HTTPException(status_code=404, detail="Claim not found")
    if claim.is_closed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Claim is permanently closed and cannot accept new attachments.",
        )
    if current_user.role != UserRole.ADMIN and claim.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the claim owner or an admin can attach files.",
        )

    file_bytes = await read_and_validate_upload(file)
    clean_label = (label or "supporting").strip()[:100] or "supporting"
    if claim.requested_items:
        target_lbl = clean_label.strip().lower()
        uploaded_short = MIME_TO_SHORT.get(file.content_type)
        for req in claim.requested_items:
            if (
                not req.get("fulfilled")
                and req.get("kind") == "file"
                and req.get("label", "").strip().lower() == target_lbl
                and req.get("accepted_types")
                and uploaded_short not in req["accepted_types"]
            ):
                allowed_str = ", ".join(t.upper() for t in req["accepted_types"])
                raise HTTPException(
                    status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                    detail=f"'{req['label']}' only accepts: {allowed_str}.",
                )

    file_hash = hashlib.sha256(file_bytes).hexdigest()
    file_key = await run_in_threadpool(save_upload, file_bytes, file.content_type, UPLOAD_DIR)
    safe_name = Path(file.filename or f"attachment{EXT_BY_TYPE[file.content_type]}").name
    attachment = ClaimAttachment(
        claim_id=claim.id,
        file_key=file_key,
        filename=safe_name,
        label=clean_label,
        content_type=file.content_type,
        file_hash=file_hash,
        uploaded_by=current_user.id,
    )
    if not claim.file_key:
        claim.file_key = file_key
    if claim.requested_items:
        target = clean_label.strip().lower()
        updated_reqs = []
        for req in claim.requested_items:
            if (
                not req.get("fulfilled")
                and req.get("kind") == "file"
                and req.get("label", "").strip().lower() == target
            ):
                req = {**req, "fulfilled": True, "value": safe_name}
            updated_reqs.append(req)
        claim.requested_items = updated_reqs
    if claim.last_verified_status is not None:
        claim.last_verified_status = "stale"
    claim.version = (claim.version or 1) + 1
    claim.review_warnings = _merge_warnings(claim.review_warnings, _find_duplicate_warnings(db, claim))
    db.add(attachment)
    db.add(
        AuditLog(
            claim_id=claim.id,
            actor_id=current_user.id,
            action="attachment_added",
            old_status=claim.status.value,
            new_status=claim.status.value,
            note=f"Attached {safe_name} ({clean_label})",
        )
    )
    db.commit()
    db.refresh(attachment)
    return attachment


@router.get("/{claim_id}/attachments/{attachment_id}/file")
def get_claim_attachment_file(
    claim_id: int,
    attachment_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    claim = db.get(Claim, claim_id)
    if not claim or claim.is_deleted:
        raise HTTPException(status_code=404, detail="File not found")
    if current_user.role == UserRole.EMPLOYEE and claim.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to view this file.",
        )
    attachment = db.get(ClaimAttachment, attachment_id)
    if not attachment or attachment.claim_id != claim_id:
        raise HTTPException(status_code=404, detail="File not found")
    return serve_stored_file(attachment.file_key, UPLOAD_DIR)


@router.get("/{claim_id}/file")
def get_claim_file(
    claim_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    claim = db.get(Claim, claim_id)
    if not claim or claim.is_deleted or not claim.file_key:
        raise HTTPException(status_code=404, detail="File not found")
    if current_user.role == UserRole.EMPLOYEE and claim.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to view this file.",
        )
    return serve_stored_file(claim.file_key, UPLOAD_DIR)


@router.get("/{claim_id}/audit", response_model=list[AuditLogResponse])
def get_claim_audit(
    claim_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    claim = db.get(Claim, claim_id)
    if not claim:
        raise HTTPException(status_code=404, detail="Claim not found")
    if current_user.role == UserRole.EMPLOYEE and claim.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to view this audit trail.",
        )
    return db.scalars(
        select(AuditLog)
        .where(AuditLog.claim_id == claim_id)
        .order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
    ).all()


@router.delete("/{claim_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_claim(
    claim_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    claim = db.get(Claim, claim_id)
    if not claim or claim.is_deleted:
        raise HTTPException(status_code=404, detail="Claim not found")
    if claim.is_closed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Claim is permanently closed and cannot be deleted.",
        )
    if current_user.role != UserRole.ADMIN and claim.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Claim not found")
    old_status = claim.status.value
    claim.is_deleted = True
    db.add(
        AuditLog(
            claim_id=claim.id,
            actor_id=current_user.id,
            action="deleted",
            old_status=old_status,
            new_status=old_status,
            note="Soft-deleted by user",
        )
    )
    db.commit()
