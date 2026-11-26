
import os
import uuid
import shutil
from decimal import Decimal, InvalidOperation
from typing import Literal
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from database import get_db, init_db
from invoice_schema import (
    FinanceSubmissionRequest,
    FinanceSubmissionResponse,
    InvoiceData,
    InvoiceListResponse,
    InvoiceRecordCreate,
    InvoiceRecordResponse,
    InvoiceRecordUpdate,
    InvoiceStatsResponse,
)
from ocr_service import extract_text
from invoice_extraction import extract_invoice_fields
from invoice_validation import validate_invoice
from models import InvoiceRecord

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


@app.on_event("startup")
def initialize_database():
    init_db()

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


def apply_validation(record: InvoiceRecord, invoice_data: dict) -> None:
    result = validate_invoice(invoice_data)
    record.validation_status = "valid" if result["is_valid"] else "needs_review"
    record.validation_issues = result["issues"]


def commit_or_rollback(db: Session, message: str) -> None:
    try:
        db.commit()
    except SQLAlchemyError as error:
        db.rollback()
        raise HTTPException(status_code=500, detail=message) from error


def record_invoice_data(record: InvoiceRecord) -> dict:
    return {
        field: getattr(record, field)
        for field in InvoiceData.model_fields
    }


def request_matches_saved_invoice(request_data: dict, record: InvoiceRecord) -> bool:
    string_fields = (
        "invoice_number", "invoice_date", "vendor_name", "vendor_gstin", "customer_name"
    )
    for field in string_fields:
        request_value = request_data.get(field)
        saved_value = getattr(record, field)
        normalized_request = request_value.strip() if isinstance(request_value, str) else request_value
        normalized_saved = saved_value.strip() if isinstance(saved_value, str) else saved_value
        if normalized_request != normalized_saved:
            return False

    for field in ("subtotal", "cgst", "sgst", "igst", "total_amount"):
        request_value = request_data.get(field)
        saved_value = getattr(record, field)
        try:
            if request_value is None or saved_value is None:
                if request_value is not None or saved_value is not None:
                    return False
            elif Decimal(str(request_value)).quantize(Decimal("0.01")) != Decimal(
                str(saved_value)
            ).quantize(Decimal("0.01")):
                return False
        except (InvalidOperation, ValueError):
            return False
    return True


@app.post(
    "/api/invoices",
    response_model=InvoiceRecordResponse,
    status_code=201,
    tags=["Invoice history"],
    summary="Create a persistent invoice record",
)
def create_invoice_record(
    invoice: InvoiceRecordCreate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
    db: Session = Depends(get_db),
):
    if idempotency_key:
        existing = db.query(InvoiceRecord).filter(
            InvoiceRecord.idempotency_key == idempotency_key
        ).first()
        if existing is not None:
            return existing

    values = invoice.model_dump(exclude={"source_filename"})
    filename = os.path.basename(invoice.source_filename) if invoice.source_filename else None
    record = InvoiceRecord(
        **values,
        source_filename=filename,
        idempotency_key=idempotency_key,
    )
    apply_validation(record, values)
    db.add(record)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        if idempotency_key:
            existing = db.query(InvoiceRecord).filter(
                InvoiceRecord.idempotency_key == idempotency_key
            ).first()
            if existing is not None:
                return existing
        raise HTTPException(status_code=409, detail="Invoice record already exists") from error
    except SQLAlchemyError as error:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Invoice could not be saved to the database",
        ) from error
    db.refresh(record)
    return record


@app.get(
    "/api/invoices/stats",
    response_model=InvoiceStatsResponse,
    tags=["Invoice history"],
    summary="Get invoice dashboard statistics",
)
def get_invoice_stats(db: Session = Depends(get_db)):
    total = db.query(func.count(InvoiceRecord.id)).scalar() or 0
    pending = db.query(func.count(InvoiceRecord.id)).filter(
        InvoiceRecord.validation_status == "needs_review",
        InvoiceRecord.submission_status != "submitted",
    ).scalar() or 0
    validated = db.query(func.count(InvoiceRecord.id)).filter(
        InvoiceRecord.validation_status == "valid"
    ).scalar() or 0
    submitted = db.query(func.count(InvoiceRecord.id)).filter(
        InvoiceRecord.submission_status == "submitted"
    ).scalar() or 0
    return InvoiceStatsResponse(
        total_invoices=total,
        pending_review=pending,
        validated=validated,
        submitted=submitted,
    )


