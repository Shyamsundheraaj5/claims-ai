# claims-ai

FastAPI backend for authenticated expense/insurance claim ingestion, PostgreSQL persistence, and structured document extraction via Google Gemini (`gemini-3.5-flash-lite`).

## Stack

- **API:** FastAPI, Pydantic v2, `pydantic-settings`
- **Database:** PostgreSQL 16, SQLAlchemy 2.0, Alembic
- **Auth:** PyJWT (`HS256`), `pwdlib` (Argon2)
- **Extraction:** `google-genai` (async `client.aio`), `pypdf`
- **Tests:** `pytest`, `TestClient`, in-memory SQLite override, `FakeLLM`
- **UI:** Single-file HTML + `fetch()` served at `GET /`

## Key Implementation Details

- **Shared LLM client:** Single `genai.Client` initialized once in FastAPI `lifespan` (`request.state.llm`) with `SecretStr` config loading from `.env`.
- **Non-blocking upload path:** `pypdf` page counting runs via `run_in_threadpool`; Gemini extraction runs asynchronously with a `30s` timeout.
- **Upload validation:** Magic-byte verification (`%PDF`, PNG, JPEG), `10 MB` max file size, `10` page max for PDFs.
- **Deduplication:** Two-layer uniqueness using `SHA-256` `file_hash` (checked before calling Gemini) and unique indexed `claim_number` in PostgreSQL (`409 Conflict`).
- **Financial & date disambiguation:** Separates `amount` (total claimed), `estimated_repair_cost` (prefers final invoice total over initial estimate), `indicative_net_amount`, `expense_date`, `incident_date`, `submission_date`, and `declaration_date`.
- **Missing field handling:** Normalizes placeholder strings (`NOT PROVIDED`, `N/A`, explanatory `"no police report"` text) to `null` via Pydantic `@field_validator` and exposes computed `missing_fields` on `ClaimResponse`.
- **Deterministic math checks:** `ClaimExtract` captures `line_items` tagged as `invoice`, `ancillary`, or `credit_note`. Python sums `invoice` lines and compares against printed `subtotal` (or `invoice + tax + credits` vs. `amount`), recording discrepancies in `review_warnings`.
- **Prompt-injection guardrails:** `system_instruction` treats document text/images as untrusted data; zero tool calling; strict JSON schema validation (`0 < amount <= 10,000,000`, `^[A-Z]{3}$` currency); server-owned `user_id` and `PENDING` status; rejects `amount > 2x estimated_repair_cost` with `422`.
- **Controlled error mapping:**
  - `409` duplicate `file_hash` or `claim_number`
  - `415` invalid file signature
  - `422` Pydantic validation error (explicit message when `amount` is missing) or `> 2x` repair cost check
  - `502` Gemini `APIError` or empty model response
  - `504` extraction timeout (`> 30s`)

## Verification

- `9 passed` in `tests/test_api.py` (health, auth, claims CRUD, receipt upload, duplicate `409`, missing amount `422`, empty response `502`, multi-amount/multi-date extraction, placeholder normalization, subtotal math mismatch warning).
- Verified end-to-end against PostgreSQL 16:
  - Clean 3-page claim packet (`MTR/26/0917/00482`): extracted `INR 49090` total, `INR 44840` final invoice (over `45430` estimate), `INR 34400` net, dates `2026-11-07` / `2026-11-19` / `2026-11-20`, `signature_present: false`.
  - Stress-test packet (`MTR/26/1225/00894`): read rotated `INR 2650` towing receipt into `INR 53980` total, kept missing fields `null`, and flagged subtotal mismatch in `review_warnings`.

## Endpoints

- `GET /` — Minimal HTML/JS UI
- `GET /health` — PostgreSQL connectivity check (`SELECT 1`)
- `POST /register` — Create user account
- `POST /login` — Issue JWT bearer token (`60` min expiry)
- `GET /claims` — List authenticated user's claims
- `POST /claims` — Create claim manually
- `POST /claims/upload` — Upload PDF/JPEG/PNG for Gemini extraction
- `GET /claims/{claim_id}` — Fetch single claim
- `DELETE /claims/{claim_id}` — Delete claim (`204`)

## Local Setup

1. Install dependencies:
   ```bash
   uv sync
   ```

2. Create `.env` in the project root:
   ```env
   DATABASE_URL=postgresql+psycopg://USER:PASSWORD@localhost:5432/claims_db
   SECRET_KEY=your-secret-key
   GEMINI_API_KEY=your-gemini-api-key
   ```

3. Apply database migrations:
   ```bash
   uv run alembic upgrade head
   ```

4. Start the server:
   ```bash
   uv run uvicorn main:app --reload
   ```
   UI: `http://127.0.0.1:8000/` | OpenAPI docs: `http://127.0.0.1:8000/docs`

## Tests

```bash
uv run pytest
```

## Known Limitations

- **Single claim per upload:** Extracts one `ClaimExtract` object per PDF; multi-claim packets require switching to a list schema and per-item validation.
- **Synchronous request path:** Uploads up to `10` pages run inline with a `30s` timeout rather than via a background job queue (e.g., ARQ/Celery).
- **Hard deletes & no RBAC:** `DELETE /claims/{id}` removes the row (and its `file_hash`) instead of soft-deleting for an audit trail; there is no admin role or approve/reject workflow yet.
- **Byte-level file hashing:** SHA-256 catches exact duplicate files only; re-scanned or re-exported copies produce a different hash and rely on `claim_number` uniqueness.
