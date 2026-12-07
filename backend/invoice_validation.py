import math
import re
from datetime import date
from decimal import Decimal


CURRENCY_TOLERANCE = Decimal("1.00")


REQUIRED_FIELDS = (
    "invoice_number",
    "invoice_date",
    "vendor_name",
    "customer_name",
    "total_amount",
)
AMOUNT_FIELDS = (
    "subtotal", "taxable_amount", "cgst", "sgst", "igst", "total_amount",
    "discount", "additional_charges", "freight", "tax_rate",
)
GSTIN_PATTERN = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")


def validate_invoice(invoice):
    """Validate an extracted or corrected invoice using deterministic rules."""

    issues = []

    for field in REQUIRED_FIELDS:
        value = invoice.get(field)
        if value is None or (isinstance(value, str) and not value.strip()):
            issues.append(f"Missing required field: {field}")
    if invoice.get("subtotal") in (None, "") and invoice.get("taxable_amount") in (None, ""):
        issues.append("Missing required field: subtotal or taxable_amount")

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

    financial_result = validate_financial_integrity(invoice)
    for check in financial_result["checks"]:
        if check["status"] == "FAIL":
            issues.append(f"Financial check failed — {check['check_name']}: {check['explanation']}")

    return {"is_valid": not issues, "issues": issues}


