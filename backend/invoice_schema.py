
from pydantic import BaseModel
from typing import Optional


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
