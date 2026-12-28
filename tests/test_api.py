from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
import os
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from database import Base, get_db
from main import app

# Use TEST_DATABASE_URL (PostgreSQL) when provided; otherwise isolated in-memory SQLite.
SQLALCHEMY_TEST_URL = os.getenv("TEST_DATABASE_URL", "sqlite://")
if SQLALCHEMY_TEST_URL.startswith("sqlite"):
    engine = create_engine(
        SQLALCHEMY_TEST_URL,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
else:
    engine = create_engine(SQLALCHEMY_TEST_URL)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
if not SQLALCHEMY_TEST_URL.startswith("sqlite"):
    with engine.begin() as conn:
        conn.execute(text("DROP TRIGGER IF EXISTS trg_audit_logs_immutable ON audit_logs"))
        conn.execute(text("DROP FUNCTION IF EXISTS prevent_audit_log_mutation()"))
    Base.metadata.drop_all(bind=engine)
Base.metadata.create_all(bind=engine)


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


app.dependency_overrides[get_db] = override_get_db
client = TestClient(app)


@pytest.fixture(autouse=True)
def _isolate_upload_dir(tmp_path, monkeypatch):
    from routers import auth as auth_router
    from routers import claims as claims_router

    auth_router.reset_login_rate_limiter()
    monkeypatch.setattr(claims_router, "UPLOAD_DIR", tmp_path)


def _make_fake_llm(text: str | None):
    class _Models:
        async def generate_content(self, **kwargs):
            return SimpleNamespace(text=text)

    return SimpleNamespace(aio=SimpleNamespace(models=_Models()))


def _packet(claims: list[dict], document_type: str = "claim") -> str:
    return json.dumps({"document_type": document_type, "claims": claims})


def _get_auth_headers():
    res = client.post(
        "/login",
        data={"username": "pytest@example.com", "password": "password123"},
    )
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def test_health():
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok", "database": "connected"}


def test_register_login_and_claims():
    res = client.post(
        "/register",
        json={"email": "pytest@example.com", "password": "password123"},
    )
    assert res.status_code == 201
    assert res.json()["email"] == "pytest@example.com"

    headers = _get_auth_headers()
    res = client.post(
        "/claims",
        json={
            "title": "Client Dinner",
            "amount": 1200.0,
            "category": "Food",
            "expense_date": "2026-12-24",
        },
        headers=headers,
    )
    assert res.status_code == 201
    claim_id = res.json()["id"]

    res = client.get("/claims", headers=headers)
    assert res.status_code == 200
    assert len(res.json()) == 1
    assert res.json()[0]["id"] == claim_id


def test_upload_claim_receipt():
    from routers.claims import get_genai_client

    payload = _packet(
        [{"title": "Flight Ticket", "amount": 4500.0, "category": "Travel", "expense_date": "2026-12-25"}],
        document_type="receipt",
    )
    app.dependency_overrides[get_genai_client] = lambda: _make_fake_llm(payload)
    try:
        res = client.post(
            "/claims/upload",
            files={"file": ("receipt.png", b"\x89PNG\r\n\x1a\nfake-png-bytes", "image/png")},
            headers=_get_auth_headers(),
        )
        assert res.status_code == 201
        data = res.json()
        assert len(data) == 1
        assert data[0]["title"] == "Flight Ticket"
        assert Decimal(str(data[0]["amount"])) == Decimal("4500.00")
    finally:
        app.dependency_overrides.pop(get_genai_client, None)


def test_duplicate_upload_returns_409():
    from routers.claims import get_genai_client

    payload = _packet(
        [{"title": "Flight Ticket", "amount": 4500.0, "category": "Travel", "expense_date": "2026-12-25"}],
        document_type="receipt",
    )
    app.dependency_overrides[get_genai_client] = lambda: _make_fake_llm(payload)
    try:
        res = client.post(
            "/claims/upload",
            files={"file": ("receipt.png", b"\x89PNG\r\n\x1a\nfake-png-bytes", "image/png")},
            headers=_get_auth_headers(),
        )
        assert res.status_code == 409
        assert "Duplicate document" in res.json()["detail"]
    finally:
        app.dependency_overrides.pop(get_genai_client, None)


def test_missing_amount_returns_422():
    from routers.claims import get_genai_client

    payload = _packet(
        [{"title": "Broken Lamp", "currency": "INR", "category": "Repair", "expense_date": "2026-12-12"}]
    )
    app.dependency_overrides[get_genai_client] = lambda: _make_fake_llm(payload)
    try:
        res = client.post(
            "/claims/upload",
            files={"file": ("missing-amt.png", b"\x89PNG\r\n\x1a\nmissing-amount", "image/png")},
            headers=_get_auth_headers(),
        )
        assert res.status_code == 422
        assert res.json()["detail"]["message"] == "Claim amount missing. Please provide the amount manually."
    finally:
        app.dependency_overrides.pop(get_genai_client, None)


def test_empty_llm_response_returns_502():
    from routers.claims import get_genai_client

    app.dependency_overrides[get_genai_client] = lambda: _make_fake_llm("")
    try:
        res = client.post(
            "/claims/upload",
            files={"file": ("empty.png", b"\x89PNG\r\n\x1a\nempty-response", "image/png")},
            headers=_get_auth_headers(),
        )
        assert res.status_code == 502
    finally:
        app.dependency_overrides.pop(get_genai_client, None)


def test_multi_amount_and_dates_extraction():
    from routers.claims import get_genai_client

    payload = _packet(
        [{
            "title": "Vehicle Repair",
            "amount": 40000.0,
            "estimated_repair_cost": 38500.0,
            "indicative_net_amount": 38000.0,
            "currency": "INR",
            "category": "Repair",
            "expense_date": "2026-12-12",
            "incident_date": "2026-12-12",
            "submission_date": "2026-12-18",
        }]
    )
    app.dependency_overrides[get_genai_client] = lambda: _make_fake_llm(payload)
    try:
        res = client.post(
            "/claims/upload",
            files={"file": ("repair.png", b"\x89PNG\r\n\x1a\nrepair-claim-bytes", "image/png")},
            headers=_get_auth_headers(),
        )
        assert res.status_code == 201
        data = res.json()[0]
        assert Decimal(str(data["amount"])) == Decimal("40000.00")
        assert Decimal(str(data["estimated_repair_cost"])) == Decimal("38500.00")
        assert Decimal(str(data["indicative_net_amount"])) == Decimal("38000.00")
        assert data["incident_date"] == "2026-12-12"
        assert data["submission_date"] == "2026-12-18"
    finally:
        app.dependency_overrides.pop(get_genai_client, None)


def test_placeholder_fields_normalize_to_null_and_flag_missing():
    from routers.claims import get_genai_client

    payload = _packet(
        [{
            "title": "Auto Repair Claim",
            "claim_number": "MTR/26/0917/00482",
            "amount": 49090.0,
            "estimated_repair_cost": 44840.0,
            "indicative_net_amount": 34400.0,
            "currency": "INR",
            "category": "Auto Insurance Claim",
            "expense_date": "2026-11-07",
            "incident_date": "2026-11-07",
            "submission_date": "2026-11-19",
            "declaration_date": "2026-11-20",
            "driving_licence_number": "NOT PROVIDED",
            "police_report_reference": "Not provided; claimant states no police report was made.",
            "signature_present": False,
        }]
    )
    app.dependency_overrides[get_genai_client] = lambda: _make_fake_llm(payload)
    try:
        res = client.post(
            "/claims/upload",
            files={"file": ("placeholders.png", b"\x89PNG\r\n\x1a\nplaceholder-test", "image/png")},
            headers=_get_auth_headers(),
        )
        assert res.status_code == 201
        data = res.json()[0]
        assert data["claim_number"] == "MTR/26/0917/00482"
        assert data["driving_licence_number"] is None
        assert data["police_report_reference"] is None
        assert data["signature_present"] is False
        assert data["missing_fields"] == [
            "driving_licence_number",
            "police_report_reference",
            "signature",
        ]
    finally:
        app.dependency_overrides.pop(get_genai_client, None)


def test_math_mismatch_flags_review_warning():
    from routers.claims import get_genai_client

    payload = _packet(
        [{
            "title": "Workshop Invoice",
            "claim_number": "MTR/26/1225/00894",
            "amount": 51330.0,
            "subtotal": 43500.0,
            "tax_amount": 7830.0,
            "currency": "INR",
            "category": "Auto Insurance Claim",
            "expense_date": "2026-12-12",
            "line_items": [
                {"description": "Bumper Replacement", "amount": 25000.0, "source": "invoice"},
                {"description": "Painting", "amount": 17000.0, "source": "invoice"},
                {"description": "Towing", "amount": 2650.0, "source": "ancillary"},
            ],
        }]
    )
    app.dependency_overrides[get_genai_client] = lambda: _make_fake_llm(payload)
    try:
        res = client.post(
            "/claims/upload",
            files={"file": ("mismatch.png", b"\x89PNG\r\n\x1a\nmath-mismatch", "image/png")},
            headers=_get_auth_headers(),
        )
        assert res.status_code == 201
        data = res.json()[0]
        assert len(data["review_warnings"]) == 2
        assert "42000.0" in data["review_warnings"][0]
        assert "43500.0" in data["review_warnings"][0]
        assert "2650.0" in data["review_warnings"][1]
    finally:
        app.dependency_overrides.pop(get_genai_client, None)


def test_timeline_and_chronology_warning():
    from routers.claims import get_genai_client

    payload = _packet(
        [{
            "title": "Timeline Claim",
            "claim_number": "MTR/26/1107/00001",
            "amount": 49090.0,
            "estimated_repair_cost": 44840.0,
            "currency": "INR",
            "category": "Auto Insurance Claim",
            "expense_date": "2026-11-07",
            "incident_date": "2026-11-07",
            "submission_date": "2026-11-19",
            "declaration_date": "2026-11-20",
            "timeline": [
                {"event": "towing_receipt", "event_date": "2026-11-05"},
                {"event": "final_invoice", "event_date": "2026-11-14"},
            ],
        }]
    )
    app.dependency_overrides[get_genai_client] = lambda: _make_fake_llm(payload)
    try:
        res = client.post(
            "/claims/upload",
            files={"file": ("timeline.png", b"\x89PNG\r\n\x1a\ntimeline-test", "image/png")},
            headers=_get_auth_headers(),
        )
        assert res.status_code == 201
        data = res.json()[0]
        assert len(data["timeline"]) == 2
        assert any("towing_receipt" in w for w in data["review_warnings"])
    finally:
        app.dependency_overrides.pop(get_genai_client, None)


def test_non_claim_document_returns_422():
    from routers.claims import get_genai_client

    payload = _packet([], document_type="other")
    app.dependency_overrides[get_genai_client] = lambda: _make_fake_llm(payload)
    try:
        res = client.post(
            "/claims/upload",
            files={"file": ("offer.png", b"\x89PNG\r\n\x1a\noffer-letter", "image/png")},
            headers=_get_auth_headers(),
        )
        assert res.status_code == 422
        assert "out of scope" in res.json()["detail"]["message"]
    finally:
        app.dependency_overrides.pop(get_genai_client, None)


def test_travel_ticket_uses_travel_rules():
    from routers.claims import get_genai_client

    payload = _packet(
        [{
            "title": "Goibibo Flight Ticket Chennai to Surat",
            "claim_number": "GOFLDNTAOI959408837",
            "amount": 7318.0,
            "currency": "INR",
            "category": "Travel",
            "expense_date": "2026-11-08",
            "incident_date": "2026-11-08",
            "submission_date": "2026-11-06",
            "timeline": [
                {"event": "booking_date", "event_date": "2026-11-06"},
                {"event": "flight_date", "event_date": "2026-11-08"},
            ],
            "details": [
                {"key": "passenger_name", "value": "Jane Doe"},
                {"key": "pnr", "value": "UE747D"},
                {"key": "airline", "value": "IndiGo"},
            ],
        }],
        document_type="receipt",
    )
    app.dependency_overrides[get_genai_client] = lambda: _make_fake_llm(payload)
    try:
        res = client.post(
            "/claims/upload",
            files={"file": ("flight.png", b"\x89PNG\r\n\x1a\nflight-ticket", "image/png")},
            headers=_get_auth_headers(),
        )
        assert res.status_code == 201
        data = res.json()[0]
        assert data["missing_fields"] == []
        assert data["review_warnings"] == []
        assert data["details"]["pnr"] == "UE747D"
        assert data["details"]["airline"] == "IndiGo"
    finally:
        app.dependency_overrides.pop(get_genai_client, None)


def test_multi_claim_pdf_returns_list():
    from routers.claims import get_genai_client

    payload = _packet(
        [
            {
                "title": "Flight Chennai to Surat",
                "claim_number": "MULTI-FLT-001",
                "amount": 7318.0,
                "currency": "INR",
                "category": "Travel",
                "expense_date": "2026-11-08",
            },
            {
                "title": "Hotel Stay Surat",
                "claim_number": "MULTI-HTL-002",
                "amount": 4500.0,
                "currency": "INR",
                "category": "Travel",
                "expense_date": "2026-11-09",
            },
        ],
        document_type="claim",
    )
    app.dependency_overrides[get_genai_client] = lambda: _make_fake_llm(payload)
    try:
        res = client.post(
            "/claims/upload",
            files={"file": ("multi.png", b"\x89PNG\r\n\x1a\nmulti-claim-bytes", "image/png")},
            headers=_get_auth_headers(),
        )
        assert res.status_code == 201
        data = res.json()
        assert len(data) == 2
        assert {c["claim_number"] for c in data} == {"MULTI-FLT-001", "MULTI-HTL-002"}
        assert all(c["missing_fields"] == [] for c in data)
    finally:
        app.dependency_overrides.pop(get_genai_client, None)


def test_rbac_review_audit_and_soft_delete():
    from models import User
    from schemas import UserRole

    # Create a second employee and promote one to reviewer directly in test DB
    client.post("/register", json={"email": "emp2@example.com", "password": "password123"})
    client.post("/register", json={"email": "reviewer@example.com", "password": "password123"})

    db = TestingSessionLocal()
    try:
        reviewer_user = db.query(User).filter(User.email == "reviewer@example.com").first()
        reviewer_user.role = UserRole.REVIEWER
        db.commit()
    finally:
        db.close()

    emp1_headers = _get_auth_headers()
    emp2_headers = {
        "Authorization": f"Bearer {client.post('/login', data={'username': 'emp2@example.com', 'password': 'password123'}).json()['access_token']}"
    }
    rev_headers = {
        "Authorization": f"Bearer {client.post('/login', data={'username': 'reviewer@example.com', 'password': 'password123'}).json()['access_token']}"
    }

    # Check /me exposes role
    assert client.get("/me", headers=rev_headers).json()["role"] == "reviewer"

    # Emp1 creates a claim
    res = client.post(
        "/claims",
        json={
            "title": "Cab Reimbursement",
            "claim_number": "CAB-RBAC-001",
            "amount": 850.0,
            "category": "Travel",
            "expense_date": "2026-12-20",
        },
        headers=emp1_headers,
    )
    assert res.status_code == 201
    claim_id = res.json()["id"]

    # Employee cannot approve/reject
    res = client.patch(
        f"/claims/{claim_id}/review",
        json={"status": "approved"},
        headers=emp1_headers,
    )
    assert res.status_code == 403

    # Reviewer cannot reject without a non-empty review_note
    res = client.patch(
        f"/claims/{claim_id}/review",
        json={"status": "rejected", "review_note": "   "},
        headers=rev_headers,
    )
    assert res.status_code == 422

    # Reviewer creates their own claim and cannot self-approve it
    own_res = client.post(
        "/claims",
        json={
            "title": "Reviewer Lunch",
            "amount": 400.0,
            "category": "Food",
            "expense_date": "2026-12-21",
        },
        headers=rev_headers,
    )
    own_id = own_res.json()["id"]
    res = client.patch(
        f"/claims/{own_id}/review",
        json={"status": "approved"},
        headers=rev_headers,
    )
    assert res.status_code == 403

    # Reviewer approves emp1's claim
    res = client.patch(
        f"/claims/{claim_id}/review",
        json={"status": "approved", "review_note": "Valid receipt"},
        headers=rev_headers,
    )
    assert res.status_code == 200
    assert res.json()["status"] == "approved"
    assert res.json()["review_note"] == "Valid receipt"

    # Emp2 cannot read emp1's audit trail
    assert client.get(f"/claims/{claim_id}/audit", headers=emp2_headers).status_code == 403

    # Owner and reviewer can read audit trail
    audit = client.get(f"/claims/{claim_id}/audit", headers=emp1_headers).json()
    assert [entry["action"] for entry in audit] == ["created", "approved"]

    # Soft-delete hides claim, blocks review (404), preserves audit trail
    assert client.delete(f"/claims/{claim_id}", headers=emp1_headers).status_code == 204
    assert client.get(f"/claims/{claim_id}", headers=emp1_headers).status_code == 404
    assert (
        client.patch(
            f"/claims/{claim_id}/review",
            json={"status": "rejected", "review_note": "Too late"},
            headers=rev_headers,
        ).status_code
        == 404
    )
    audit_after = client.get(f"/claims/{claim_id}/audit", headers=rev_headers).json()
    assert [entry["action"] for entry in audit_after] == ["created", "approved", "deleted"]


def test_soft_deleted_file_hash_can_be_reuploaded():
    from routers.claims import get_genai_client

    payload = _packet(
        [{"title": "Reupload Test", "amount": 900.0, "category": "Food", "expense_date": "2026-12-22"}],
        document_type="receipt",
    )
    file_bytes = b"\x89PNG\r\n\x1a\nreupload-after-soft-delete"
    app.dependency_overrides[get_genai_client] = lambda: _make_fake_llm(payload)
    try:
        headers = _get_auth_headers()
        res1 = client.post(
            "/claims/upload",
            files={"file": ("reup.png", file_bytes, "image/png")},
            headers=headers,
        )
        assert res1.status_code == 201
        cid = res1.json()[0]["id"]

        # Soft-delete it
        assert client.delete(f"/claims/{cid}", headers=headers).status_code == 204

        # Re-uploading the exact same PDF now succeeds
        res2 = client.post(
            "/claims/upload",
            files={"file": ("reup.png", file_bytes, "image/png")},
            headers=headers,
        )
        assert res2.status_code == 201
        assert res2.json()[0]["id"] != cid
    finally:
        app.dependency_overrides.pop(get_genai_client, None)


def test_file_storage_and_access_control(tmp_path, monkeypatch):
    from routers import claims as claims_router

    monkeypatch.setattr(claims_router, "UPLOAD_DIR", tmp_path)
    payload = _packet(
        [{"title": "Stored Receipt", "amount": 600.0, "category": "Food", "expense_date": "2026-12-23"}],
        document_type="receipt",
    )
    raw_bytes = b"\x89PNG\r\n\x1a\nstored-file-test"
    app.dependency_overrides[claims_router.get_genai_client] = lambda: _make_fake_llm(payload)
    try:
        emp1_headers = _get_auth_headers()
        emp2_headers = {
            "Authorization": f"Bearer {client.post('/login', data={'username': 'emp2@example.com', 'password': 'password123'}).json()['access_token']}"
        }
        rev_headers = {
            "Authorization": f"Bearer {client.post('/login', data={'username': 'reviewer@example.com', 'password': 'password123'}).json()['access_token']}"
        }

        res = client.post(
            "/claims/upload",
            files={"file": ("stored.png", raw_bytes, "image/png")},
            headers=emp1_headers,
        )
        assert res.status_code == 201
        claim = res.json()[0]
        assert claim["file_key"] is not None
        assert (tmp_path / claim["file_key"]).exists()

        # Owner and reviewer can download
        assert client.get(f"/claims/{claim['id']}/file", headers=emp1_headers).content == raw_bytes
        assert client.get(f"/claims/{claim['id']}/file", headers=rev_headers).content == raw_bytes

        # Another employee cannot
        assert client.get(f"/claims/{claim['id']}/file", headers=emp2_headers).status_code == 403
    finally:
        app.dependency_overrides.pop(claims_router.get_genai_client, None)


def test_reviewer_lock_admin_override_and_followup():
    from models import User
    from schemas import UserRole

    client.post("/register", json={"email": "admin@example.com", "password": "password123"})
    db = TestingSessionLocal()
    try:
        admin_user = db.query(User).filter(User.email == "admin@example.com").first()
        admin_user.role = UserRole.ADMIN
        db.commit()
    finally:
        db.close()

    emp_headers = _get_auth_headers()
    rev_headers = {
        "Authorization": f"Bearer {client.post('/login', data={'username': 'reviewer@example.com', 'password': 'password123'}).json()['access_token']}"
    }
    admin_headers = {
        "Authorization": f"Bearer {client.post('/login', data={'username': 'admin@example.com', 'password': 'password123'}).json()['access_token']}"
    }

    res = client.post(
        "/claims",
        json={
            "title": "Followup Expense",
            "amount": 1500.0,
            "category": "Food",
            "expense_date": "2026-12-24",
        },
        headers=emp_headers,
    )
    assert res.status_code == 201
    cid = res.json()["id"]

    # Reviewer rejects with note
    res = client.patch(
        f"/claims/{cid}/review",
        json={"status": "rejected", "review_note": "Blurry receipt"},
        headers=rev_headers,
    )
    assert res.status_code == 200
    assert res.json()["reviewed_by_email"] == "reviewer@example.com"

    # Reviewer cannot modify already-reviewed claim
    res = client.patch(
        f"/claims/{cid}/review",
        json={"status": "approved"},
        headers=rev_headers,
    )
    assert res.status_code == 409

    # Owner submits follow-up -> back to pending
    res = client.post(
        f"/claims/{cid}/followup",
        json={"note": "Attaching clear GST invoice details"},
        headers=emp_headers,
    )
    assert res.status_code == 200
    assert res.json()["status"] == "pending"

    # Admin can approve (and even override after)
    res = client.patch(
        f"/claims/{cid}/review",
        json={"status": "approved", "review_note": "Verified by admin"},
        headers=admin_headers,
    )
    assert res.status_code == 200
    assert res.json()["status"] == "approved"

    audit = client.get(f"/claims/{cid}/audit", headers=admin_headers).json()
    assert [e["action"] for e in audit] == ["created", "rejected", "followup", "approved"]
    assert audit[-1]["actor_email"] == "admin@example.com"


def test_admin_permanent_close_locks_claim():
    emp_headers = _get_auth_headers()
    rev_headers = {
        "Authorization": f"Bearer {client.post('/login', data={'username': 'reviewer@example.com', 'password': 'password123'}).json()['access_token']}"
    }
    admin_headers = {
        "Authorization": f"Bearer {client.post('/login', data={'username': 'admin@example.com', 'password': 'password123'}).json()['access_token']}"
    }

    res = client.post(
        "/claims",
        json={
            "title": "Final Claim",
            "amount": 1000.0,
            "category": "Food",
            "expense_date": "2026-12-25",
        },
        headers=emp_headers,
    )
    cid = res.json()["id"]

    # Admin cannot close a pending claim
    assert client.post(f"/claims/{cid}/close", headers=admin_headers).status_code == 409

    # Reviewer rejects it
    assert (
        client.patch(
            f"/claims/{cid}/review",
            json={"status": "rejected", "review_note": "Policy limit exceeded"},
            headers=rev_headers,
        ).status_code
        == 200
    )

    # Reviewer cannot permanently close
    assert client.post(f"/claims/{cid}/close", headers=rev_headers).status_code == 403

    # Admin permanently closes it
    res = client.post(f"/claims/{cid}/close", headers=admin_headers)
    assert res.status_code == 200
    assert res.json()["is_closed"] is True

    # Closed claim cannot be reviewed, appealed, or deleted (even by admin)
    assert (
        client.patch(
            f"/claims/{cid}/review",
            json={"status": "approved"},
            headers=admin_headers,
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/claims/{cid}/followup",
            json={"note": "Please reconsider"},
            headers=emp_headers,
        ).status_code
        == 409
    )
    assert client.delete(f"/claims/{cid}", headers=admin_headers).status_code == 409

    audit = client.get(f"/claims/{cid}/audit", headers=admin_headers).json()
    assert [e["action"] for e in audit] == ["created", "rejected", "closed"]


def test_multiple_attachments_and_closed_block(tmp_path, monkeypatch):
    from routers import claims as claims_router

    monkeypatch.setattr(claims_router, "UPLOAD_DIR", tmp_path)
    emp1_headers = _get_auth_headers()
    emp2_headers = {
        "Authorization": f"Bearer {client.post('/login', data={'username': 'emp2@example.com', 'password': 'password123'}).json()['access_token']}"
    }
    rev_headers = {
        "Authorization": f"Bearer {client.post('/login', data={'username': 'reviewer@example.com', 'password': 'password123'}).json()['access_token']}"
    }
    admin_headers = {
        "Authorization": f"Bearer {client.post('/login', data={'username': 'admin@example.com', 'password': 'password123'}).json()['access_token']}"
    }

    res = client.post(
        "/claims",
        json={
            "title": "Attach Test",
            "amount": 1200.0,
            "category": "Travel",
            "expense_date": "2026-12-25",
        },
        headers=emp1_headers,
    )
    cid = res.json()["id"]

    # Emp2 cannot attach to emp1's claim
    assert (
        client.post(
            f"/claims/{cid}/attachments",
            files={"file": ("extra.png", b"\x89PNG\r\n\x1a\nextra", "image/png")},
            headers=emp2_headers,
        ).status_code
        == 403
    )

    # Owner attaches a PDF/PNG
    res = client.post(
        f"/claims/{cid}/attachments",
        files={"file": ("invoice.png", b"\x89PNG\r\n\x1a\ninvoice-1", "image/png")},
        headers=emp1_headers,
    )
    assert res.status_code == 201
    att_id = res.json()["id"]

    # Owner attaches a second file
    res2 = client.post(
        f"/claims/{cid}/attachments",
        files={"file": ("receipt2.png", b"\x89PNG\r\n\x1a\nreceipt-2", "image/png")},
        headers=emp1_headers,
    )
    assert res2.status_code == 201
    assert len(client.get(f"/claims/{cid}", headers=emp1_headers).json()["attachments"]) == 2

    # Reviewer can view attachment; emp2 cannot
    assert (
        client.get(f"/claims/{cid}/attachments/{att_id}/file", headers=rev_headers).content
        == b"\x89PNG\r\n\x1a\ninvoice-1"
    )
    assert (
        client.get(f"/claims/{cid}/attachments/{att_id}/file", headers=emp2_headers).status_code
        == 403
    )

    # Close claim -> attaching another file is blocked (409)
    client.patch(
        f"/claims/{cid}/review",
        json={"status": "approved"},
        headers=rev_headers,
    )
    client.post(f"/claims/{cid}/close", headers=admin_headers)
    assert (
        client.post(
            f"/claims/{cid}/attachments",
            files={"file": ("late.png", b"\x89PNG\r\n\x1a\nlate-file", "image/png")},
            headers=emp1_headers,
        ).status_code
        == 409
    )


def test_verify_claim_detects_mismatches(tmp_path, monkeypatch):
    from routers import claims as claims_router

    monkeypatch.setattr(claims_router, "UPLOAD_DIR", tmp_path)
    emp_headers = _get_auth_headers()

    # User submits INR 10,000 claim on 2026-11-10
    res = client.post(
        "/claims",
        json={
            "title": "Flight Claim",
            "claim_number": "WRONG-REF-99",
            "amount": 10000.0,
            "currency": "INR",
            "category": "Travel",
            "expense_date": "2026-11-10",
        },
        headers=emp_headers,
    )
    cid = res.json()["id"]

    # Attach proof
    client.post(
        f"/claims/{cid}/attachments",
        files={"file": ("proof.png", b"\x89PNG\r\n\x1a\nverify-proof", "image/png")},
        headers=emp_headers,
    )

    # AI extracts INR 7,318 on 2026-11-08 with GOFLDNTAOI959408837
    proof_json = json.dumps({
        "title": "IndiGo Flight",
        "claim_number": "GOFLDNTAOI959408837",
        "amount": 7318.0,
        "currency": "INR",
        "category": "Travel",
        "expense_date": "2026-11-08",
    })
    app.dependency_overrides[claims_router.get_genai_client] = lambda: _make_fake_llm(proof_json)
    try:
        res = client.post(f"/claims/{cid}/verify", headers=emp_headers)
        assert res.status_code == 200
        warnings = res.json()["review_warnings"]
        assert any("Amount mismatch" in w for w in warnings)
        assert any("Date mismatch" in w for w in warnings)
        assert any("Reference mismatch" in w for w in warnings)

        audit = client.get(f"/claims/{cid}/audit", headers=emp_headers).json()
        assert audit[-1]["action"] == "verified"
    finally:
        app.dependency_overrides.pop(claims_router.get_genai_client, None)


def test_request_info_fulfill_and_ai_verification_status(tmp_path, monkeypatch):
    from routers import claims as claims_router

    monkeypatch.setattr(claims_router, "UPLOAD_DIR", tmp_path)
    emp_headers = _get_auth_headers()
    rev_headers = {
        "Authorization": f"Bearer {client.post('/login', data={'username': 'reviewer@example.com', 'password': 'password123'}).json()['access_token']}"
    }

    res = client.post(
        "/claims",
        json={
            "title": "Business Flight",
            "claim_number": "REQ-INFO-001",
            "amount": 7318.0,
            "currency": "INR",
            "category": "Travel",
            "expense_date": "2026-11-08",
        },
        headers=emp_headers,
    )
    cid = res.json()["id"]
    assert res.json()["last_verified_status"] is None

    # Employee cannot request info
    assert (
        client.post(
            f"/claims/{cid}/request-info",
            json={"label": "Boarding Pass", "kind": "file"},
            headers=emp_headers,
        ).status_code
        == 403
    )

    # Reviewer requests a file proof and a text field
    r1 = client.post(
        f"/claims/{cid}/request-info",
        json={"label": "Boarding Pass", "kind": "file"},
        headers=rev_headers,
    )
    r2 = client.post(
        f"/claims/{cid}/request-info",
        json={"label": "GST Number", "kind": "text"},
        headers=rev_headers,
    )
    assert r1.status_code == 200 and r2.status_code == 200
    assert len(r2.json()["requested_items"]) == 2

    # Claimer uploads initial proof and verifies -> last_verified_status = "verified"
    client.post(
        f"/claims/{cid}/attachments",
        files={"file": ("ticket.png", b"\x89PNG\r\n\x1a\nticket", "image/png")},
        data={"label": "main"},
        headers=emp_headers,
    )
    proof_json = json.dumps({
        "title": "Business Flight",
        "claim_number": "REQ-INFO-001",
        "amount": 7318.0,
        "currency": "INR",
        "category": "Travel",
        "expense_date": "2026-11-08",
    })
    app.dependency_overrides[claims_router.get_genai_client] = lambda: _make_fake_llm(proof_json)
    try:
        v = client.post(f"/claims/{cid}/verify", headers=emp_headers)
        assert v.status_code == 200
        assert v.json()["last_verified_status"] == "verified"
        assert v.json()["last_verified_at"] is not None

        # Claimer fulfills text request -> marks fulfilled & AI status becomes "stale"
        p = client.patch(
            f"/claims/{cid}",
            json={"details": {"GST Number": "24AAAAA0000A1Z5"}},
            headers=emp_headers,
        )
        assert p.status_code == 200
        assert p.json()["last_verified_status"] == "stale"
        gst_req = next(i for i in p.json()["requested_items"] if i["label"] == "GST Number")
        assert gst_req["fulfilled"] is True

        # Claimer fulfills file request -> marks fulfilled
        a = client.post(
            f"/claims/{cid}/attachments",
            files={"file": ("boarding.png", b"\x89PNG\r\n\x1a\nboarding", "image/png")},
            data={"label": "Boarding Pass"},
            headers=emp_headers,
        )
        assert a.status_code == 201
        claim_after = client.get(f"/claims/{cid}", headers=emp_headers).json()
        bp_req = next(i for i in claim_after["requested_items"] if i["label"] == "Boarding Pass")
        assert bp_req["fulfilled"] is True

        # Re-verify -> back to "verified"
        v2 = client.post(f"/claims/{cid}/verify", headers=emp_headers)
        assert v2.json()["last_verified_status"] == "verified"
    finally:
        app.dependency_overrides.pop(claims_router.get_genai_client, None)


def _create_user_and_headers(email: str, role_name: str = "EMPLOYEE") -> tuple[int, dict[str, str]]:
    from models import User
    from schemas import UserRole

    client.post("/register", json={"email": email, "password": "password123"})
    db = TestingSessionLocal()
    try:
        user = db.query(User).filter(User.email == email).one()
        user.role = UserRole[role_name]
        db.commit()
        user_id = user.id
    finally:
        db.close()
    res = client.post("/login", data={"username": email, "password": "password123"})
    assert res.status_code == 200
    return user_id, {"Authorization": f"Bearer {res.json()['access_token']}"}


def test_decimal_money_precision():
    _, headers = _create_user_and_headers("decimal@example.com")
    res = client.post(
        "/claims",
        json={
            "title": "Coffee Receipt",
            "claim_number": "DEC-001",
            "amount": "1234.56",
            "currency": "INR",
            "category": "Meal",
            "expense_date": "2026-12-20",
        },
        headers=headers,
    )
    assert res.status_code == 201
    assert Decimal(str(res.json()["amount"])) == Decimal("1234.56")


def test_admin_cannot_approve_or_override_own_claim():
    _, admin_headers = _create_user_and_headers("selfadmin@example.com", "ADMIN")
    created = client.post(
        "/claims",
        json={
            "title": "Admin Travel",
            "claim_number": "SELF-ADMIN-1",
            "amount": "2500.00",
            "currency": "INR",
            "category": "Travel",
            "expense_date": "2026-12-20",
        },
        headers=admin_headers,
    )
    assert created.status_code == 201
    cid = created.json()["id"]

    res = client.patch(
        f"/claims/{cid}/review",
        json={"status": "approved", "review_note": "Self approve"},
        headers=admin_headers,
    )
    assert res.status_code == 403


def test_optimistic_locking_blocks_stale_reviewer_decision():
    _, emp_headers = _create_user_and_headers("lock_emp@example.com", "EMPLOYEE")
    _, rev1_headers = _create_user_and_headers("lock_rev1@example.com", "REVIEWER")
    _, rev2_headers = _create_user_and_headers("lock_rev2@example.com", "ADMIN")

    created = client.post(
        "/claims",
        json={
            "title": "Team Flight",
            "claim_number": "LOCK-001",
            "amount": "5000.00",
            "currency": "INR",
            "category": "Travel",
            "expense_date": "2026-12-20",
        },
        headers=emp_headers,
    )
    assert created.status_code == 201
    cid = created.json()["id"]
    initial_version = created.json()["version"]
    assert initial_version == 1

    first = client.patch(
        f"/claims/{cid}/review",
        json={"status": "approved", "review_note": "Looks good", "expected_version": initial_version},
        headers=rev1_headers,
    )
    assert first.status_code == 200
    assert first.json()["version"] == 2

    stale = client.patch(
        f"/claims/{cid}/review",
        json={"status": "rejected", "review_note": "Stale attempt", "expected_version": initial_version},
        headers=rev2_headers,
    )
    assert stale.status_code == 409


def test_audit_log_is_immutable_at_db_level():
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError, ProgrammingError

    _, emp_headers = _create_user_and_headers("audit_imm@example.com", "EMPLOYEE")
    created = client.post(
        "/claims",
        json={
            "title": "Immutable Test",
            "claim_number": "AUD-IMM-1",
            "amount": "900.00",
            "currency": "INR",
            "category": "Meal",
            "expense_date": "2026-12-20",
        },
        headers=emp_headers,
    )
    assert created.status_code == 201
    cid = created.json()["id"]

    db = TestingSessionLocal()
    try:
        with pytest.raises((IntegrityError, ProgrammingError)):
            db.execute(
                text("UPDATE audit_logs SET note = 'tampered' WHERE claim_id = :cid"),
                {"cid": cid},
            )
            db.commit()
        db.rollback()

        with pytest.raises((IntegrityError, ProgrammingError)):
            db.execute(
                text("DELETE FROM audit_logs WHERE claim_id = :cid"),
                {"cid": cid},
            )
            db.commit()
        db.rollback()
    finally:
        db.close()


def test_login_rate_limiting():
    _create_user_and_headers("ratelimit@example.com", "EMPLOYEE")
    for _ in range(5):
        bad = client.post(
            "/login",
            data={"username": "ratelimit@example.com", "password": "wrongpassword"},
        )
        assert bad.status_code == 401

    blocked = client.post(
        "/login",
        data={"username": "ratelimit@example.com", "password": "wrongpassword"},
    )
    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers


def test_users_cannot_access_other_users_claims_or_files():
    _, owner_headers = _create_user_and_headers("owner_iso@example.com", "EMPLOYEE")
    _, other_headers = _create_user_and_headers("other_iso@example.com", "EMPLOYEE")

    created = client.post(
        "/claims",
        json={
            "title": "Private Receipt",
            "claim_number": "ISO-001",
            "amount": "1500.00",
            "currency": "INR",
            "category": "Travel",
            "expense_date": "2026-12-20",
        },
        headers=owner_headers,
    )
    assert created.status_code == 201
    cid = created.json()["id"]

    att = client.post(
        f"/claims/{cid}/attachments",
        files={"file": ("secret.png", b"\x89PNG\r\n\x1a\nsecret", "image/png")},
        data={"label": "main"},
        headers=owner_headers,
    )
    assert att.status_code == 201
    att_id = att.json()["id"]

    assert client.get(f"/claims/{cid}", headers=other_headers).status_code == 404
    assert client.patch(f"/claims/{cid}", json={"title": "Hacked"}, headers=other_headers).status_code == 403
    assert client.delete(f"/claims/{cid}", headers=other_headers).status_code == 404
    assert client.get(f"/claims/{cid}/file", headers=other_headers).status_code == 403
    assert client.get(f"/claims/{cid}/attachments/{att_id}/file", headers=other_headers).status_code == 403
    assert client.get(f"/claims/{cid}/audit", headers=other_headers).status_code == 403


def test_policy_checks_limits_and_deadlines():
    _, headers = _create_user_and_headers("policy@example.com", "EMPLOYEE")
    res = client.post(
        "/claims",
        json={
            "title": "Team Lunch Catering",
            "claim_number": "POL-001",
            "amount": "9500.00",
            "currency": "INR",
            "category": "Meal",
            "expense_date": "2026-10-01",
        },
        headers=headers,
    )
    assert res.status_code == 201
    checks = {c["rule"]: c for c in res.json()["policy_checks"]}
    assert checks["category_limit"]["status"] == "failed"
    assert checks["submission_deadline"]["status"] == "failed"


def test_duplicate_flagged_by_vendor_date_and_amount():
    _, headers = _create_user_and_headers("dup_vda@example.com", "EMPLOYEE")
    payload = {
        "title": "Airport Cab",
        "amount": "850.00",
        "currency": "INR",
        "category": "Travel",
        "expense_date": "2026-12-20",
        "details": {"vendor": "Uber India"},
    }
    first = client.post("/claims", json={**payload, "claim_number": "DUP-VDA-1"}, headers=headers)
    second = client.post("/claims", json={**payload, "claim_number": "DUP-VDA-2"}, headers=headers)
    assert first.status_code == 201 and second.status_code == 201
    assert any("Possible duplicate" in w for w in second.json()["review_warnings"])


def test_generalized_invoice_anomaly_warns_instead_of_422():
    from routers.claims import get_genai_client

    payload = _packet(
        [{
            "title": "Monitor Purchase",
            "claim_number": "ANOM-001",
            "amount": 25000.0,
            "estimated_repair_cost": 10000.0,
            "currency": "INR",
            "category": "Office",
            "expense_date": "2026-12-20",
        }],
        document_type="invoice",
    )
    app.dependency_overrides[get_genai_client] = lambda: _make_fake_llm(payload)
    try:
        res = client.post(
            "/claims/upload",
            files={"file": ("anom.png", b"\x89PNG\r\n\x1a\nanomaly-bytes", "image/png")},
            headers=_get_auth_headers(),
        )
        assert res.status_code == 201
        assert any("Amount anomaly" in w for w in res.json()[0]["review_warnings"])
    finally:
        app.dependency_overrides.pop(get_genai_client, None)


def test_verification_report_shows_matched_and_mismatch():
    from routers import claims as claims_router

    _, headers = _create_user_and_headers("vrep@example.com", "EMPLOYEE")
    created = client.post(
        "/claims",
        json={
            "title": "Hotel Stay",
            "claim_number": "VREP-001",
            "amount": "4000.00",
            "currency": "INR",
            "category": "Travel",
            "expense_date": "2026-12-20",
        },
        headers=headers,
    )
    cid = created.json()["id"]
    client.post(
        f"/claims/{cid}/attachments",
        files={"file": ("hotel.png", b"\x89PNG\r\n\x1a\nhotel", "image/png")},
        data={"label": "main"},
        headers=headers,
    )
    proof_json = json.dumps({
        "title": "Hotel Stay",
        "claim_number": "VREP-001",
        "amount": 3500.0,
        "currency": "INR",
        "category": "Travel",
        "expense_date": "2026-12-20",
    })
    app.dependency_overrides[claims_router.get_genai_client] = lambda: _make_fake_llm(proof_json)
    try:
        res = client.post(f"/claims/{cid}/verify", headers=headers)
        assert res.status_code == 200
        report = {r["field"]: r["status"] for r in res.json()["verification_report"]}
        assert report["amount"] == "mismatch"
        assert report["currency"] == "matched"
        assert report["expense_date"] == "matched"
        assert report["claim_number"] == "matched"
    finally:
        app.dependency_overrides.pop(claims_router.get_genai_client, None)


def test_csv_export_scopes_and_neutralizes_formulas():
    _, emp_headers = _create_user_and_headers("csv_emp@example.com", "EMPLOYEE")
    _, rev_headers = _create_user_and_headers("csv_rev@example.com", "REVIEWER")
    created = client.post(
        "/claims",
        json={
            "title": "=SUM(1,2) Lunch",
            "claim_number": "CSV-001",
            "amount": "450.00",
            "currency": "INR",
            "category": "Meal",
            "expense_date": "2026-12-20",
        },
        headers=emp_headers,
    )
    assert created.status_code == 201

    res = client.get("/claims/export", headers=emp_headers)
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/csv")
    assert "'=SUM(1,2) Lunch" in res.text
    assert len(res.text.strip().splitlines()) == 2

    rev_res = client.get("/claims/export?status=pending", headers=rev_headers)
    assert rev_res.status_code == 200
    assert "CSV-001" in rev_res.text


def test_simultaneous_reviews_allow_only_one_winner():
    _, emp_headers = _create_user_and_headers("race_emp@example.com", "EMPLOYEE")
    _, rev1_headers = _create_user_and_headers("race_rev1@example.com", "REVIEWER")
    _, rev2_headers = _create_user_and_headers("race_rev2@example.com", "REVIEWER")

    created = client.post(
        "/claims",
        json={
            "title": "Race Condition Flight",
            "claim_number": "RACE-001",
            "amount": "6000.00",
            "currency": "INR",
            "category": "Travel",
            "expense_date": "2026-12-20",
        },
        headers=emp_headers,
    )
    cid = created.json()["id"]

    def submit_review(headers, status_val, note):
        return client.patch(
            f"/claims/{cid}/review",
            json={"status": status_val, "review_note": note, "expected_version": 1},
            headers=headers,
        ).status_code

    if SQLALCHEMY_TEST_URL.startswith("sqlite"):
        # In-memory SQLite StaticPool shares one connection across threads.
        # Verify atomic optimistic locking sequentially here, and truly concurrently on PostgreSQL.
        codes = sorted([
            submit_review(rev1_headers, "approved", "Approved first"),
            submit_review(rev2_headers, "rejected", "Rejected second"),
        ])
    else:
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(submit_review, rev1_headers, "approved", "Approved first")
            f2 = pool.submit(submit_review, rev2_headers, "rejected", "Rejected first")
            codes = sorted([f1.result(), f2.result()])

    assert codes == [200, 409]


def test_bad_files_rejected():
    from routers.claims import get_genai_client

    _, headers = _create_user_and_headers("badfile@example.com", "EMPLOYEE")
    app.dependency_overrides[get_genai_client] = lambda: _make_fake_llm("{}")
    try:
        wrong_mime = client.post(
            "/claims/upload",
            files={"file": ("script.txt", b"hello", "text/plain")},
            headers=headers,
        )
        assert wrong_mime.status_code == 400

        bad_sig = client.post(
            "/claims/upload",
            files={"file": ("fake.pdf", b"not-a-pdf", "application/pdf")},
            headers=headers,
        )
        assert bad_sig.status_code == 415
    finally:
        app.dependency_overrides.pop(get_genai_client, None)


def test_ai_timeout_returns_504():
    from routers.claims import get_genai_client

    class _SlowModels:
        async def generate_content(self, **kwargs):
            raise TimeoutError("simulated timeout")

    slow_llm = SimpleNamespace(aio=SimpleNamespace(models=_SlowModels()))
    app.dependency_overrides[get_genai_client] = lambda: slow_llm
    try:
        res = client.post(
            "/claims/upload",
            files={"file": ("slow.png", b"\x89PNG\r\n\x1a\nslow-bytes", "image/png")},
            headers=_get_auth_headers(),
        )
        assert res.status_code == 504
    finally:
        app.dependency_overrides.pop(get_genai_client, None)


def test_prefill_returns_extracted_fields_without_saving():
    from routers.claims import get_genai_client

    _, headers = _create_user_and_headers("prefill_emp@example.com", "EMPLOYEE")
    payload = _packet(
        [{
            "title": "Flight Chennai to Surat",
            "claim_number": "PNR-7788",
            "amount": 7318.0,
            "currency": "INR",
            "category": "Travel",
            "expense_date": "2026-11-08",
        }],
        document_type="receipt",
    )
    app.dependency_overrides[get_genai_client] = lambda: _make_fake_llm(payload)
    try:
        res = client.post(
            "/claims/prefill",
            files={"file": ("ticket.png", b"\x89PNG\r\n\x1a\nprefill-bytes", "image/png")},
            headers=headers,
        )
        assert res.status_code == 200
        data = res.json()
        assert data["title"] == "Flight Chennai to Surat"
        assert data["amount"] == "7318.00"
        assert data["claim_number"] == "PNR-7788"
        # Ensure nothing was persisted yet
        assert client.get("/claims", headers=headers).json() == []
    finally:
        app.dependency_overrides.pop(get_genai_client, None)


def test_admin_endpoints_enforce_rbac_and_update_limits_and_roles():
    _, emp_headers = _create_user_and_headers("adm_test_emp@example.com", "EMPLOYEE")
    target_id, _ = _create_user_and_headers("adm_test_target@example.com", "EMPLOYEE")
    admin_id, admin_headers = _create_user_and_headers("adm_test_admin@example.com", "ADMIN")

    # Employee is strictly blocked by backend
    assert client.get("/admin/users", headers=emp_headers).status_code == 403
    assert client.get("/admin/limits", headers=emp_headers).status_code == 403
    assert client.get("/admin/audit", headers=emp_headers).status_code == 403
    assert client.patch(f"/admin/users/{target_id}/role", json={"role": "admin"}, headers=emp_headers).status_code == 403

    # Admin can promote target, cannot demote self
    promoted = client.patch(f"/admin/users/{target_id}/role", json={"role": "reviewer"}, headers=admin_headers)
    assert promoted.status_code == 200
    assert promoted.json()["role"] == "reviewer"

    self_demote = client.patch(f"/admin/users/{admin_id}/role", json={"role": "employee"}, headers=admin_headers)
    assert self_demote.status_code == 400

    # Admin can read and update expense limits (restore original afterwards)
    orig = client.get("/admin/limits", headers=admin_headers).json()
    meal_orig = next(x for x in orig if x["category"] == "meal")
    try:
        upd = client.patch(
            "/admin/limits/meal",
            json={"max_amount_inr": "7500.00", "submission_deadline_days": 21},
            headers=admin_headers,
        )
        assert upd.status_code == 200
        assert upd.json()["max_amount_inr"] == "7500.00"
        assert upd.json()["submission_deadline_days"] == 21
    finally:
        client.patch(
            "/admin/limits/meal",
            json={
                "max_amount_inr": meal_orig["max_amount_inr"],
                "submission_deadline_days": meal_orig["submission_deadline_days"],
            },
            headers=admin_headers,
        )

    assert client.get("/admin/audit", headers=admin_headers).status_code == 200


def test_policy_deadline_uses_incident_and_submission_dates():
    from datetime import date, datetime, timezone
    from rules import evaluate_policy_checks

    # Server created_at (converted to IST) is authoritative submission date.
    # 2026-11-18T20:00:00Z is 2026-11-19 01:30 IST -> 12 days after 2026-11-07.
    checks = evaluate_policy_checks(
        category="Motor",
        title="Motor Insurance Claim",
        amount=Decimal("49090.00"),
        currency="INR",
        expense_date=date(2026, 11, 7),
        submitted_on=datetime(2026, 11, 18, 20, 0, tzinfo=timezone.utc),
        incident_date=date(2026, 11, 7),
        submission_date=date(2026, 11, 19),
    )
    deadline = next(c for c in checks if c["rule"] == "submission_deadline")
    assert deadline["status"] == "passed"
    assert "12 days elapsed" in deadline["detail"]

    # Motor claim missing incident_date must go to manual_review (no fallback to expense_date).
    missing_incident = evaluate_policy_checks(
        category="Motor",
        title="Motor Insurance Claim",
        amount=Decimal("49090.00"),
        currency="INR",
        expense_date=date(2026, 11, 15),
        submitted_on=datetime(2026, 11, 19, 10, 0, tzinfo=timezone.utc),
        incident_date=None,
    )
    assert next(c for c in missing_incident if c["rule"] == "submission_deadline")["status"] == "manual_review"

    # Negative/invalid date order maps to manual_review, never failed.
    invalid_order = evaluate_policy_checks(
        category="Travel",
        title="Flight Ticket",
        amount=Decimal("5000.00"),
        currency="INR",
        expense_date=date(2026, 12, 30),
        submitted_on=datetime(2026, 12, 28, 10, 0, tzinfo=timezone.utc),
    )
    assert next(c for c in invalid_order if c["rule"] == "submission_deadline")["status"] == "manual_review"

    # Late server submission is flagged failed even if form lists an earlier date.
    backdated = evaluate_policy_checks(
        category="Motor",
        title="Motor Insurance Claim",
        amount=Decimal("49090.00"),
        currency="INR",
        expense_date=date(2026, 11, 7),
        submitted_on=datetime(2026, 12, 28, 10, 0, tzinfo=timezone.utc),
        incident_date=date(2026, 11, 7),
        submission_date=date(2026, 11, 19),
    )
    bd_check = next(c for c in backdated if c["rule"] == "submission_deadline")
    assert bd_check["status"] == "failed"
    assert "51 days" in bd_check["detail"]
    assert "2026-11-19" in bd_check["detail"]


def test_prefill_includes_fixed_vendor_and_payment_method():
    from routers.claims import get_genai_client

    _, headers = _create_user_and_headers("vendor_prefill@example.com", "EMPLOYEE")
    payload = _packet(
        [{
            "title": "Stationery Purchase",
            "claim_number": "SSM-TEST-0317",
            "amount": 1679.0,
            "currency": "INR",
            "category": "Office",
            "expense_date": "2026-10-05",
            "vendor": "Sample Stationery Mart",
            "payment_method": "Cash",
        }],
        document_type="receipt",
    )
    app.dependency_overrides[get_genai_client] = lambda: _make_fake_llm(payload)
    try:
        res = client.post(
            "/claims/prefill",
            files={"file": ("stationery.png", b"\x89PNG\r\n\x1a\nstationery", "image/png")},
            headers=headers,
        )
        assert res.status_code == 200
        data = res.json()
        assert data["claim_number"] == "SSM-TEST-0317"
        assert data["vendor"] == "Sample Stationery Mart"
        assert data["payment_method"] == "Cash"
        assert data["details"]["vendor"] == "Sample Stationery Mart"
        assert data["details"]["payment_method"] == "Cash"
    finally:
        app.dependency_overrides.pop(get_genai_client, None)
