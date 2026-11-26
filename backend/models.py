from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Integer, JSON, Numeric, String

from database import Base


def utc_now():
    return datetime.now(timezone.utc)


class InvoiceRecord(Base):
    __tablename__ = "invoices"

    id = Column(Integer, primary_key=True, autoincrement=True)
    idempotency_key = Column(String(128), nullable=True, unique=True)
    source_filename = Column(String(255), nullable=True)

    invoice_number = Column(String(255), nullable=True, index=True)
    invoice_date = Column(String(10), nullable=True)
    vendor_name = Column(String(255), nullable=True, index=True)
    vendor_gstin = Column(String(32), nullable=True)
    customer_name = Column(String(255), nullable=True)

    subtotal = Column(Numeric(14, 2), nullable=True)
    cgst = Column(Numeric(14, 2), nullable=True)
    sgst = Column(Numeric(14, 2), nullable=True)
    igst = Column(Numeric(14, 2), nullable=True)
    total_amount = Column(Numeric(14, 2), nullable=True)

    validation_status = Column(String(20), nullable=False, default="needs_review", index=True)
    validation_issues = Column(JSON, nullable=False, default=list)
    submission_status = Column(String(20), nullable=False, default="not_submitted", index=True)
    submission_id = Column(String(32), nullable=True, unique=True)
    submission_message = Column(String(255), nullable=True)

    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, index=True)
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
    )
