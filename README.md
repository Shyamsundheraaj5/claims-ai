# claims-ai

An internal **employee expense reimbursement & approval API** built with **FastAPI**, **PostgreSQL 16**, **SQLAlchemy 2.0**, **Alembic**, and **Google Gemini** (`gemini-3.5-flash-lite`).

Employees upload or photograph receipts to auto-fill claim fields, reviewers triage a side-by-side pending queue showing claimed vs. extracted values and broken policy rules, and admins manage roles, expense limits, immutable audit history, and CSV exports.

**Live demo:** [https://claims-ai.onrender.com/](https://claims-ai.onrender.com/) · [API Docs](https://claims-ai.onrender.com/docs) · [Health](https://claims-ai.onrender.com/health)  
*(Hosted on Render Free tier + Neon PostgreSQL — first load after idle may take ~30–50s.)*

---

## Scope

`claims-ai` covers money an employee spends for work and asks the company to reimburse.

**Supported expenses:**
- **Travel:** flights, trains, cabs, fuel/mileage, parking, and tolls
- **Accommodation & business meals**
- **Office supplies & work equipment**
- **Internet or phone bills**
- **Training, certifications, and software subscriptions**

**What the API handles:**
- Login and role-based access (`employee`, `reviewer`, `admin`)
- Claim creation, receipt upload, and AI extraction
- Category limits, submission deadlines, and duplicate checks
- Review, approve, reject, or request more proof
- Status tracking, immutable audit history, and CSV export

**Out of scope:** motor or health insurance claims, salary and payroll, vendor invoices, and company purchase orders.

---

## Architecture

```mermaid
flowchart LR
    UI["Role-based Web UI / API Client"] --> API["FastAPI on Render (Docker)"]
    API --> AUTH["JWT + RBAC + Rate Limit"]
    API --> DB[("Neon PostgreSQL 16")]
    API --> FS[("Local uploads/ (R2 planned)")]
    API --> LLM["Gemini 3.5 Flash Lite"]
```

---

## Project Structure

```text
main.py, config.py, database.py, models.py, schemas.py, auth.py, rules.py
routers/   auth.py, claims.py, admin.py  # HTTP routes, RBAC, DB & audit logging
services/  files.py, extraction.py       # Upload validation/storage, Gemini AI & math checks
static/    index.html, styles.css, app.js # Role-based vanilla HTML/CSS/JS frontend (no bundler)
scripts/   benchmark_receipts.py         # Receipt mismatch detection benchmark
tests/     test_api.py                   # SQLite + PostgreSQL CI test suite (37 tests)
.github/workflows/ci.yml                 # PostgreSQL 16 CI on push & pull requests
Dockerfile, .dockerignore                # Non-root container image (excludes .env & uploads/)
alembic/, samples/, uploads/
```

---

## Claim Lifecycle

```mermaid
stateDiagram-v2
    [*] --> pending : Create / Upload / Prefill + Submit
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

- `POST /claims/prefill` does not save a claim until the employee reviews and submits the form.
- Open claims can also be soft-deleted (`is_deleted = true`) by the owner or an admin.
- Every create, upload, update, attachment, proof request, verification, follow-up, approval, rejection, close, and soft-delete writes an immutable row to `audit_logs` in the same database transaction. A database-level `BEFORE UPDATE OR DELETE` trigger (`trg_audit_logs_immutable`) blocks tampering directly in PostgreSQL.

---

## Roles & Permissions

| Action | `employee` | `reviewer` | `admin` |
| --- | :---: | :---: | :---: |
| Scan receipt to auto-fill & submit own claim | Yes | Yes | Yes |
| Edit / attach proofs / soft-delete own open claim | Yes | Yes | Yes |
| Run AI proof verification | Own | Any claim | Any claim |
| View claim / files / audit log | Own | All | All |
| Request custom text or strict-type file proofs | No | Yes | Yes |
| Approve / reject `pending` claims | No | Others only | Others only |
| Override an already-reviewed claim | No | No | Others only |
| Follow up on a rejected claim | Own | Own | Own |
| Permanently close a decided claim | No | No | Others only |
| Export CSV (formula-safe) | Own | All | All |
| Manage user roles & expense limits | No | No | Yes (cannot change own role or remove last admin) |
| View cross-claim audit history | No | No | Yes |

Because admins cannot approve, reject, override, or close their own claims, another `reviewer` or `admin` must be available—otherwise those claims remain `pending`.

---

## Core Engineering Highlights

- **Exact money handling:** `Decimal` and `NUMERIC(12, 2)` across models, schemas, and line-item/proof math checks.
- **Policy engine & duplicate flagging:** Category INR limits and submission deadlines (`travel`: 50k/30d, `meal`: 5k/14d, `medical`: 25k/45d, `office`: 15k/30d, `general`: 10k/30d), plus non-blocking duplicate flags by vendor/title, date, and amount.
- **Concurrency safety:** Optimistic locking via `claims.version` and atomic conditional `UPDATE ... WHERE version = :v` prevents two reviewers from deciding a claim simultaneously (`409 Conflict`).
- **Role-based vanilla UI:** Split into `static/index.html`, `static/styles.css`, and `static/app.js` with no frameworks or build step:
  - **Employee:** Mobile-friendly receipt upload/camera capture (`POST /claims/prefill`), editable AI-filled form, and status tracker.
  - **Reviewer:** Side-by-side pending queue with live receipt preview beside claimed vs. extracted values, highlighted mismatches, and policy flags.
  - **Admin:** Role management, expense limits, cross-claim audit history, and CSV export.
- **Security & reliability:** Login rate limiting (`5` attempts / `60s` → `429`), explicit `CORS_ORIGINS` allowlist, formula-injection escaping on CSV export (`=`, `+`, `-`, `@`), `SHA-256` active-row file dedupe, magic-byte checks (`10 MB`, `10` pages), `30s` Gemini timeout, `system_instruction` untrusted-data framing, and `lifespan`-shared async `genai.Client`.
- **Automated CI:** GitHub Actions runs `uv sync --frozen`, `alembic upgrade head`, and all `37` tests against a real `postgres:16` service container on every push and pull request.

---

## Limits & Observed Metrics

| Metric | Value |
| --- | --- |
| API endpoints | `28` (`2` system, `3` auth, `18` claims / AI / workflow / CSV / audit, `5` admin) |
| Database schema | `5` PostgreSQL tables (`users`, `claims`, `claim_attachments`, `audit_logs`, `policy_limits`), `21` Alembic migrations |
| RBAC roles | `3` (`employee`, `reviewer`, `admin`) |
| Automated tests | `37 passed` (PostgreSQL 16 in CI & SQLite locally) |
| Python codebase | `3,932` lines across `15` files (app + scripts + tests, excluding migrations/static) |
| Max upload size | `10 MB` per file (magic-byte checked: `%PDF`, `PNG`, `JPEG`) |
| Max PDF pages | `10` pages (`pypdf`, offloaded via `run_in_threadpool`) |
| AI request timeout | `30s` (`asyncio.timeout`) |
| Login rate limit | `5` failed attempts per `60s` per IP + email (`429`) |
| JWT expiry | `60 min` (`HS256`, Argon2 password hashing) |

---

## Endpoints

| Group | Method | Path | Purpose |
| --- | --- | --- | --- |
| System | `GET` | `/`, `/health` | Web UI, PostgreSQL health check |
| Auth | `POST` / `GET` | `/register`, `/login`, `/me` | Account creation, rate-limited JWT login, current user |
| Claims | `GET` / `POST` | `/claims` | List active claims (role-scoped), create claim |
| Claims | `GET` / `PATCH` / `DELETE` | `/claims/{id}` | Fetch, update, soft-delete |
| Export | `GET` | `/claims/export` | Role-scoped, formula-safe CSV export |
| AI | `POST` | `/claims/prefill` | Scan receipt to prefill form without saving |
| AI | `POST` | `/claims/upload` | Extract 1+ claims from a PDF/image packet |
| AI | `POST` | `/claims/{id}/verify` | Compare claimed values against proofs (`verification_report`) |
| Proofs | `POST` / `GET` | `/claims/{id}/attachments`, `.../{att_id}/file` | Upload/download labeled proofs |
| Workflow | `POST` | `/claims/{id}/request-info` | Request custom text or strict-type file proofs |
| Workflow | `PATCH` | `/claims/{id}/review` | Approve or reject with `expected_version` lock |
| Workflow | `POST` | `/claims/{id}/followup`, `/claims/{id}/proceed`, `/claims/{id}/close` | Appeal, waiver, permanent close |
| Audit | `GET` | `/claims/{id}/audit` | Read immutable per-claim audit trail |
| Admin | `GET` / `PATCH` | `/admin/users`, `/admin/users/{id}/role` | List users, update roles |
| Admin | `GET` / `PATCH` | `/admin/limits`, `/admin/limits/{category}` | Read/update category limits & deadlines |
| Admin | `GET` | `/admin/audit` | Cross-claim audit history |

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

### Docker

```bash
docker build -t claims-ai .
docker run --rm -p 8000:8000 --env-file .env \
  -e DATABASE_URL=postgresql+psycopg://USER:PASSWORD@host.docker.internal:5432/claims_db \
  -v claims_uploads:/app/uploads claims-ai
```

### Tests & Benchmark

```bash
# SQLite (fast local run)
uv run pytest -q

# Real PostgreSQL
TEST_DATABASE_URL=postgresql+psycopg://USER:PASSWORD@localhost:5432/claims_test_db uv run pytest -q

# Receipt mismatch benchmark
uv run python scripts/benchmark_receipts.py
```

---

## Known Limitations

- **Local file storage (Cloudflare R2 planned):** Proof files currently live in `uploads/` (ephemeral on Render Free tier restarts); swapping `services/files.py` to **Cloudflare R2** (10 GB/month free, S3-compatible) is the next planned upgrade for persistent storage.
- **In-memory login rate limiting:** Rate-limit buckets reset on server restart; multi-worker deployments should back them with PostgreSQL/Redis. (Category policy limits are already persisted in the `policy_limits` table.)
- **Synchronous AI path:** Extraction and verification run inline with a `30s` timeout rather than via a background job queue (ARQ/Celery).
