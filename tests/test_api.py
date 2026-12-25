from fastapi.testclient import TestClient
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


def test_health():
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok", "database": "connected"}


def test_register_login_and_claims():
    # 1. Register
    res = client.post(
        "/register",
        json={"email": "pytest@example.com", "password": "password123"},
    )
    assert res.status_code == 201
    assert res.json()["email"] == "pytest@example.com"

    # 2. Login
    res = client.post(
        "/login",
        data={"username": "pytest@example.com", "password": "password123"},
    )
    assert res.status_code == 200
    token = res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # 3. Create claim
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

    # 4. List claims
    res = client.get("/claims", headers=headers)
    assert res.status_code == 200
    assert len(res.json()) == 1
    assert res.json()[0]["id"] == claim_id


class _FakeAsyncModels:
    async def generate_content(self, **kwargs):
        from types import SimpleNamespace
        return SimpleNamespace(
            text='{"title": "Flight Ticket", "amount": 4500.0, "category": "Travel", "expense_date": "2026-12-25"}'
        )


class FakeLLM:
    def __init__(self):
        from types import SimpleNamespace
        self.aio = SimpleNamespace(models=_FakeAsyncModels())


def test_upload_claim_receipt():
    from routers.claims import get_genai_client

    app.dependency_overrides[get_genai_client] = lambda: FakeLLM()
    try:
        res = client.post(
            "/login",
            data={"username": "pytest@example.com", "password": "password123"},
        )
        token = res.json()["access_token"]

        res = client.post(
            "/claims/upload",
            files={"file": ("receipt.png", b"\x89PNG\r\n\x1a\nfake-png-bytes", "image/png")},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert res.status_code == 201
        data = res.json()
        assert data["title"] == "Flight Ticket"
        assert data["amount"] == 4500.0
    finally:
        app.dependency_overrides.pop(get_genai_client, None)


def _make_fake_llm(text: str | None):
    from types import SimpleNamespace

    class _Models:
        async def generate_content(self, **kwargs):
            return SimpleNamespace(text=text)

    return SimpleNamespace(aio=SimpleNamespace(models=_Models()))


def _get_auth_headers():
    res = client.post(
        "/login",
        data={"username": "pytest@example.com", "password": "password123"},
    )
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def test_duplicate_upload_returns_409():
    from routers.claims import get_genai_client

    app.dependency_overrides[get_genai_client] = lambda: FakeLLM()
    try:
        headers = _get_auth_headers()
        res = client.post(
            "/claims/upload",
            files={"file": ("receipt.png", b"\x89PNG\r\n\x1a\nfake-png-bytes", "image/png")},
            headers=headers,
        )
        assert res.status_code == 409
        assert "Duplicate document" in res.json()["detail"]
    finally:
        app.dependency_overrides.pop(get_genai_client, None)


def test_missing_amount_returns_422():
    from routers.claims import get_genai_client

    payload = '{"title": "Broken Lamp", "currency": "INR", "category": "Repair", "expense_date": "2026-12-12"}'
    app.dependency_overrides[get_genai_client] = lambda: _make_fake_llm(payload)
    try:
        headers = _get_auth_headers()
        res = client.post(
            "/claims/upload",
            files={"file": ("missing-amt.png", b"\x89PNG\r\n\x1a\nmissing-amount", "image/png")},
            headers=headers,
        )
        assert res.status_code == 422
        assert res.json()["detail"]["message"] == "Claim amount missing. Please provide the amount manually."
    finally:
        app.dependency_overrides.pop(get_genai_client, None)


def test_empty_llm_response_returns_502():
    from routers.claims import get_genai_client

    app.dependency_overrides[get_genai_client] = lambda: _make_fake_llm("")
    try:
        headers = _get_auth_headers()
        res = client.post(
            "/claims/upload",
            files={"file": ("empty.png", b"\x89PNG\r\n\x1a\nempty-response", "image/png")},
            headers=headers,
        )
        assert res.status_code == 502
    finally:
        app.dependency_overrides.pop(get_genai_client, None)


def test_multi_amount_and_dates_extraction():
    from routers.claims import get_genai_client

    payload = (
        '{"title": "Vehicle Repair", "amount": 40000.0, '
        '"estimated_repair_cost": 38500.0, "indicative_net_amount": 38000.0, '
        '"currency": "INR", "category": "Repair", '
        '"expense_date": "2026-12-12", "incident_date": "2026-12-12", "submission_date": "2026-12-18"}'
    )
    app.dependency_overrides[get_genai_client] = lambda: _make_fake_llm(payload)
    try:
        headers = _get_auth_headers()
        res = client.post(
            "/claims/upload",
            files={"file": ("repair.png", b"\x89PNG\r\n\x1a\nrepair-claim-bytes", "image/png")},
            headers=headers,
        )
        assert res.status_code == 201
        data = res.json()
        assert data["amount"] == 40000.0
        assert data["estimated_repair_cost"] == 38500.0
        assert data["indicative_net_amount"] == 38000.0
        assert data["incident_date"] == "2026-12-12"
        assert data["submission_date"] == "2026-12-18"
    finally:
        app.dependency_overrides.pop(get_genai_client, None)


def test_placeholder_fields_normalize_to_null_and_flag_missing():
    from routers.claims import get_genai_client

    payload = (
        '{"title": "Auto Repair Claim", "claim_number": "MTR/26/0917/00482", '
        '"amount": 49090.0, "estimated_repair_cost": 44840.0, "indicative_net_amount": 34400.0, '
        '"currency": "INR", "category": "Auto Insurance Claim", '
        '"expense_date": "2026-11-07", "incident_date": "2026-11-07", '
        '"submission_date": "2026-11-19", "declaration_date": "2026-11-20", '
        '"driving_licence_number": "NOT PROVIDED", '
        '"police_report_reference": "Not provided; claimant states no police report was made.", '
        '"signature_present": false}'
    )
    app.dependency_overrides[get_genai_client] = lambda: _make_fake_llm(payload)
    try:
        headers = _get_auth_headers()
        res = client.post(
            "/claims/upload",
            files={"file": ("placeholders.png", b"\x89PNG\r\n\x1a\nplaceholder-test", "image/png")},
            headers=headers,
        )
        assert res.status_code == 201
        data = res.json()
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

    payload = (
        '{"title": "Workshop Invoice", "claim_number": "MTR/26/1225/00894", '
        '"amount": 51330.0, "subtotal": 43500.0, "tax_amount": 7830.0, '
        '"currency": "INR", "category": "Auto Insurance Claim", '
        '"expense_date": "2026-12-12", '
        '"line_items": ['
        '{"description": "Bumper Replacement", "amount": 25000.0}, '
        '{"description": "Painting", "amount": 17000.0}'
        ']}'
    )
    app.dependency_overrides[get_genai_client] = lambda: _make_fake_llm(payload)
    try:
        headers = _get_auth_headers()
        res = client.post(
            "/claims/upload",
            files={"file": ("mismatch.png", b"\x89PNG\r\n\x1a\nmath-mismatch", "image/png")},
            headers=headers,
        )
        assert res.status_code == 201
        data = res.json()
        assert len(data["review_warnings"]) == 1
        assert "42000.0" in data["review_warnings"][0]
        assert "43500.0" in data["review_warnings"][0]
    finally:
        app.dependency_overrides.pop(get_genai_client, None)


def test_timeline_and_chronology_warning():
    from routers.claims import get_genai_client

    payload = (
        '{"title": "Timeline Claim", "claim_number": "MTR/26/1107/00001", '
        '"amount": 49090.0, "estimated_repair_cost": 44840.0, "currency": "INR", '
        '"category": "Auto Insurance Claim", "expense_date": "2026-11-07", '
        '"incident_date": "2026-11-07", "submission_date": "2026-11-19", '
        '"declaration_date": "2026-11-20", '
        '"timeline": ['
        '{"event": "towing_receipt", "event_date": "2026-11-05"}, '
        '{"event": "final_invoice", "event_date": "2026-11-14"}'
        ']}'
    )
    app.dependency_overrides[get_genai_client] = lambda: _make_fake_llm(payload)
    try:
        headers = _get_auth_headers()
        res = client.post(
            "/claims/upload",
            files={"file": ("timeline.png", b"\x89PNG\r\n\x1a\ntimeline-test", "image/png")},
            headers=headers,
        )
        assert res.status_code == 201
        data = res.json()
        assert len(data["timeline"]) == 2
        assert any("towing_receipt" in w for w in data["review_warnings"])
    finally:
        app.dependency_overrides.pop(get_genai_client, None)


def test_non_claim_document_returns_422():
    from routers.claims import get_genai_client

    payload = (
        '{"document_type": "other", "title": "Letter of Appointment", '
        '"amount": 5000.0, "currency": "INR", "category": "Internship Stipend", '
        '"expense_date": "2027-01-01"}'
    )
    app.dependency_overrides[get_genai_client] = lambda: _make_fake_llm(payload)
    try:
        headers = _get_auth_headers()
        res = client.post(
            "/claims/upload",
            files={"file": ("offer.png", b"\x89PNG\r\n\x1a\noffer-letter", "image/png")},
            headers=headers,
        )
        assert res.status_code == 422
        assert "does not appear to be a claim" in res.json()["detail"]["message"]
    finally:
        app.dependency_overrides.pop(get_genai_client, None)


def test_travel_ticket_uses_travel_rules():
    from routers.claims import get_genai_client

    payload = (
        '{"document_type": "receipt", "title": "Goibibo Flight Ticket Chennai to Surat", '
        '"claim_number": "GOFLDNTAOI959408837", "amount": 7318.0, "currency": "INR", '
        '"category": "Travel", "expense_date": "2026-11-08", '
        '"incident_date": "2026-11-08", "submission_date": "2026-11-06", '
        '"timeline": ['
        '{"event": "booking_date", "event_date": "2026-11-06"}, '
        '{"event": "flight_date", "event_date": "2026-11-08"}'
        ']}'
    )
    app.dependency_overrides[get_genai_client] = lambda: _make_fake_llm(payload)
    try:
        headers = _get_auth_headers()
        res = client.post(
            "/claims/upload",
            files={"file": ("flight.png", b"\x89PNG\r\n\x1a\nflight-ticket", "image/png")},
            headers=headers,
        )
        assert res.status_code == 201
        data = res.json()
        assert data["missing_fields"] == []
        assert data["review_warnings"] == []
    finally:
        app.dependency_overrides.pop(get_genai_client, None)
