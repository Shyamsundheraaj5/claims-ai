"""Measure AI proof-mismatch detection accuracy on sample receipt cases.

Usage:
    # Deterministic benchmark using FakeLLM (offline, no API quota):
    .venv/bin/python scripts/benchmark_receipts.py

    # Live Gemini benchmark against PDFs in samples/ (uses API quota):
    .venv/bin/python scripts/benchmark_receipts.py --live
"""

import argparse
import asyncio
from datetime import date
from decimal import Decimal
import json
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from models import Claim
from services.extraction import extract_claim_packet, verify_proofs_with_ai


CASES = [
    {
        "name": "exact_match",
        "claim": dict(title="Flight Ticket", claim_number="TRV-101", amount=Decimal("7318.00"), currency="INR", category="Travel", expense_date=date(2026, 11, 8)),
        "proof_json": {"title": "Flight Ticket", "claim_number": "TRV-101", "amount": 7318.0, "currency": "INR", "category": "Travel", "expense_date": "2026-11-08"},
        "expect_mismatch": False,
    },
    {
        "name": "amount_inflated",
        "claim": dict(title="Team Lunch", claim_number="ML-202", amount=Decimal("4500.00"), currency="INR", category="Meal", expense_date=date(2026, 12, 10)),
        "proof_json": {"title": "Team Lunch", "claim_number": "ML-202", "amount": 3200.0, "currency": "INR", "category": "Meal", "expense_date": "2026-12-10"},
        "expect_mismatch": True,
    },
    {
        "name": "date_mismatch",
        "claim": dict(title="Hotel Stay", claim_number="HTL-303", amount=Decimal("5400.00"), currency="INR", category="Travel", expense_date=date(2026, 12, 12)),
        "proof_json": {"title": "Hotel Stay", "claim_number": "HTL-303", "amount": 5400.0, "currency": "INR", "category": "Travel", "expense_date": "2026-12-14"},
        "expect_mismatch": True,
    },
    {
        "name": "currency_mismatch",
        "claim": dict(title="Cloud Tooling", claim_number="OFF-404", amount=Decimal("100.00"), currency="INR", category="Office", expense_date=date(2026, 12, 1)),
        "proof_json": {"title": "Cloud Tooling", "claim_number": "OFF-404", "amount": 100.0, "currency": "USD", "category": "Office", "expense_date": "2026-12-01"},
        "expect_mismatch": True,
    },
    {
        "name": "reference_mismatch",
        "claim": dict(title="Clinic Bill", claim_number="MED-505", amount=Decimal("2100.00"), currency="INR", category="Medical", expense_date=date(2026, 12, 5)),
        "proof_json": {"title": "Clinic Bill", "claim_number": "MED-999", "amount": 2100.0, "currency": "INR", "category": "Medical", "expense_date": "2026-12-05"},
        "expect_mismatch": True,
    },
    {
        "name": "rounding_tolerance_match",
        "claim": dict(title="Airport Cab", claim_number="CAB-606", amount=Decimal("850.50"), currency="INR", category="Travel", expense_date=date(2026, 12, 15)),
        "proof_json": {"title": "Airport Cab", "claim_number": "CAB-606", "amount": 850.0, "currency": "INR", "category": "Travel", "expense_date": "2026-12-15"},
        "expect_mismatch": False,
    },
]


def _fake_llm(payload: dict):
    class _Models:
        async def generate_content(self, **kwargs):
            return SimpleNamespace(text=json.dumps(payload))

    return SimpleNamespace(aio=SimpleNamespace(models=_Models()))


async def run_deterministic() -> None:
    tp = tn = fp = fn = 0
    print(f"{'Case':<26} {'Expected':<10} {'Detected':<10} {'Result'}")
    print("-" * 62)
    for case in CASES:
        claim = Claim(**case["claim"], user_id=1)
        mismatches, report = await verify_proofs_with_ai(_fake_llm(case["proof_json"]), claim, [])
        detected = bool(mismatches)
        expected = case["expect_mismatch"]
        if expected and detected:
            tp += 1
        elif not expected and not detected:
            tn += 1
        elif not expected and detected:
            fp += 1
        else:
            fn += 1
        print(f"{case['name']:<26} {str(expected):<10} {str(detected):<10} {'PASS' if detected == expected else 'FAIL'}")

    total = len(CASES)
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    print("-" * 62)
    print(f"Total: {total} | Accuracy: {(tp + tn)/total:.0%} | Precision: {precision:.0%} | Recall: {recall:.0%}")


async def run_live_samples() -> None:
    from google import genai
    from config import settings

    client = genai.Client(api_key=settings.GEMINI_API_KEY.get_secret_value())
    pdfs = sorted(Path("samples").glob("*.pdf"))
    if not pdfs:
        print("No sample PDFs found in samples/.")
        return
    for pdf in pdfs:
        packet = await extract_claim_packet(client, pdf.read_bytes(), "application/pdf")
        print(f"\n{pdf.name}: document_type={packet.document_type}, claims={len(packet.claims)}")
        for c in packet.claims:
            print(f"  - {c.title} | {c.currency} {c.amount} | date={c.expense_date} | ref={c.claim_number}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="Run Gemini extraction on PDFs in samples/")
    args = parser.parse_args()
    asyncio.run(run_live_samples() if args.live else run_deterministic())
