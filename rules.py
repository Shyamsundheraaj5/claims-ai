from datetime import date
from decimal import Decimal
from typing import Literal

ExpenseCategory = Literal["travel", "meal", "medical", "office", "motor", "general"]

# Policy configuration for employee expense reimbursement.
# Amounts are expressed in INR; non-INR claims are flagged for manual limit review.
CATEGORY_RULES: dict[ExpenseCategory, dict] = {
    "travel": {
        "keywords": ("travel", "flight", "air", "hotel", "train", "bus", "ticket", "cab", "taxi", "uber", "ola", "lodging"),
        "required_fields": ("claim_number",),
        "check_chronology": False,
        "max_amount_inr": Decimal("50000.00"),
        "submission_deadline_days": 30,
    },
    "meal": {
        "keywords": ("meal", "food", "dinner", "lunch", "breakfast", "coffee", "restaurant", "catering"),
        "required_fields": (),
        "check_chronology": False,
        "max_amount_inr": Decimal("5000.00"),
        "submission_deadline_days": 14,
    },
    "medical": {
        "keywords": ("medical", "hospital", "doctor", "pharmacy", "clinic", "health"),
        "required_fields": ("claim_number",),
        "check_chronology": True,
        "max_amount_inr": Decimal("25000.00"),
        "submission_deadline_days": 45,
    },
    "office": {
        "keywords": ("office", "stationery", "equipment", "hardware", "software", "subscription", "keyboard", "mouse", "monitor", "supply"),
        "required_fields": (),
        "check_chronology": False,
        "max_amount_inr": Decimal("15000.00"),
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
    for kind in ("motor", "travel", "meal", "medical", "office"):
        if any(kw in text for kw in CATEGORY_RULES[kind]["keywords"]):
            return kind
    return "general"


def get_rules(category: str, title: str = "") -> dict:
    return CATEGORY_RULES[classify_category(category, title)]


def evaluate_policy_checks(
    *,
    category: str,
    title: str,
    amount: Decimal,
    currency: str,
    expense_date: date,
    submitted_on: date,
) -> list[dict[str, str]]:
    """Evaluate reimbursement policy rules and return structured pass/fail checks."""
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
            "status": "skipped",
            "detail": f"Manual FX check required for {currency} {amount.quantize(Decimal('0.01'))} ({kind} limit is INR {max_amt}).",
        })

    deadline_days: int = rule["submission_deadline_days"]
    days_elapsed = (submitted_on - expense_date).days
    if days_elapsed > deadline_days:
        checks.append({
            "rule": "submission_deadline",
            "status": "failed",
            "detail": f"Late submission: {days_elapsed} days after expense date (max {deadline_days} days for {kind}).",
        })
    else:
        checks.append({
            "rule": "submission_deadline",
            "status": "passed",
            "detail": f"Submitted within {deadline_days}-day {kind} deadline ({max(0, days_elapsed)} days elapsed).",
        })

    return checks
