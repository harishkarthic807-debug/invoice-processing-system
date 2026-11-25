
import os
import uuid
import shutil

from fastapi import FastAPI, UploadFile, File, HTTPException
from ocr_service import extract_text
from invoice_extraction import extract_invoice_fields
from invoice_validation import validate_invoice

app = FastAPI(
    title="Invoice Processing API",
    description="OCR and LLM-based invoice processing system",
    version="1.0.0"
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

        extracted_data = extract_text(file_path)
        structured_invoice = extract_invoice_fields(extracted_data)
        validation_result = validate_invoice(structured_invoice)

        return {
    "message": "Invoice processed successfully",
    "filename": file.filename,
    "extracted_text": extracted_data,
    "structured_invoice": structured_invoice,
    "validation": validation_result
}

    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"OCR processing failed: {str(error)}"
        )

    finally:
        await file.close()
