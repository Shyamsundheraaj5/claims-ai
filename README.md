# Claims AI Backend

A FastAPI backend for managing expense claims with JWT authentication, PostgreSQL + Alembic migrations, and automated receipt extraction using Google Gemini.

## Tech Stack
- **FastAPI** + **Pydantic v2** (`pydantic-settings`)
- **PostgreSQL** + **SQLAlchemy 2.0** + **Alembic**
- **JWT Auth** (`pyjwt`, `pwdlib[argon2]`)
- **Google GenAI** (`google-genai`, `pypdf`)
- **Testing:** `pytest` + `TestClient`

## Setup

1. **Install dependencies:**
   ```bash
   uv sync
   ```

2. **Configure environment variables:**
   Create a `.env` file in the project root:
   ```env
   DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5432/claims_db
   SECRET_KEY=your-secret-key
   GEMINI_API_KEY=your-gemini-api-key
   ```

3. **Run database migrations:**
   ```bash
   uv run alembic upgrade head
   ```

4. **Start the server:**
   ```bash
   uv run uvicorn main:app --reload
   ```
   Open `http://127.0.0.1:8000/docs` to explore the API.

## Run Tests
```bash
uv run pytest
```
