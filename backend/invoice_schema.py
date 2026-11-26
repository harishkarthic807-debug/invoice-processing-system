
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class InvoiceData(BaseModel):
    """Permissive extraction model: OCR may not find every invoice field."""

    invoice_number: Optional[str] = None
    invoice_date: Optional[str] = None

    vendor_name: Optional[str] = None
    vendor_gstin: Optional[str] = None
    customer_name: Optional[str] = None

    subtotal: Optional[float] = None
    cgst: Optional[float] = None
    sgst: Optional[float] = None
    igst: Optional[float] = None

    total_amount: Optional[float] = None


class FinanceSubmissionRequest(BaseModel):
    """Invoice fields required when sending a corrected invoice to finance."""

    invoice_number: str
    invoice_date: str
    vendor_name: str
    vendor_gstin: Optional[str] = None
    customer_name: str
    subtotal: float
    cgst: float
    sgst: float
    igst: Optional[float] = None
    total_amount: float


class FinanceSubmissionResponse(BaseModel):
    submission_id: str
    status: str
    message: str
    invoice_number: Optional[str] = None


class InvoiceRecordCreate(InvoiceData):
    source_filename: Optional[str] = None


class InvoiceRecordUpdate(InvoiceData):
    pass


class InvoiceRecordResponse(InvoiceData):
    model_config = ConfigDict(from_attributes=True)

    id: int
    source_filename: Optional[str] = None
    validation_status: Literal["valid", "needs_review"]
    validation_issues: list[str] = Field(default_factory=list)
    submission_status: Literal["not_submitted", "submitted"]
    submission_id: Optional[str] = None
    submission_message: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class InvoiceListResponse(BaseModel):
    items: list[InvoiceRecordResponse]
    total: int
    limit: int
    offset: int


class InvoiceStatsResponse(BaseModel):
    total_invoices: int
    pending_review: int
    validated: int
    submitted: int
