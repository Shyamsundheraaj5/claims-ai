from contextlib import asynccontextmanager
from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from google import genai
from sqlalchemy import text
from sqlalchemy.orm import Session

from config import settings
from database import SessionLocal, get_db
from routers import admin, auth, claims
import rules


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        from models import PolicyLimit
        with SessionLocal() as db:
            for row in db.query(PolicyLimit).all():
                if row.category in rules.CATEGORY_RULES:
                    rules.CATEGORY_RULES[row.category]["max_amount_inr"] = row.max_amount_inr
                    rules.CATEGORY_RULES[row.category]["submission_deadline_days"] = row.submission_deadline_days
    except Exception:
        pass
    client = genai.Client(api_key=settings.GEMINI_API_KEY.get_secret_value())
    yield {"llm": client}


app = FastAPI(title="Claims API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

app.include_router(auth.router)
app.include_router(claims.router)
app.include_router(admin.router)
app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/", include_in_schema=False)
def serve_ui():
    return FileResponse("static/index.html")


@app.get("/health", tags=["Health"])
def health_check(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
        return {"status": "ok", "database": "connected"}
    except Exception:
        raise HTTPException(status_code=503, detail="Database unavailable")
