import json
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from database import Base, get_db
from main import app

# Use an isolated in-memory SQLite database for tests
SQLALCHEMY_TEST_URL = "sqlite://"
engine = create_engine(
    SQLALCHEMY_TEST_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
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
    from routers import claims as claims_router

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
        assert data[0]["amount"] == 4500.0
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
        assert data["amount"] == 40000.0
        assert data["estimated_repair_cost"] == 38500.0
        assert data["indicative_net_amount"] == 38000.0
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
        assert "does not appear to be a claim" in res.json()["detail"]["message"]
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
