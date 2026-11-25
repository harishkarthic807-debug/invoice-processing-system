
import re
from datetime import date


def validate_invoice(invoice):
    """
    Validate extracted invoice fields using deterministic rules.
    Returns validation status and a list of issues.
    """

    issues = []

    # Required fields
    required_fields = [
        "invoice_number",
        "invoice_date",
        "vendor_name",
        "total_amount"
    ]

    for field in required_fields:
        if not invoice.get(field):
            issues.append(f"Missing required field: {field}")

    # Validate invoice date format
    invoice_date = invoice.get("invoice_date")

    if invoice_date:
        try:
            date.fromisoformat(invoice_date)
        except (ValueError, TypeError):
            issues.append(
                "Invoice date must be in YYYY-MM-DD format"
            )

    # Validate GSTIN format when provided
    gstin = invoice.get("vendor_gstin")

    if gstin:
        gstin_pattern = (
            r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]"
            r"[1-9A-Z]Z[0-9A-Z]$"
        )

        if not re.match(gstin_pattern, gstin):
            issues.append("Vendor GSTIN format is invalid")

    # Validate amounts are non-negative
    amount_fields = [
        "subtotal",
        "cgst",
        "sgst",
        "igst",
        "total_amount"
    ]

    for field in amount_fields:
        value = invoice.get(field)

        if value is not None:
            if not isinstance(value, (int, float)):
                issues.append(
                    f"{field} must be a number"
                )
            elif value < 0:
                issues.append(
                    f"{field} cannot be negative"
                )

    # Check total amount when all components are available
    subtotal = invoice.get("subtotal")
    cgst = invoice.get("cgst")
    sgst = invoice.get("sgst")
    igst = invoice.get("igst")
    total = invoice.get("total_amount")

    if (
        subtotal is not None
        and cgst is not None
        and sgst is not None
        and total is not None
    ):
        expected_total = (
            subtotal
            + cgst
            + sgst
            + (igst or 0)
        )

        if abs(expected_total - total) > 1:
            issues.append(
                "Invoice total does not match subtotal and taxes"
            )

    return {
        "is_valid": len(issues) == 0,
        "issues": issues
    }
