# claims-ai

An internal Claims & Approval API built with **FastAPI**, **PostgreSQL**, **SQLAlchemy 2.0**, **Alembic**, and **Google Gemini** (`gemini-3.5-flash-lite`).

Submit claims with labeled proof files, verify claimed values against AI-extracted evidence, enforce `employee -> reviewer -> admin` workflows, and record every action in an immutable audit log.

---

## Architecture

```mermaid
flowchart LR
    UI["Web UI / API Client"] --> API["FastAPI"]
    API --> AUTH["JWT + RBAC"]
    API --> DB[("PostgreSQL 16")]
    API --> FS[("Local uploads/")]
    API --> LLM["Gemini 3.5 Flash Lite"]
```

---

## Project Structure

```text
main.py, config.py, database.py, models.py, schemas.py, auth.py, rules.py
routers/   auth.py, claims.py            # HTTP routes, RBAC, DB & audit logging
services/  files.py, extraction.py       # Upload validation/storage, Gemini AI & math checks
static/    index.html, styles.css, app.js # Vanilla HTML/CSS/JS frontend (no bundler)
tests/     test_api.py                   # Isolated SQLite + FakeLLM + tmp_path uploads
alembic/, samples/, uploads/
```

---

## Claim Lifecycle

```mermaid
stateDiagram-v2
    [*] --> pending : Create / Upload
    pending --> approved : Reviewer or Admin
    pending --> rejected : Reviewer or Admin (note required)
    rejected --> pending : Owner Follow-up
    approved --> approved : Admin Override
    approved --> rejected : Admin Override
    rejected --> approved : Admin Override
    approved --> closed : Admin Permanent Close
    rejected --> closed : Admin Permanent Close
    closed --> [*]
```

Every create, upload, update, attachment, proof request, verification, follow-up, approval, rejection, close, and soft-delete writes an immutable row to `audit_logs` in the same database transaction.

---

## Data Model

```mermaid
erDiagram
    USERS ||--o{ CLAIMS : submits
    USERS ||--o{ AUDIT_LOGS : performs
    CLAIMS ||--o{ CLAIM_ATTACHMENTS : has
    CLAIMS ||--o{ AUDIT_LOGS : records

    USERS {
        int id PK
        string email UK
        string hashed_password
        enum role "EMPLOYEE | REVIEWER | ADMIN"
    }
    CLAIMS {
        int id PK
        int user_id FK
        string claim_number "partial UK (active)"
        float amount
        string currency
        string category
        date expense_date
        enum status "pending | approved | rejected"
        bool is_closed
        bool is_deleted
        json timeline
        json details
        json requested_items
        json review_warnings
        string last_verified_status "verified | mismatch | stale"
    }
    CLAIM_ATTACHMENTS {
        int id PK
        int claim_id FK
        string file_key
        string filename
        string label
        string content_type
        string file_hash
    }
    AUDIT_LOGS {
        int id PK
        int claim_id FK
        int actor_id FK
        string action
        string old_status
        string new_status
        string note
    }
```

---

## Roles & Permissions

| Action | `employee` | `reviewer` | `admin` |
| --- | :---: | :---: | :---: |
| Submit / edit / attach proofs (own open claim) | Yes | Yes | Yes |
| Verify proof with AI | Own | All | All |
| View claim / files / audit log | Own | All | All |
| Request custom text or strict-type file proofs | No | Yes | Yes |
| Approve / reject `pending` claims | No | Others only | Any |
| Override an already-reviewed claim | No | No | Yes |
| Follow up on a rejected claim | Own | Own | Own |
| Permanently close a decided claim | No | No | Yes |
| Soft-delete an open claim | Own | Own | Any |

---

## Core Engineering Highlights

