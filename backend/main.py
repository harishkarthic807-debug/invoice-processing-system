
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
from audit import add_audit_event, changed_field_values
from database import get_db, init_db
from invoice_duplicate_detection import (
    detect_duplicate_candidates,
    duplicate_review_matches_current,
    normalized_identity_fields,
)
from invoice_schema import (
    FinanceSubmissionRequest,
    FinanceSubmissionResponse,
    DuplicateCheckResponse,
    DuplicateReviewRequest,
    InvoiceAuditEventResponse,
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
from models import InvoiceAuditEvent, InvoiceRecord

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
async def upload_invoice(file: UploadFile = File(...), db: Session = Depends(get_db)):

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
        duplicate_check = detect_duplicate_candidates(db, structured_invoice)

        return {
            "message": "Invoice processed successfully",
            "filename": file.filename,
            "extracted_text": extracted_data,
            "structured_invoice": structured_invoice,
            "validation": validation_result,
            "duplicate_check": duplicate_check,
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


def apply_normalized_identity(record: InvoiceRecord, invoice_data: dict) -> None:
    for field, value in normalized_identity_fields(invoice_data).items():
        setattr(record, field, value)


def apply_duplicate_check(record: InvoiceRecord, duplicate_check: dict) -> None:
    previous_matches = record.duplicate_matches or []
    previous_match_ids = sorted(item.get("invoice_id") for item in previous_matches)
    current_match_ids = sorted(item["invoice_id"] for item in duplicate_check["matches"])
    review_is_current = (
        duplicate_review_matches_current(record, duplicate_check)
        and previous_match_ids == current_match_ids
    )

    record.duplicate_status = duplicate_check["classification"]
    record.duplicate_matches = duplicate_check["matches"]
    record.duplicate_of_invoice_id = (
        duplicate_check["matches"][0]["invoice_id"] if duplicate_check["matches"] else None
    )
    if not review_is_current:
        record.duplicate_review_decision = None
        record.duplicate_reviewed_candidate_ids = []
        record.duplicate_review_reason = None
        record.duplicate_reviewed_at = None


def add_duplicate_audit_event(db: Session, record: InvoiceRecord, duplicate_check: dict) -> None:
    add_audit_event(
        db,
        record,
        "duplicate_detected",
        duplicate_check["message"],
        {
            "classification": duplicate_check["classification"],
            "matches": duplicate_check["matches"],
        },
    )


def add_validation_audit_event(db: Session, record: InvoiceRecord) -> None:
    add_audit_event(
        db,
        record,
        "validation_completed",
        f"Invoice validation completed: {record.validation_status.replace('_', ' ')}.",
        {"status": record.validation_status, "issues": record.validation_issues or []},
    )


def create_invoice_record_and_events(
    db: Session,
    values: dict,
    source_filename: str | None = None,
    idempotency_key: str | None = None,
) -> InvoiceRecord:
    record = InvoiceRecord(
        **values,
        source_filename=os.path.basename(source_filename) if source_filename else None,
        idempotency_key=idempotency_key,
    )
    apply_normalized_identity(record, values)
    apply_validation(record, values)
    db.add(record)
    db.flush()
    add_audit_event(
        db,
        record,
        "invoice_created",
        "Invoice record created.",
        {"invoice_number": record.invoice_number, "source_filename": record.source_filename},
    )
    add_validation_audit_event(db, record)
    duplicate_check = detect_duplicate_candidates(db, values, exclude_invoice_id=record.id)
    apply_duplicate_check(record, duplicate_check)
    add_duplicate_audit_event(db, record, duplicate_check)
    return record


def begin_immediate_transaction(db: Session) -> None:
    """Serialize SQLite finance claims before the remote/mock call starts."""
    db.rollback()
    connection = db.connection()
    if connection.dialect.name == "sqlite":
        connection.exec_driver_sql("BEGIN IMMEDIATE")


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
    begin_immediate_transaction(db)
    if idempotency_key:
        existing = db.query(InvoiceRecord).filter(
            InvoiceRecord.idempotency_key == idempotency_key
        ).first()
        if existing is not None:
            return existing

    values = invoice.model_dump(exclude={"source_filename"})
    record = create_invoice_record_and_events(
        db,
        values,
        source_filename=invoice.source_filename,
        idempotency_key=idempotency_key,
    )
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


@app.get(
    "/api/invoices/{invoice_id}/audit",
    response_model=list[InvoiceAuditEventResponse],
    tags=["Invoice audit"],
    summary="Get the chronological invoice activity timeline",
)
def get_invoice_audit(invoice_id: int, db: Session = Depends(get_db)):
    if db.get(InvoiceRecord, invoice_id) is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return (
        db.query(InvoiceAuditEvent)
        .filter(InvoiceAuditEvent.invoice_id == invoice_id)
        .order_by(InvoiceAuditEvent.timestamp.asc(), InvoiceAuditEvent.id.asc())
        .all()
    )


@app.post(
    "/api/invoices/{invoice_id}/duplicate-review",
    response_model=InvoiceRecordResponse,
    tags=["Invoice history"],
    summary="Record that possible matches were reviewed as distinct invoices",
)
def review_possible_duplicate(
    invoice_id: int,
    review: DuplicateReviewRequest,
    db: Session = Depends(get_db),
):
    begin_immediate_transaction(db)
    record = db.get(InvoiceRecord, invoice_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    if record.duplicate_status != "possible_duplicate":
        raise HTTPException(status_code=409, detail="Only possible duplicates can be reviewed as distinct")
    if not review.reason.strip():
        raise HTTPException(status_code=422, detail="A review reason is required")

    duplicate_check = detect_duplicate_candidates(
        db, record_invoice_data(record), exclude_invoice_id=record.id
    )
    apply_duplicate_check(record, duplicate_check)
    if duplicate_check["classification"] != "possible_duplicate":
        add_duplicate_audit_event(db, record, duplicate_check)
        commit_or_rollback(db, "Duplicate status could not be refreshed")
        raise HTTPException(status_code=409, detail="Duplicate candidates changed; refresh and review again")

    candidate_ids = sorted(match["invoice_id"] for match in duplicate_check["matches"])
    record.duplicate_review_decision = "not_duplicate"
    record.duplicate_reviewed_candidate_ids = candidate_ids
    record.duplicate_review_reason = review.reason.strip()
    record.duplicate_reviewed_at = datetime.now(timezone.utc)
    add_audit_event(
        db,
        record,
        "duplicate_reviewed",
        "Possible duplicate matches were reviewed and marked as distinct invoices.",
        {
            "decision": "not_duplicate",
            "candidate_invoice_ids": candidate_ids,
            "reason": record.duplicate_review_reason,
        },
    )
    commit_or_rollback(db, "Duplicate review could not be saved")
    db.refresh(record)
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
    begin_immediate_transaction(db)
    record = db.get(InvoiceRecord, invoice_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    if record.submission_status == "submitted":
        raise HTTPException(status_code=409, detail="Submitted invoices are read-only")
    if record.submission_in_progress:
        raise HTTPException(status_code=409, detail="Invoice cannot be edited while a finance submission is in progress")

    values = record_invoice_data(record)
    updates = invoice.model_dump(exclude_unset=True)
    changed_fields = changed_field_values(values, updates)
    for field, value in updates.items():
        setattr(record, field, value)
        values[field] = value
    apply_normalized_identity(record, values)
    apply_validation(record, values)
    duplicate_check = detect_duplicate_candidates(db, values, exclude_invoice_id=record.id)
    apply_duplicate_check(record, duplicate_check)
    record.updated_at = datetime.now(timezone.utc)
    if changed_fields:
        add_audit_event(
            db,
            record,
            "invoice_updated",
            "Invoice fields were updated.",
            {"changed_fields": changed_fields},
        )
    add_validation_audit_event(db, record)
    add_duplicate_audit_event(db, record, duplicate_check)
    commit_or_rollback(db, "Invoice changes could not be saved to the database")
    db.refresh(record)
    return record

def find_or_create_submission_invoice(db: Session, invoice_data: dict) -> InvoiceRecord:
    begin_immediate_transaction(db)
    invoice_number = normalized_identity_fields(invoice_data)["invoice_number_normalized"]
    candidates = []
    if invoice_number:
        candidates = (
            db.query(InvoiceRecord)
            .filter(InvoiceRecord.invoice_number_normalized == invoice_number)
            .order_by(InvoiceRecord.id.asc())
            .all()
        )
    matching = [candidate for candidate in candidates if request_matches_saved_invoice(invoice_data, candidate)]
    if matching:
        record = matching[0]
    else:
        record = create_invoice_record_and_events(db, invoice_data)
    commit_or_rollback(db, "Invoice could not be associated with the finance submission")
    return record


def perform_finance_submission(invoice_data: dict) -> FinanceSubmissionResponse:
    """Mock finance request; replace this call without changing the API contract."""
    return FinanceSubmissionResponse(
        submission_id=f"FIN-{uuid.uuid4().hex[:8].upper()}",
        status="submitted",
        message="Invoice successfully submitted to the finance system",
        invoice_number=invoice_data.get("invoice_number"),
    )


def save_finance_failure(
    db: Session,
    invoice_id: int,
    attempt_id: str,
    reason: str,
    response_status: int | None = None,
) -> None:
    begin_immediate_transaction(db)
    record = db.get(InvoiceRecord, invoice_id)
    if record is None:
        raise HTTPException(status_code=500, detail="Invoice disappeared during finance submission")
    record.submission_in_progress = False
    record.submission_started_at = None
    add_audit_event(
        db,
        record,
        "finance_submission_failed",
        f"Finance submission failed: {reason}",
        {"attempt_id": attempt_id, "reason": reason, "response_status": response_status},
    )
    commit_or_rollback(db, "Finance failure could not be recorded")


@app.post(
    "/api/invoice/submit",
    response_model=FinanceSubmissionResponse,
)
def submit_invoice(
    invoice: FinanceSubmissionRequest,
    invoice_id: int | None = Header(default=None, alias="X-Invoice-ID"),
    db: Session = Depends(get_db),
):
    invoice_data = invoice.model_dump()
    if invoice_id is None:
        # Keep the legacy request body working while ensuring every attempt is auditable.
        record = find_or_create_submission_invoice(db, invoice_data)
    else:
        record = db.get(InvoiceRecord, invoice_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Invoice not found")
        if not request_matches_saved_invoice(invoice_data, record):
            attempt_id = uuid.uuid4().hex
            add_audit_event(
                db,
                record,
                "finance_submission_attempted",
                "Finance submission request did not match the saved invoice.",
                {"attempt_id": attempt_id, "sent_to_finance": False},
            )
            add_audit_event(
                db,
                record,
                "finance_submission_failed",
                "Finance submission blocked because the request contains unsaved changes.",
                {"attempt_id": attempt_id, "reason": "unsaved_changes"},
            )
            commit_or_rollback(db, "Finance submission failure could not be recorded")
            raise HTTPException(
                status_code=409,
                detail="Invoice has unsaved changes. Save it before submitting to finance.",
            )
        invoice_data = record_invoice_data(record)

    attempt_id = uuid.uuid4().hex
    block_status = None
    block_reason = None
    try:
        begin_immediate_transaction(db)
        record = db.get(InvoiceRecord, record.id)
        duplicate_check = detect_duplicate_candidates(
            db, record_invoice_data(record), exclude_invoice_id=record.id
        )
        apply_duplicate_check(record, duplicate_check)
        add_duplicate_audit_event(db, record, duplicate_check)
        apply_validation(record, record_invoice_data(record))
        add_validation_audit_event(db, record)
        add_audit_event(
            db,
            record,
            "finance_submission_attempted",
            "Finance submission was requested.",
            {
                "attempt_id": attempt_id,
                "duplicate_classification": duplicate_check["classification"],
            },
        )

        validation_result = validate_invoice(record_invoice_data(record))
        if record.submission_status == "submitted":
            block_status, block_reason = 409, "Invoice has already been submitted"
        elif record.submission_in_progress:
            block_status, block_reason = 409, "A finance submission is already in progress for this invoice"
        elif not request_matches_saved_invoice(invoice.model_dump(), record):
            block_status, block_reason = 409, "Invoice changed during submission preparation; save and retry"
        elif not validation_result["is_valid"]:
            block_status = 400
            block_reason = "Invoice validation failed: " + "; ".join(validation_result["issues"])
        elif duplicate_check["classification"] == "confirmed_duplicate":
            block_status, block_reason = 409, "Confirmed duplicate invoices cannot be submitted"
        elif (
            duplicate_check["classification"] == "possible_duplicate"
            and not duplicate_review_matches_current(record, duplicate_check)
        ):
            block_status, block_reason = 409, "Review possible duplicate matches before finance submission"

        if block_reason:
            add_audit_event(
                db,
                record,
                "finance_submission_failed",
                f"Finance submission was blocked: {block_reason}.",
                {
                    "attempt_id": attempt_id,
                    "reason": block_reason,
                    "duplicate_classification": duplicate_check["classification"],
                    "sent_to_finance": False,
                },
            )
        else:
            record.submission_in_progress = True
            record.submission_started_at = datetime.now(timezone.utc)
            invoice_data = record_invoice_data(record)
        commit_or_rollback(db, "Finance submission attempt could not be recorded")
    except SQLAlchemyError as error:
        db.rollback()
        raise HTTPException(status_code=500, detail="Finance submission could not be started") from error

    if block_reason:
        if block_status == 400:
            raise HTTPException(
                status_code=block_status,
                detail={"message": "Invoice validation failed", "issues": validation_result["issues"]},
            )
        raise HTTPException(status_code=block_status, detail=block_reason)

    try:
        finance_response = perform_finance_submission(invoice_data)
        if finance_response.status != "submitted":
            raise RuntimeError(finance_response.message or "Finance service did not confirm submission")
    except Exception as error:
        reason = str(error) or "Finance service request failed"
        save_finance_failure(db, record.id, attempt_id, reason, response_status=502)
        raise HTTPException(status_code=502, detail="Finance submission failed") from error

    begin_immediate_transaction(db)
    record = db.get(InvoiceRecord, record.id)
    record.submission_in_progress = False
    record.submission_started_at = None
    record.submission_status = "submitted"
    record.submission_id = finance_response.submission_id
    record.submission_message = finance_response.message
    record.updated_at = datetime.now(timezone.utc)
    add_audit_event(
        db,
        record,
        "finance_submission_succeeded",
        "Invoice was submitted successfully to finance.",
        {"attempt_id": attempt_id, "submission_id": finance_response.submission_id},
    )
    commit_or_rollback(db, "Finance accepted the invoice, but the result could not be saved")
    return FinanceSubmissionResponse(
        submission_id=finance_response.submission_id,
        status=finance_response.status,
        message=finance_response.message,
        invoice_number=invoice.invoice_number,
    )