def validate_financial_integrity(invoice, tolerance=CURRENCY_TOLERANCE):
    """Validate arithmetic while keeping uncertain invoice semantics visible."""
    tolerance = Decimal(str(tolerance))
    checks = []

    def parsed(field):
        value = invoice.get(field)
        if value is None or value == "":
            return None, None
        if isinstance(value, bool):
            return None, f"{field} is not a valid amount."
        try:
            number = Decimal(str(value))
        except Exception:
            return None, f"{field} is not a valid amount."
        if not number.is_finite():
            return None, f"{field} is not a finite amount."
        if number < 0:
            return None, f"{field} cannot be negative."
        return number, None

    amounts = {field: parsed(field) for field in AMOUNT_FIELDS}

    def value(field):
        return amounts[field][0]

    def add(name, status, expected=None, actual=None, explanation=""):
        difference = abs(actual - expected) if expected is not None and actual is not None else None
        checks.append({
            "check_name": name,
            "status": status,
            "expected_amount": float(expected) if expected is not None else None,
            "actual_amount": float(actual) if actual is not None else None,
            "difference": float(difference) if difference is not None else None,
            "explanation": explanation,
        })

    def compare(name, expected, actual, explanation):
        difference = abs(actual - expected)
        status = "PASS" if difference <= tolerance else "FAIL"
        if difference and status == "PASS":
            explanation += f" The {difference:.2f} difference is within the {tolerance:.2f} tolerance."
        add(name, status, expected, actual, explanation)

    subtotal, taxable = value("subtotal"), value("taxable_amount")
    discount, freight = value("discount"), value("freight")
    additional, total = value("additional_charges"), value("total_amount")
    cgst, sgst, igst = value("cgst"), value("sgst"), value("igst")
    discount = discount or Decimal("0")
    freight = freight or Decimal("0")
    additional = additional or Decimal("0")

    invalid_total_fields = [field for field in (
        "subtotal", "taxable_amount", "discount", "freight", "additional_charges",
        "total_amount", "cgst", "sgst", "igst",
    ) if amounts[field][1]]

    # Infer whether the discount is already represented by the taxable amount.
    discount_reflected = False
    charges_reflected = False
    basis = taxable if taxable is not None else subtotal
    basis_label = "taxable amount" if taxable is not None else "subtotal"
    ambiguous_basis = False
    if taxable is not None and subtotal is not None:
        charges = freight + additional
        candidates = [(subtotal, False, False)]
        if discount:
            candidates.append((subtotal - discount, True, False))
        if charges:
            candidates.append((subtotal + charges, False, True))
            if discount:
                candidates.append((subtotal - discount + charges, True, True))
        matches = [candidate for candidate in candidates if abs(taxable - candidate[0]) <= tolerance]
        interpretations = {(candidate[1], candidate[2]) for candidate in matches}
        match = matches[0] if matches else None
        if match and len(interpretations) == 1:
            _, discount_reflected, charges_reflected = match
            basis_label = "taxable amount (discount already reflected)" if discount_reflected else "taxable amount"
        elif matches or discount or freight or additional:
            ambiguous_basis = True
    elif taxable is not None and (discount or freight or additional) and subtotal is None:
        ambiguous_basis = True

    # With no explicit taxable value, a separately extracted discount is treated
    # as a separate deduction from subtotal; this is disclosed in the check text.
    if taxable is None and discount:
        basis_label = "subtotal less the separately stated discount"

    intrastate_present = cgst is not None or sgst is not None
    intrastate_complete = cgst is not None and sgst is not None
    igst_present = igst is not None
    conflicting_tax_modes = igst_present and intrastate_present and bool(cgst or sgst)
    tax_complete = igst_present or intrastate_complete
    tax_sum = None
    if conflicting_tax_modes:
        tax_message = "IGST and non-zero CGST/SGST are both present; the invoice tax structure is ambiguous."
    elif igst_present:
        tax_sum = igst
        tax_message = "IGST is used as the invoice tax amount."
    elif intrastate_complete:
        tax_sum = cgst + sgst
        tax_message = "Both CGST and SGST are included."
    elif intrastate_present:
        tax_message = "Only one of CGST or SGST is available; the missing component is not assumed to be zero."
    else:
        tax_message = "No tax components were provided."

    invoice_total_name = "Invoice total"
    if total is None or basis is None:
        add(invoice_total_name, "NOT_CHECKED", explanation="Subtotal/taxable amount or invoice total is missing; total arithmetic cannot be verified.")
    elif invalid_total_fields:
        add(invoice_total_name, "WARNING", explanation=f"Cannot calculate reliably because {', '.join(invalid_total_fields)} has invalid numeric data.")
    elif ambiguous_basis:
        add(invoice_total_name, "WARNING", actual=total, explanation="Taxable amount does not clearly show whether the discount or charges are already included; confirm the source invoice before comparing totals.")
    elif conflicting_tax_modes or not tax_complete:
        status = "WARNING" if conflicting_tax_modes or intrastate_present else "NOT_CHECKED"
        add(invoice_total_name, status, actual=total, explanation=f"Total cannot be confirmed: {tax_message}")
    else:
        calculation_basis = basis
        if taxable is not None:
            if discount and not discount_reflected:
                calculation_basis -= discount
            charge_addition = Decimal("0") if charges_reflected else freight + additional
        else:
            calculation_basis -= discount
            charge_addition = freight + additional
        expected_total = calculation_basis + tax_sum + charge_addition
        explanation = (
            f"Expected: {basis_label} {calculation_basis:.2f} + taxes {tax_sum:.2f}"
            f" + separate freight/additional charges {charge_addition:.2f}. Actual invoice total: {total:.2f}."
        )
        compare(invoice_total_name, expected_total, total, explanation)

    if taxable is not None and subtotal is not None and abs(taxable - subtotal) > tolerance:
        reflected_copy = discount > 0 and abs(taxable - (subtotal - discount)) <= tolerance
        explanation = (
            "Taxable amount is consistent with subtotal after the stated discount."
            if reflected_copy else
            "Taxable amount differs from subtotal; the difference may reflect discounts or charge treatment."
        )
        add("Taxable amount vs subtotal", "PASS" if reflected_copy else "WARNING", subtotal, taxable, explanation)

    # Validate each line independently; malformed values are warnings, while
    # explicit negative or mathematically inconsistent values are failures.
    lines = invoice.get("line_items")
    valid_lines = []
    line_failures, line_warnings = [], []
    if not isinstance(lines, list) or not lines:
        add("Line item arithmetic", "NOT_CHECKED", explanation="No line items were provided.")
    else:
        for index, line in enumerate(lines, start=1):
            description = line.get("description") if isinstance(line, dict) else None
            label = str(description or f"Line {index}")
            if not isinstance(line, dict):
                line_warnings.append(f"{label}: line item data is malformed.")
                continue
            values, invalid, missing = {}, [], []
            for key in ("quantity", "unit_price", "amount"):
                raw = line.get(key)
                if raw is None or raw == "":
                    missing.append(key)
                    continue
                if isinstance(raw, bool):
                    invalid.append(key)
                    continue
                try:
                    number = Decimal(str(raw))
                except Exception:
                    invalid.append(key)
                    continue
                if not number.is_finite():
                    invalid.append(key)
                elif number < 0:
                    line_failures.append(f"{label}: {key.replace('_', ' ')} is negative.")
                else:
                    values[key] = number
            if invalid:
                line_warnings.append(f"{label}: invalid numeric value for {', '.join(invalid)}.")
                continue
            if missing:
                line_warnings.append(f"{label}: missing {', '.join(missing)}.")
                continue
            if any(key not in values for key in ("quantity", "unit_price", "amount")):
                continue
            expected = values["quantity"] * values["unit_price"]
            actual = values["amount"]
            if abs(expected - actual) > tolerance:
                line_failures.append(f"{label}: quantity × unit price is {expected:.2f}, line amount is {actual:.2f}.")
            valid_lines.append(actual)

        if line_failures:
            add("Line item arithmetic", "FAIL", explanation=" ".join(line_failures + line_warnings))
        elif line_warnings:
            add("Line item arithmetic", "WARNING", explanation=" ".join(line_warnings))
        else:
            line_sum = sum(valid_lines, Decimal("0"))
            add("Line item arithmetic", "PASS", line_sum, line_sum, "All line item quantity × unit price calculations match their amounts.")

        if len(valid_lines) == len(lines) and not line_failures and not line_warnings:
            line_sum = sum(valid_lines, Decimal("0"))
            if taxable is not None:
                line_basis = line_sum
                if discount and subtotal is not None and abs(line_sum - subtotal) <= tolerance:
                    line_basis -= discount
                line_target = taxable - discount if discount and not discount_reflected else taxable
                compare("Line items vs taxable amount", line_target, line_basis,
                        f"Line item sum {line_basis:.2f} compared with effective taxable amount {line_target:.2f}; invoice-level discount is applied once when line items match the pre-discount subtotal.")
            elif subtotal is not None:
                compare("Line items vs subtotal", subtotal, line_sum,
                        f"Line item sum {line_sum:.2f} compared with subtotal {subtotal:.2f}; invoice-level discount is handled separately in the invoice total.")
            else:
                add("Line items vs subtotal", "NOT_CHECKED", actual=line_sum,
                    explanation="Line items were added, but no subtotal or taxable amount is available for comparison.")
        elif lines:
            add("Line items vs subtotal", "WARNING", explanation="Some line items are missing or malformed, so their sum cannot be compared reliably.")

    # GST-rate semantics must be supplied by the document extraction. A bare
    # rate is insufficient to choose combined-vs-per-component arithmetic.
    tax_rate, rate_error = amounts["tax_rate"]
    rate_type = invoice.get("tax_rate_type")
    tax_basis = taxable if taxable is not None else subtotal
    basis_description = "taxable amount" if taxable is not None else "subtotal"
    if taxable is not None and discount and not discount_reflected:
        if ambiguous_basis:
            tax_basis = None
        else:
            tax_basis -= discount
            basis_description = "taxable amount less the discount not yet reflected"
    if conflicting_tax_modes:
        add("GST rate calculation", "WARNING", explanation="IGST and CGST/SGST conflict; GST rate checks are ambiguous.")
    elif tax_basis is None or tax_rate is None:
        message = rate_error or (
            "Discount or charge treatment leaves the taxable GST basis ambiguous."
            if ambiguous_basis else "Taxable amount/subtotal or a valid tax rate is missing."
        )
        add("GST rate calculation", "NOT_CHECKED", explanation=message)
    elif igst_present and rate_type in {"combined", "individual"}:
        compare("IGST rate calculation", tax_basis * tax_rate / Decimal("100"), igst,
                f"IGST checked against {basis_description} {tax_basis:.2f} at the stated {tax_rate}% rate.")
    elif igst_present:
        add("GST rate calculation", "WARNING",
            explanation="IGST rate cannot be checked until the source establishes whether the stated rate is combined GST or an individual component rate.")
    elif intrastate_complete and rate_type in {"combined", "individual"}:
        component_rate = tax_rate / Decimal("2") if rate_type == "combined" else tax_rate
        semantics = "half of the combined GST rate" if rate_type == "combined" else "the stated individual component rate"
        expected_component = tax_basis * component_rate / Decimal("100")
        compare("CGST rate calculation", expected_component, cgst,
                f"CGST checked against {basis_description} {tax_basis:.2f} at {semantics} ({component_rate}%).")
        compare("SGST rate calculation", expected_component, sgst,
                f"SGST checked against {basis_description} {tax_basis:.2f} at {semantics} ({component_rate}%).")
    elif intrastate_present:
        add("GST rate calculation", "WARNING",
            explanation="Both CGST and SGST and an explicit combined/individual tax-rate meaning are required for this calculation.")
    else:
        add("GST rate calculation", "NOT_CHECKED", explanation="No tax component is available for a rate check.")

    if intrastate_complete and igst is None:
        compare("CGST / SGST balance", cgst, sgst,
                "CGST and SGST amounts are compared for intra-state balance; this is an arithmetic check only.")

    statuses = [check["status"] for check in checks]
    return {
        "status": "FAIL" if "FAIL" in statuses else "WARNING" if "WARNING" in statuses else "PASS" if "PASS" in statuses else "NOT_CHECKED",
        "passed": statuses.count("PASS"),
        "warnings": statuses.count("WARNING"),
        "failed": statuses.count("FAIL"),
        "checks": checks,
        "tolerance": float(tolerance),
    }