- **Form-first + AI verification:** Claimers fill a structured form (plus freeform `details` and labeled supporting proofs). `POST /claims/{id}/verify` compares submitted values against attached proofs and flags `amount`, `currency`, `date`, and `reference` mismatches.
- **AI verification freshness:** `last_verified_status` tracks `verified`, `mismatch`, and automatically flips to `stale` whenever the claim or attachments change.
- **Custom proof requests:** Reviewers/admins can request mixed `text` and `file` items with strict `accepted_types` (`pdf`, `png`, `jpeg`) enforced with `415` on upload.
- **Deduplication & soft deletes:** `SHA-256` `file_hash` lookup filters `is_deleted = false`; `claim_number` uses a partial unique index for active rows.
- **Security & reliability:** `lifespan` shared async `genai.Client`, `SecretStr` config, `run_in_threadpool` for `pypdf`, magic-byte validation (`10 MB`, `10` pages), `30s` timeout, `system_instruction` untrusted-data framing, XSS-escaped card UI, and controlled `409` / `415` / `422` / `502` / `504` responses.
- **Vanilla frontend:** Split into `static/index.html`, `static/styles.css`, and `static/app.js` with no frameworks or build step—served via FastAPI (`GET /` and `/static`), featuring status filter triage, collapsible claim form, native `<dialog>` modals, delegated event handlers, and XSS-escaped rendering.
- **Tests:** `21 passed` in `tests/test_api.py` using an isolated in-memory SQLite DB, `FakeLLM` dependency overrides, and an `autouse` `tmp_path` upload fixture.

---

## Limits & Observed Metrics

| Metric | Value |
| --- | --- |
| API endpoints | `21` (`2` system, `3` auth, `16` claims / AI / workflow / audit) |
| Database schema | `4` PostgreSQL tables, `18` Alembic migrations |
| RBAC roles | `3` (`employee`, `reviewer`, `admin`) |
| Automated tests | `21 passed` (`tests/test_api.py`, ~`3.4s`) |
| Python codebase | `2,708` lines across `13` files (app + tests, excluding migrations/static) |
| Observed Gemini usage | `20` requests, `28,534` input / `3,802` output tokens (~`1,427` in / `190` out per packet) |
| Max upload size | `10 MB` per file (magic-byte checked: `%PDF`, `PNG`, `JPEG`) |
| Max PDF pages | `10` pages (`pypdf`, offloaded via `run_in_threadpool`) |
| AI request timeout | `30s` (`asyncio.timeout`) |
| JWT expiry | `60 min` (`HS256`, Argon2 password hashing) |
| File dedupe hash | `SHA-256` (`64`-char hex, active rows only) |
| Max claim amount | `10,000,000` (with `> 2x` repair-cost sanity check) |

---

## Endpoints

| Group | Method | Path | Purpose |
| --- | --- | --- | --- |
| System | `GET` | `/`, `/health` | Web UI, PostgreSQL health check |
| Auth | `POST` / `GET` | `/register`, `/login`, `/me` | Account creation, JWT login (`60m`), current user |
| Claims | `GET` / `POST` | `/claims` | List active claims (role-scoped), create claim |
| Claims | `GET` / `PATCH` / `DELETE` | `/claims/{id}` | Fetch, update, soft-delete |
| AI | `POST` | `/claims/upload` | Extract 1+ claims from a PDF/image packet |
| AI | `POST` | `/claims/{id}/verify` | Compare claimed values against attached proofs |
| Proofs | `POST` / `GET` | `/claims/{id}/attachments`, `.../{att_id}/file` | Upload/download labeled proofs |
| Workflow | `POST` | `/claims/{id}/request-info` | Request custom text or strict-type file proofs |
| Workflow | `PATCH` | `/claims/{id}/review` | Approve or reject (note required on reject) |
| Workflow | `POST` | `/claims/{id}/followup`, `/claims/{id}/proceed`, `/claims/{id}/close` | Appeal, missing-proof waiver, permanent close |
| Audit | `GET` | `/claims/{id}/audit` | Read immutable audit trail |

---

## Local Setup

```bash
uv sync
```

Create `.env` in the project root:

```env
DATABASE_URL=postgresql+psycopg://USER:PASSWORD@localhost:5432/claims_db
SECRET_KEY=your-secret-key
GEMINI_API_KEY=your-gemini-api-key
```

Run migrations and start the server:

```bash
uv run alembic upgrade head
uv run uvicorn main:app --reload
```

- UI: `http://127.0.0.1:8000/`
- OpenAPI docs: `http://127.0.0.1:8000/docs`

Promote a test user to `REVIEWER` or `ADMIN`:

```sql
UPDATE users SET role = 'REVIEWER' WHERE email = 'reviewer@example.com';
UPDATE users SET role = 'ADMIN'    WHERE email = 'admin@example.com';
```

Run tests:

```bash
uv run pytest
```

---

## Known Limitations

- **Local file storage:** Proof files live in `uploads/` for local dev; production should swap to S3/R2/MinIO.
- **Synchronous AI path:** Extraction and verification run inline with a `30s` timeout rather than via a background queue (ARQ/Celery).
- **No built-in user-role management UI:** Role promotion is done directly in PostgreSQL.
