import asyncio
import io
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from google import genai
from google.genai import types
from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.orm import Session

from auth import get_current_user
from database import get_db
from models import Claim, User
from schemas import ClaimCreate, ClaimResponse

router = APIRouter(prefix="/claims", tags=["Claims"])


def get_genai_client(request: Request) -> genai.Client:
    return request.state.llm


def _check_pdf_pages(file_bytes: bytes) -> int:
    return len(PdfReader(io.BytesIO(file_bytes)).pages)


@router.post("/upload", response_model=ClaimResponse, status_code=status.HTTP_201_CREATED)
async def upload_claim_receipt(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    client: genai.Client = Depends(get_genai_client),
):
    allowed_types = {"application/pdf", "image/jpeg", "image/png"}
    if file.content_type not in allowed_types:
        raise HTTPException(status_code=400, detail="Only PDF, JPEG, or PNG files allowed")

    file_bytes = await file.read()
    if len(file_bytes) > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File too large (max 10MB)")

    magic_headers = (b"%PDF", b"\x89PNG", b"\xff\xd8\xff")
    if not file_bytes.startswith(magic_headers):
        raise HTTPException(status_code=415, detail="Invalid file signature")

    if file.content_type == "application/pdf":
        page_count = await run_in_threadpool(_check_pdf_pages, file_bytes)
        if page_count > 10:
            raise HTTPException(status_code=400, detail="PDF too long (max 10 pages)")

    try:
        async with asyncio.timeout(30):
            response = await client.aio.models.generate_content(
                model="gemini-2.5-flash",
                contents=[
                    types.Part.from_bytes(data=file_bytes, mime_type=file.content_type),
                    "Extract the expense claim details (title, amount, category, expense_date) from this receipt.",
                ],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=ClaimCreate,
                ),
            )
    except TimeoutError:
        raise HTTPException(status_code=504, detail="AI extraction timed out")

    extracted = ClaimCreate.model_validate_json(response.text)
    new_claim = Claim(**extracted.model_dump(), user_id=current_user.id)
    db.add(new_claim)
    db.commit()
    db.refresh(new_claim)
    return new_claim


@router.get("", response_model=list[ClaimResponse])
def get_claims(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return db.scalars(select(Claim).where(Claim.user_id == current_user.id)).all()


@router.post("", response_model=ClaimResponse, status_code=status.HTTP_201_CREATED)
def create_claim(
    claim: ClaimCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    new_claim = Claim(**claim.model_dump(), user_id=current_user.id)
    db.add(new_claim)
    db.commit()
    db.refresh(new_claim)
    return new_claim


@router.get("/{claim_id}", response_model=ClaimResponse)
def get_claim(
    claim_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    claim = db.get(Claim, claim_id)
    if not claim or claim.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Claim not found")
    return claim


@router.delete("/{claim_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_claim(
    claim_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    claim = db.get(Claim, claim_id)
    if not claim or claim.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Claim not found")
    db.delete(claim)
    db.commit()
