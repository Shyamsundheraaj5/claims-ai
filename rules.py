from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
ExpenseCategory = Literal["travel", "accommodation", "meal", "office", "connectivity", "training", "motor", "general"]

# Policy configuration for employee expense reimbursement.
# Amounts are expressed in INR; non-INR claims go to manual_review.
CATEGORY_RULES: dict[ExpenseCategory, dict] = {
    "travel": {
        "keywords": ("travel", "flight", "air", "train", "bus", "ticket", "cab", "taxi", "uber", "ola", "fuel", "mileage", "petrol", "diesel", "parking", "toll"),
        "required_fields": ("claim_number",),
        "check_chronology": False,
        "max_amount_inr": Decimal("50000.00"),
        "submission_deadline_days": 30,
    },
    "accommodation": {
        "keywords": ("accommodation", "hotel", "lodging", "stay", "resort", "airbnb", "hostel"),
        "required_fields": ("claim_number",),
        "check_chronology": False,
        "max_amount_inr": Decimal("30000.00"),
        "submission_deadline_days": 30,
    },
    "meal": {
        "keywords": ("meal", "food", "dinner", "lunch", "breakfast", "coffee", "restaurant", "catering"),
        "required_fields": (),
        "check_chronology": False,
        "max_amount_inr": Decimal("5000.00"),
        "submission_deadline_days": 14,
    },
    "office": {
        "keywords": ("office", "stationery", "equipment", "hardware", "keyboard", "mouse", "monitor", "supply", "supplies"),
        "required_fields": (),
        "check_chronology": False,
        "max_amount_inr": Decimal("15000.00"),
        "submission_deadline_days": 30,
    },
    "connectivity": {
        "keywords": ("internet", "broadband", "wifi", "wi-fi", "phone", "mobile", "telecom", "connectivity", "jio", "airtel"),
        "required_fields": ("claim_number",),
        "check_chronology": False,
        "max_amount_inr": Decimal("3000.00"),
        "submission_deadline_days": 30,
    },
    "training": {
        "keywords": ("training", "certification", "certificate", "course", "udemy", "coursera", "workshop", "conference", "software", "subscription", "saas"),
        "required_fields": ("claim_number",),
        "check_chronology": False,
        "max_amount_inr": Decimal("25000.00"),
        "submission_deadline_days": 30,
    },
    "motor": {
        "keywords": ("motor", "auto", "vehicle", "car", "bike", "repair", "accident"),
        "required_fields": ("driving_licence_number", "police_report_reference", "signature"),
        "check_chronology": True,
        "max_amount_inr": Decimal("50000.00"),
        "submission_deadline_days": 30,
    },
    "general": {
        "keywords": (),
        "required_fields": (),
        "check_chronology": False,
        "max_amount_inr": Decimal("10000.00"),
        "submission_deadline_days": 30,
    },
}


def classify_category(category: str, title: str = "") -> ExpenseCategory:
    text = f"{category} {title}".lower()
    for kind in ("motor", "accommodation", "travel", "meal", "connectivity", "training", "office"):
        if any(kw in text for kw in CATEGORY_RULES[kind]["keywords"]):
            return kind
    return "general"


def get_rules(category: str, title: str = "") -> dict:
    return CATEGORY_RULES[classify_category(category, title)]


def to_ist_date(dt: datetime | date) -> date:
    """Convert a UTC/aware datetime (or naive UTC datetime) to an IST calendar date."""
    if isinstance(dt, datetime):
        aware = dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
        return aware.astimezone(IST).date()
    return dt


def evaluate_policy_checks(
    *,
    category: str,
    title: str,
    amount: Decimal,
    currency: str,
    expense_date: date,
    submitted_on: datetime | date,
    incident_date: date | None = None,
    submission_date: date | None = None,
) -> list[dict[str, str]]:
    """Evaluate reimbursement policy rules and return structured checks.

    - Server `created_at` (converted to IST) is treated as the authoritative submission date.
    - Missing or invalid dates map to `manual_review` (never automatic rejection).
    - Motor claims never fall back from missing `incident_date` to `expense_date`.
    """
    kind = classify_category(category, title)
    rule = CATEGORY_RULES[kind]
    checks: list[dict[str, str]] = []

    max_amt: Decimal = rule["max_amount_inr"]
    if currency.upper() == "INR":
        if amount > max_amt:
            checks.append({
                "rule": "category_limit",
                "status": "failed",
                "detail": f"{kind.title()} limit exceeded: INR {amount.quantize(Decimal('0.01'))} > INR {max_amt}.",
            })
        else:
            checks.append({
                "rule": "category_limit",
                "status": "passed",
                "detail": f"Within {kind} limit (INR {amount.quantize(Decimal('0.01'))} / INR {max_amt}).",
            })
    else:
        checks.append({
            "rule": "category_limit",
            "status": "manual_review",
            "detail": f"Manual FX check required for {currency} {amount.quantize(Decimal('0.01'))} ({kind} limit is INR {max_amt}).",
        })

    deadline_days: int = rule["submission_deadline_days"]
    server_submitted_date = to_ist_date(submitted_on)

    if kind == "motor" and incident_date is None:
        checks.append({
            "rule": "submission_deadline",
            "status": "manual_review",
            "detail": "Missing incident_date for motor claim — send to manual review (do not assume invoice/expense date).",
        })
        return checks

    event_date = incident_date if kind == "motor" else (incident_date or expense_date)
    if event_date is None:
        checks.append({
            "rule": "submission_deadline",
            "status": "manual_review",
            "detail": "Missing event date — send to manual review.",
        })
        return checks

    days_elapsed = (server_submitted_date - event_date).days
    if days_elapsed < 0:
        checks.append({
            "rule": "submission_deadline",
            "status": "manual_review",
            "detail": f"Invalid dates: server submission date ({server_submitted_date} IST) is before {'incident' if incident_date else 'expense'} date ({event_date}).",
        })
    elif days_elapsed > deadline_days:
        doc_note = (
            f" Document lists submission date {submission_date} — verify if received on paper/email."
            if submission_date and submission_date != server_submitted_date
            else ""
        )
        checks.append({
            "rule": "submission_deadline",
            "status": "failed",
            "detail": f"Late submission: {days_elapsed} days after {'incident' if incident_date else 'expense'} date (max {deadline_days} days for {kind}, submitted {server_submitted_date} IST).{doc_note}",
        })
    else:
        checks.append({
            "rule": "submission_deadline",
            "status": "passed",
            "detail": f"Submitted within {deadline_days}-day {kind} deadline ({days_elapsed} days elapsed, IST).",
        })

    return checks
