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