@app.get(
    "/api/invoices",
    response_model=InvoiceListResponse,
    tags=["Invoice history"],
    summary="Search and filter invoice history",
)
def list_invoice_records(
    q: str | None = Query(default=None, description="Search invoice number or vendor"),
    validation_status: Literal["valid", "needs_review"] | None = None,
    submission_status: Literal["not_submitted", "submitted"] | None = None,
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    query = db.query(InvoiceRecord)
    search = q.strip().lower() if q else ""
    if search:
        query = query.filter(or_(
            func.lower(InvoiceRecord.invoice_number).contains(search, autoescape=True),
            func.lower(InvoiceRecord.vendor_name).contains(search, autoescape=True),
        ))
    if validation_status:
        query = query.filter(InvoiceRecord.validation_status == validation_status)
    if submission_status:
        query = query.filter(InvoiceRecord.submission_status == submission_status)

    total = query.count()
    items = (
        query.order_by(InvoiceRecord.created_at.desc(), InvoiceRecord.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return InvoiceListResponse(items=items, total=total, limit=limit, offset=offset)


@app.get(
    "/api/invoices/{invoice_id}",
    response_model=InvoiceRecordResponse,
    tags=["Invoice history"],
    summary="Get invoice details",
)
def get_invoice_record(invoice_id: int, db: Session = Depends(get_db)):
    record = db.get(InvoiceRecord, invoice_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return record


@app.put(
    "/api/invoices/{invoice_id}",
    response_model=InvoiceRecordResponse,
    tags=["Invoice history"],
    summary="Update and revalidate an invoice",
)
def update_invoice_record(
    invoice_id: int,
    invoice: InvoiceRecordUpdate,
    db: Session = Depends(get_db),
):
    record = db.get(InvoiceRecord, invoice_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    if record.submission_status == "submitted":
        raise HTTPException(status_code=409, detail="Submitted invoices are read-only")

    values = record_invoice_data(record)
    updates = invoice.model_dump(exclude_unset=True)
    for field, value in updates.items():
        setattr(record, field, value)
        values[field] = value
    apply_validation(record, values)
    record.updated_at = datetime.now(timezone.utc)
    commit_or_rollback(db, "Invoice changes could not be saved to the database")
    db.refresh(record)
    return record

@app.post(
    "/api/invoice/submit",
    response_model=FinanceSubmissionResponse
)
def submit_invoice(
    invoice: FinanceSubmissionRequest,
    invoice_id: int | None = Header(default=None, alias="X-Invoice-ID"),
    db: Session = Depends(get_db),
):
    invoice_data = invoice.model_dump()

    record = None
    if invoice_id is not None:
        record = db.get(InvoiceRecord, invoice_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Invoice not found")
        if record.submission_status == "submitted":
            raise HTTPException(status_code=409, detail="Invoice has already been submitted")
        if not request_matches_saved_invoice(invoice_data, record):
            raise HTTPException(
                status_code=409,
                detail="Invoice has unsaved changes. Save it before submitting to finance.",
            )
        invoice_data = record_invoice_data(record)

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
    submission_message = "Invoice successfully submitted to the finance system"

    if record is not None:
        record.submission_status = "submitted"
        record.submission_id = submission_id
        record.submission_message = submission_message
        record.updated_at = datetime.now(timezone.utc)
        commit_or_rollback(db, "Submission status could not be saved to the database")

    return FinanceSubmissionResponse(
        submission_id=submission_id,
        status="submitted",
        message=submission_message,
        invoice_number=invoice.invoice_number
    )
