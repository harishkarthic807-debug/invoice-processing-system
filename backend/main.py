
import os
import uuid
import shutil

from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from starlette.concurrency import run_in_threadpool
from invoice_schema import FinanceSubmissionRequest, FinanceSubmissionResponse
from ocr_service import extract_text
from invoice_extraction import extract_invoice_fields
from invoice_validation import validate_invoice

app = FastAPI(
    title="Invoice Processing API",
    description="OCR and LLM-based invoice processing system",
    version="1.0.0"
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:5174",
        "http://127.0.0.1:5174"
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

UPLOAD_DIR = "uploads"
os.makedirs(UPLOAD_DIR, exist_ok=True)
ALLOWED_EXTENSIONS = {".png", ".jpg", ".jpeg"}


@app.get("/")
def home():
    return {
        "message": "Invoice Processing API is running!"
    }


@app.get("/health")
def health():
    return {
        "status": "healthy"
    }


@app.post("/api/invoice/upload")
async def upload_invoice(file: UploadFile = File(...)):

    extension = os.path.splitext(file.filename or "")[1].lower()

    if extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail="Only PNG and JPG files are supported currently."
        )

    file_path = os.path.join(
        UPLOAD_DIR,
        f"{uuid.uuid4()}{extension}"
    )

    try:
        with open(file_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)

        # PaddleOCR and the Ollama request are synchronous and can take a while.
        # Keep them off the event loop so health and other requests stay responsive.
        extracted_data = await run_in_threadpool(extract_text, file_path)
        structured_invoice = await run_in_threadpool(
            extract_invoice_fields, extracted_data
        )
        validation_result = validate_invoice(structured_invoice)

        return {
            "message": "Invoice processed successfully",
            "filename": file.filename,
            "extracted_text": extracted_data,
            "structured_invoice": structured_invoice,
            "validation": validation_result,
        }

    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"OCR processing failed: {str(error)}"
        )

    finally:
        await file.close()

@app.post(
    "/api/invoice/submit",
    response_model=FinanceSubmissionResponse
)
async def submit_invoice(invoice: FinanceSubmissionRequest):

    invoice_data = invoice.model_dump()

    validation_result = validate_invoice(invoice_data)

    if not validation_result["is_valid"]:
        raise HTTPException(
            status_code=400,
            detail={
                "message": "Invoice validation failed",
                "issues": validation_result["issues"]
            }
        )

    submission_id = f"FIN-{uuid.uuid4().hex[:8].upper()}"

    return FinanceSubmissionResponse(
        submission_id=submission_id,
        status="submitted",
        message="Invoice successfully submitted to the finance system",
        invoice_number=invoice.invoice_number
    )
