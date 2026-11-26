import math
import re
from datetime import date
from decimal import Decimal


REQUIRED_FIELDS = (
    "invoice_number",
    "invoice_date",
    "vendor_name",
    "customer_name",
    "subtotal",
    "cgst",
    "sgst",
    "total_amount",
)
AMOUNT_FIELDS = ("subtotal", "cgst", "sgst", "igst", "total_amount")
GSTIN_PATTERN = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")


def validate_invoice(invoice):
    """Validate an extracted or corrected invoice using deterministic rules."""

    issues = []

    for field in REQUIRED_FIELDS:
        value = invoice.get(field)
        if value is None or (isinstance(value, str) and not value.strip()):
            issues.append(f"Missing required field: {field}")

    invoice_date = invoice.get("invoice_date")
    if invoice_date is not None and str(invoice_date).strip():
        try:
            parsed_date = date.fromisoformat(invoice_date)
            if parsed_date.isoformat() != invoice_date:
                raise ValueError("date must use YYYY-MM-DD format")
        except (ValueError, TypeError):
            issues.append("Invoice date must be a valid date in YYYY-MM-DD format")

    gstin = invoice.get("vendor_gstin")
    if gstin is not None and str(gstin).strip():
        if not GSTIN_PATTERN.fullmatch(str(gstin).strip().upper()):
            issues.append("Vendor GSTIN format is invalid")

    valid_amounts = {}
    for field in AMOUNT_FIELDS:
        value = invoice.get(field)
        if value is None:
            if field in REQUIRED_FIELDS:
                continue
            valid_amounts[field] = 0.0
            continue

        if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
            issues.append(f"{field} must be a number")
        elif not math.isfinite(float(value)):
            issues.append(f"{field} must be a finite number")
        elif value < 0:
            issues.append(f"{field} cannot be negative")
        else:
            valid_amounts[field] = float(value)

    required_amounts_are_valid = all(
        field in valid_amounts for field in ("subtotal", "cgst", "sgst", "total_amount")
    )
    if required_amounts_are_valid and "igst" in valid_amounts:
        expected_total = (
            valid_amounts["subtotal"]
            + valid_amounts["cgst"]
            + valid_amounts["sgst"]
            + valid_amounts["igst"]
        )
        if abs(expected_total - valid_amounts["total_amount"]) > 0.01:
            issues.append("Invoice total does not match subtotal and taxes")

    return {"is_valid": not issues, "issues": issues}
