from typing import Literal

ClaimKind = Literal["motor", "travel", "medical", "general"]

CATEGORY_RULES: dict[ClaimKind, dict] = {
    "motor": {
        "keywords": ("motor", "auto", "vehicle", "car", "bike", "repair", "accident"),
        "required_fields": ("driving_licence_number", "police_report_reference", "signature"),
        "check_chronology": True,
    },
    "travel": {
        "keywords": ("travel", "flight", "air", "hotel", "train", "bus", "ticket", "cab"),
        "required_fields": ("claim_number",),
        "check_chronology": False,
    },
    "medical": {
        "keywords": ("medical", "hospital", "doctor", "pharmacy", "clinic", "health"),
        "required_fields": ("claim_number",),
        "check_chronology": True,
    },
    "general": {
        "keywords": (),
        "required_fields": (),
        "check_chronology": False,
    },
}


def classify_category(category: str, title: str = "") -> ClaimKind:
    text = f"{category} {title}".lower()
    for kind in ("motor", "travel", "medical"):
        if any(kw in text for kw in CATEGORY_RULES[kind]["keywords"]):
            return kind
    return "general"


def get_rules(category: str, title: str = "") -> dict:
    return CATEGORY_RULES[classify_category(category, title)]
