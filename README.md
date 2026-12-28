<div align="center">

# claims-ai

**Employee Expense Reimbursement & Approval API**  
*Upload a receipt, review AI-extracted fields, enforce policy rules, and record every decision in an immutable audit log.*

[![CI](https://github.com/Shyamsundheraaj5/claims-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/Shyamsundheraaj5/claims-ai/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.13-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-005571?style=flat-square&logo=fastapi)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?style=flat-square&logo=postgresql&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-ready-2496ED?style=flat-square&logo=docker&logoColor=white)

**[Live Demo](https://claims-ai.onrender.com/)** · **[API Docs](https://claims-ai.onrender.com/docs)** · **[Health Check](https://claims-ai.onrender.com/health)**

<sub>Hosted on Render Free tier + Neon PostgreSQL — first load after idle may take ~30–50s.</sub>

</div>

---

## Try It Live (Demo Accounts)

| Role | Email | Password | What to explore |
| --- | --- | --- | --- |
| **`employee`** | `employee@example.com` | `Password@#098` | Upload or photograph a receipt, review AI-filled fields, submit & track status |
| **`reviewer`** | `reviewer@example.com` | `Password@#098` | Side-by-side pending queue with receipt preview, mismatches, and policy flags |
| **`admin`** | `admin@example.com` | `Password@#098` | Manage user roles, PostgreSQL-persisted category limits, audit history & CSV export |

> Shared demo accounts — please upload **synthetic test receipts** only.

---

## Scope

`claims-ai` handles money an employee spends for work and asks the company to pay back.

| In scope | Out of scope (rejected with `422`) |
| --- | --- |
| **Travel:** flights, trains, cabs, fuel/mileage, parking, tolls | Motor or health insurance claims |
| **Accommodation** & **business meals** | Salary slips & payroll |
| **Office supplies** & **work equipment** | Vendor invoices & company purchase orders |
| **Internet / phone bills** | Offer letters, resumes & grade reports |
| **Training, certifications & software subscriptions** | Any unrelated PDF or image |

---

## Architecture

```mermaid
flowchart LR
    UI["Role-Based Web UI\n(HTML / CSS / JS)"] --> API["FastAPI on Render\n(Docker)"]
    API --> AUTH["JWT + RBAC\n+ Login Rate Limit"]
    API --> DB[("Neon PostgreSQL 16\n(5 tables + trigger)")]
    API --> FS[("Local uploads/\n(R2 planned)")]
    API --> LLM["Gemini 3.5 Flash Lite\n(structured JSON)"]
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

- `POST /claims/prefill` scans a receipt and pre-fills the form **without saving** until the employee submits.
- Open claims can be **soft-deleted** (`is_deleted = true`) by the owner or an admin.
- Every action writes an immutable row to `audit_logs` in the same DB transaction — protected by a PostgreSQL `BEFORE UPDATE OR DELETE` trigger (`trg_audit_logs_immutable`).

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
| Manage user roles & expense limits | No | No | Yes* |
| View cross-claim audit history | No | No | Yes |

<sub>*Admins cannot change their own role, remove the last admin, or approve/reject/override/close their own claims — another `reviewer` or `admin` must review them.</sub>

---

## Policy Limits & Date Rules

Category limits and submission deadlines are stored in the PostgreSQL **`policy_limits`** table and editable from the **Admin Console**.

| Category | Default Max (INR) | Submission Deadline |
| --- | :---: | :---: |
| `travel` | `50,000` | `30` days |
| `accommodation` | `30,000` | `30` days |
| `training` | `25,000` | `30` days |
| `office` | `15,000` | `30` days |
| `meal` | `5,000` | `14` days |
| `connectivity` | `3,000` | `30` days |
| `general` | `10,000` | `30` days |

- **Authoritative submission date:** Uses the server's `created_at` converted to **IST (`Asia/Kolkata`)** rather than trusting a potentially backdated form date.
- **Safe failure mode:** Non-INR currency limits, missing event dates, and invalid date order route to **`manual_review`**, never automatic rejection.
- **Duplicate detection:** Flags claims sharing the same normalized `vendor` (extracted as a fixed field), `expense_date`, `amount`, and `currency`.

---

## Engineering Highlights

- **Exact money math:** `Decimal` and `NUMERIC(12, 2)` across SQLAlchemy models, Pydantic schemas, and line-item/proof verification.
- **Reliable receipt extraction:** Fixed `vendor` and `payment_method` schema fields, plus explicit mapping of `Receipt No`, `Invoice No`, `Bill No`, `Ref No`, `Order ID`, `Booking ID`, and `PNR` → `claim_number`.
- **Concurrency control:** Optimistic locking via `claims.version` and atomic conditional `UPDATE ... WHERE version = :v` returns `409 Conflict` if two reviewers decide simultaneously.
- **Security by default:** Argon2 password hashing, `60 min` HS256 JWT, login rate limiting (`5` attempts / `60s` → `429`), explicit `CORS_ORIGINS` allowlist, CSV formula-injection escaping (`=`, `+`, `-`, `@`), `SHA-256` active-row file dedupe, magic-byte validation (`10 MB`, `10` pages), `30s` Gemini timeout, and untrusted-data `system_instruction` framing.
- **Zero-bundler frontend:** Strictly semantic HTML5, Vanilla CSS, and ES6+ Vanilla JS (`static/index.html`, `styles.css`, `app.js`) with native `<dialog>` confirmations, mobile camera capture, expired-session handling, and split-pane reviewer triage.
- **CI on real PostgreSQL:** GitHub Actions runs `uv sync --frozen`, all `21` Alembic migrations, and all `39` pytest tests against `postgres:16` on every push and PR.

---

## API Overview

| Group | Method | Path | Purpose |
| --- | --- | --- | --- |
| System | `GET` | `/`, `/health` | Web UI, PostgreSQL health check |
| Auth | `POST` / `GET` | `/register`, `/login`, `/me` | Sign up, rate-limited JWT login, current user |
| Claims | `GET` / `POST` | `/claims` | List active claims (role-scoped), create claim |
| Claims | `GET` / `PATCH` / `DELETE` | `/claims/{id}` | Fetch, update, soft-delete |
| Export | `GET` | `/claims/export` | Role-scoped, formula-safe CSV export |
| AI | `POST` | `/claims/prefill` | Scan receipt to pre-fill form without saving |
| AI | `POST` | `/claims/upload` | Extract 1+ claims from a PDF/image packet |
| AI | `POST` | `/claims/{id}/verify` | Compare claimed values vs. proofs (`verification_report`) |
| Proofs | `POST` / `GET` | `/claims/{id}/attachments`, `.../{att_id}/file` | Upload/download labeled proofs |
| Workflow | `POST` | `/claims/{id}/request-info` | Request custom text or strict-type file proofs |
| Workflow | `PATCH` | `/claims/{id}/review` | Approve/reject with `expected_version` lock |
| Workflow | `POST` | `/claims/{id}/followup`, `/proceed`, `/close` | Appeal, waiver, permanent close |
| Audit | `GET` | `/claims/{id}/audit` | Read immutable per-claim audit trail |
| Admin | `GET` / `PATCH` | `/admin/users`, `/admin/users/{id}/role` | List users, update roles |
| Admin | `GET` / `PATCH` | `/admin/limits`, `/admin/limits/{category}` | Read/update persisted category limits |
| Admin | `GET` | `/admin/audit` | Cross-claim audit history |

---

## Project Metrics

| Metric | Value |
| --- | --- |
| API endpoints | `28` (`2` system, `3` auth, `18` claims/AI/workflow/CSV/audit, `5` admin) |
| Database schema | `5` PostgreSQL tables, `21` Alembic migrations |
| Automated tests | `39 passed` (PostgreSQL 16 in CI & SQLite locally) |
| Python codebase | `4,115` lines across `15` files (excluding migrations/static) |
| Upload guardrails | `10 MB` max · `10` PDF pages · magic-byte check (`%PDF`, `PNG`, `JPEG`) |
| Auth & AI limits | `60 min` JWT · `5` login fails / `60s` · `30s` Gemini timeout |

---

## Project Structure

```text
main.py, config.py, database.py, models.py, schemas.py, auth.py, rules.py
routers/   auth.py, claims.py, admin.py   # HTTP routes, RBAC, DB & audit logging
services/  files.py, extraction.py        # Upload checks/storage, Gemini AI & math checks
static/    index.html, styles.css, app.js # Role-based vanilla UI (no bundler)
scripts/   benchmark_receipts.py          # Mismatch detection benchmark
tests/     test_api.py                    # SQLite + PostgreSQL CI test suite (39 tests)
.github/workflows/ci.yml                  # PostgreSQL 16 CI on push & pull requests
Dockerfile, .dockerignore                 # Non-root image (excludes .env & uploads/)
alembic/, samples/, uploads/
```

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

- Web UI: `http://127.0.0.1:8000/`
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
# Fast local run (SQLite)
uv run pytest -q

# Real PostgreSQL
TEST_DATABASE_URL=postgresql+psycopg://USER:PASSWORD@localhost:5432/claims_test_db uv run pytest -q

# Receipt mismatch benchmark
uv run python scripts/benchmark_receipts.py
```

---

## Known Limitations

- **Local file storage (Cloudflare R2 planned):** Proof files currently live in `uploads/` (ephemeral on Render Free tier restarts); swapping `services/files.py` to **Cloudflare R2** (10 GB/month free, S3-compatible) is the next planned upgrade.
- **In-memory login rate limiting:** Rate-limit buckets reset on server restart; multi-worker deployments should back them with PostgreSQL/Redis.
- **Synchronous AI path:** Extraction and verification run inline with a `30s` timeout rather than via a background job queue (ARQ/Celery).
