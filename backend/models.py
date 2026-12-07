from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
)

from database import Base


def utc_now():
    return datetime.now(timezone.utc)


class InvoiceRecord(Base):
    __tablename__ = "invoices"
    __table_args__ = (
        Index("uq_invoices_document_storage_key", "document_storage_key", unique=True),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    idempotency_key = Column(String(128), nullable=True, unique=True)
    source_filename = Column(String(255), nullable=True)
    document_storage_backend = Column(String(16), nullable=True)
    document_storage_key = Column(String(512), nullable=True)
    document_content_type = Column(String(80), nullable=True)
    document_size_bytes = Column(Integer, nullable=True)

    invoice_number = Column(String(255), nullable=True, index=True)
    invoice_number_normalized = Column(String(255), nullable=True, index=True)
    invoice_number_compact = Column(String(255), nullable=True, index=True)
    invoice_date = Column(String(10), nullable=True)
    vendor_name = Column(String(255), nullable=True, index=True)
    vendor_name_normalized = Column(String(255), nullable=True, index=True)
    vendor_gstin = Column(String(32), nullable=True)
    vendor_gstin_normalized = Column(String(32), nullable=True, index=True)
    customer_name = Column(String(255), nullable=True)

    subtotal = Column(Numeric(14, 2), nullable=True)
    taxable_amount = Column(Numeric(14, 2), nullable=True)
    cgst = Column(Numeric(14, 2), nullable=True)
    sgst = Column(Numeric(14, 2), nullable=True)
    igst = Column(Numeric(14, 2), nullable=True)
    total_amount = Column(Numeric(14, 2), nullable=True)
    discount = Column(Numeric(14, 2), nullable=True)
    additional_charges = Column(Numeric(14, 2), nullable=True)
    freight = Column(Numeric(14, 2), nullable=True)
    tax_rate = Column(Numeric(7, 3), nullable=True)
    tax_rate_type = Column(String(16), nullable=True)
    line_items = Column(JSON, nullable=False, default=list)

    validation_status = Column(String(20), nullable=False, default="needs_review", index=True)
    validation_issues = Column(JSON, nullable=False, default=list)
    financial_integrity = Column(JSON, nullable=False, default=dict)
    submission_status = Column(String(20), nullable=False, default="not_submitted", index=True)
    submission_id = Column(String(32), nullable=True, unique=True)
    submission_message = Column(String(255), nullable=True)
    submission_in_progress = Column(Boolean, nullable=False, default=False)
    submission_started_at = Column(DateTime(timezone=True), nullable=True)

    duplicate_status = Column(String(32), nullable=False, default="no_duplicate", index=True)
    duplicate_matches = Column(JSON, nullable=False, default=list)
    duplicate_of_invoice_id = Column(Integer, ForeignKey("invoices.id", ondelete="SET NULL"), nullable=True)
    duplicate_review_decision = Column(String(32), nullable=True)
    duplicate_reviewed_candidate_ids = Column(JSON, nullable=False, default=list)
    duplicate_review_reason = Column(String(500), nullable=True)
    duplicate_reviewed_at = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, index=True)
    archived_at = Column(DateTime(timezone=True), nullable=True, index=True)
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
    )

    @property
    def document_available(self) -> bool:
        return self.document_storage_key is not None


class InvoiceAuditEvent(Base):
    __tablename__ = "invoice_audit_events"
    __table_args__ = (Index("ix_invoice_audit_invoice_timestamp", "invoice_id", "timestamp", "id"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    invoice_id = Column(Integer, ForeignKey("invoices.id", ondelete="RESTRICT"), nullable=False, index=True)
    event_type = Column(String(64), nullable=False, index=True)
    timestamp = Column(DateTime(timezone=True), nullable=False, default=utc_now, index=True)
    description = Column(String(500), nullable=False)
    details = Column(JSON, nullable=False, default=dict)
