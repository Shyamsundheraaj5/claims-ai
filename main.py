from contextlib import asynccontextmanager
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from google import genai
from sqlalchemy import text
from sqlalchemy.orm import Session

from config import settings
from database import get_db
from routers import auth, claims


@asynccontextmanager
async def lifespan(app: FastAPI):
    client = genai.Client(api_key=settings.GEMINI_API_KEY.get_secret_value())
    yield {"llm": client}


app = FastAPI(title="Claims API", lifespan=lifespan)

app.include_router(auth.router)
app.include_router(claims.router)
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
