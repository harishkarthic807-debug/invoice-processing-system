
from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator
from invoice_validation import validate_financial_integrity


class InvoiceData(BaseModel):
    """Permissive extraction model: OCR may not find every invoice field."""

    invoice_number: Optional[str] = None
    invoice_date: Optional[str] = None

    vendor_name: Optional[str] = None
    vendor_gstin: Optional[str] = None
    customer_name: Optional[str] = None

    subtotal: Optional[float] = None
    taxable_amount: Optional[float] = None
    cgst: Optional[float] = None
    sgst: Optional[float] = None
    igst: Optional[float] = None

    total_amount: Optional[float] = None
    discount: Optional[float] = None
    additional_charges: Optional[float] = None
    freight: Optional[float] = None
    tax_rate: Optional[float] = None
    tax_rate_type: Optional[Literal["combined", "individual"]] = None
    line_items: list[dict[str, Any]] = Field(default_factory=list)


class FinanceSubmissionRequest(BaseModel):
    """Invoice fields required when sending a corrected invoice to finance."""

    invoice_number: str
    invoice_date: str
    vendor_name: str
    vendor_gstin: Optional[str] = None
    customer_name: str
    subtotal: Optional[float] = None
    cgst: Optional[float] = None
    sgst: Optional[float] = None
    igst: Optional[float] = None
    total_amount: float
    taxable_amount: Optional[float] = None
    discount: Optional[float] = None
    additional_charges: Optional[float] = None
    freight: Optional[float] = None
    tax_rate: Optional[float] = None
    tax_rate_type: Optional[Literal["combined", "individual"]] = None
    line_items: list[dict[str, Any]] = Field(default_factory=list)


class FinanceSubmissionResponse(BaseModel):
    submission_id: str
    status: str
    message: str
    invoice_number: Optional[str] = None


class DuplicateMatchEvidence(BaseModel):
    invoice_id: int
    invoice_number: Optional[str] = None
    vendor_name: Optional[str] = None
    vendor_gstin: Optional[str] = None
    classification: Literal["confirmed_duplicate", "possible_duplicate"]
    evidence: list[str] = Field(default_factory=list)
    submission_status: Literal["not_submitted", "submitted"]
    submission_in_progress: bool = False


class DuplicateCheckResponse(BaseModel):
    classification: Literal["no_duplicate", "possible_duplicate", "confirmed_duplicate"]
    matches: list[DuplicateMatchEvidence] = Field(default_factory=list)
    message: str


class DuplicateReviewRequest(BaseModel):
    decision: Literal["not_duplicate"]
    reason: str = Field(min_length=5, max_length=500)


class DocumentReviewAcknowledgement(BaseModel):
    page_count: int = Field(ge=1, le=20)
    pages_reviewed: list[int] = Field(min_length=1, max_length=20)
    warning_count: int = Field(ge=0, le=50)
    conflict_fields: list[str] = Field(default_factory=list, max_length=10)
    primary_copy_group_id: Optional[str] = Field(default=None, max_length=80)


class InvoiceRecordCreate(InvoiceData):
    source_filename: Optional[str] = None


class InvoiceRecordUpdate(InvoiceData):
    pass


class InvoiceRecordResponse(InvoiceData):
    model_config = ConfigDict(from_attributes=True)

    id: int
    source_filename: Optional[str] = None
    document_available: bool = False
    document_content_type: Optional[str] = None
    document_size_bytes: Optional[int] = None
    validation_status: Literal["valid", "needs_review"]
    validation_issues: list[str] = Field(default_factory=list)
    financial_integrity: dict[str, Any] = Field(default_factory=dict)
    submission_status: Literal["not_submitted", "submitted"]
    submission_id: Optional[str] = None
    submission_message: Optional[str] = None
    submission_in_progress: bool = False
    duplicate_status: Literal["no_duplicate", "possible_duplicate", "confirmed_duplicate"]
    duplicate_matches: list[DuplicateMatchEvidence] = Field(default_factory=list)
    duplicate_of_invoice_id: Optional[int] = None
    duplicate_review_decision: Optional[Literal["not_duplicate"]] = None
    duplicate_reviewed_candidate_ids: list[int] = Field(default_factory=list)
    duplicate_review_reason: Optional[str] = None
    created_at: datetime
    archived_at: Optional[datetime] = None
    updated_at: datetime

    @model_validator(mode="after")
    def provide_financial_integrity(self):
        if not self.financial_integrity:
            invoice_data = {
                field: getattr(self, field)
                for field in InvoiceData.model_fields
            }
            self.financial_integrity = validate_financial_integrity(invoice_data)
        return self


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
    duplicate_alerts: int


class InvoiceAuditEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    invoice_id: int
    event_type: str
    timestamp: datetime
    description: str
    details: dict[str, Any] = Field(default_factory=dict)
