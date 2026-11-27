"""Page classification, invoice-copy grouping, and review evidence."""

from collections import defaultdict
from difflib import SequenceMatcher
from datetime import datetime
import re
import unicodedata


COPY_TYPE_CUES = {
    "original": (r"\boriginal\s+(?:for\s+)?(?:recipient|buyer|consignee|copy)\b", r"\boriginal\s+copy\b", r"\boriginal\b"),
    "duplicate": (r"\bduplicate\s+(?:for\s+)?(?:transporter|recipient|buyer|copy)\b", r"\bduplicate\s+copy\b", r"\bduplicate\b"),
    "triplicate": (r"\btriplicate\s+(?:for\s+)?(?:supplier|seller|copy)\b", r"\btriplicate\s+copy\b", r"\btriplicate\b"),
}

INVOICE_NUMBER_PATTERN = re.compile(
    r"\b(?:invoice|inv|(?<!way )bill|credit\s+note|debit\s+note|document)\s*(?:number|no\.?|#)\s*[:#\-]?\s*([A-Z0-9][A-Z0-9/_.\-]{1,30})\b",
    re.IGNORECASE,
)
GSTIN_PATTERN = re.compile(r"\b[0-9]{2}[A-Z0-9]{13}\b", re.IGNORECASE)
DATE_PATTERN = re.compile(
    r"\b(?:invoice\s+date|date)\s*[:\-]?\s*(\d{1,4}[./-]\d{1,2}[./-]\d{2,4})\b",
    re.IGNORECASE,
)
TOTAL_PATTERN = re.compile(
    r"\b(?:grand\s+total|invoice\s+total|total\s+amount|net\s+payable|amount\s+payable)\b[^\d\n]{0,24}([0-9][0-9,]*(?:\.\d{1,2})?)",
    re.IGNORECASE,
)
SUBTOTAL_PATTERN = re.compile(r"\b(?:subtotal|sub\s*total|taxable\s+amount)\b[^\d\n]{0,24}([0-9][0-9,]*(?:\.\d{1,2})?)", re.IGNORECASE)
VENDOR_PATTERN = re.compile(r"\b(?:vendor|supplier|seller)[ \t]*[:\-][ \t]*([^\n]{2,70})", re.IGNORECASE)
BUYER_PATTERN = re.compile(r"\b(?:buyer|customer|bill\s+to|ship\s+to)[ \t]*[:\-][ \t]*([^\n]{2,70})", re.IGNORECASE)
EWAY_NUMBER_PATTERN = re.compile(r"\be[\s-]?way\s+bill\s+(?:number|no\.?|#)\s*[:\-]?\s*([A-Z0-9/\-]{5,30})", re.IGNORECASE)
VEHICLE_PATTERN = re.compile(r"\bvehicle\s*(?:number|no\.?|#)\s*[:\-]?\s*([A-Z0-9\- ]{5,18})", re.IGNORECASE)
TRANSPORT_DOCUMENT_PATTERN = re.compile(
    r"\btransport\s+document\s+(?:number|no\.?|#)\s*[:\-]?\s*([A-Z0-9/\-]{3,30})",
    re.IGNORECASE,
)
TRANSPORTER_PATTERN = re.compile(r"\btransporter(?:\s+name)?[ \t]*[:\-][ \t]*([^\n]{2,70})", re.IGNORECASE)
EWAY_VALIDITY_PATTERN = re.compile(r"\b(?:valid(?:ity)?\s*(?:upto|up\s+to|until|through)|valid\s+from)\b", re.IGNORECASE)
INVOICE_HEADING_PATTERN = re.compile(
    r"^(?:tax\s+)?invoice(?:\s+(?:original|duplicate|triplicate|copy|continued))?$",
    re.IGNORECASE,
)
EWAY_HEADING_PATTERN = re.compile(
    r"^(?:electronic\s+)?e[\s-]?way\s+bill(?:\s+(?:details|information|system))?$",
    re.IGNORECASE,
)
CREDIT_NOTE_HEADING_PATTERN = re.compile(r"^(?:tax\s+)?credit\s+note(?:\s+memo)?$", re.IGNORECASE)
DEBIT_NOTE_HEADING_PATTERN = re.compile(r"^(?:tax\s+)?debit\s+note(?:\s+memo)?$", re.IGNORECASE)
PURCHASE_ORDER_HEADING_PATTERN = re.compile(r"^(?:purchase\s+order\b|order\s+form\b)", re.IGNORECASE)
DELIVERY_CHALLAN_HEADING_PATTERN = re.compile(r"^(?:delivery\s+challan|delivery\s+note)$", re.IGNORECASE)

COPY_NOISE = re.compile(r"\b(?:original|duplicate|triplicate|transporter|supplier|recipient)\s+(?:for\s+)?copy\b", re.IGNORECASE)
PAGE_MARKER = re.compile(r"^---\s*Page\s+(\d+)\s*---$", re.IGNORECASE)


def _clean_text(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).upper().split())


def _identity_key(value: str | None) -> str | None:
    if not value:
        return None
    return re.sub(r"[^A-Z0-9]", "", _clean_text(value))


def _number(value: str) -> float | None:
    try:
        return round(float(value.replace(",", "")), 2)
    except (TypeError, ValueError):
        return None


def _date(value: str | None) -> str | None:
    if not value:
        return None
    for date_format in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d-%m-%y", "%d/%m/%y", "%d.%m.%y"):
        try:
            return datetime.strptime(value, date_format).date().isoformat()
        except ValueError:
            continue
    return value


def _tax_amount(text: str, label: str) -> float | None:
    for line in text.splitlines():
        if not re.search(rf"\b{label}\b", line, re.IGNORECASE):
            continue
        rate_values = {
            re.sub(r",", "", value)
            for value in re.findall(r"\b([0-9]+(?:\.[0-9]+)?)\s*%", line)
        }
        amounts = re.findall(r"[0-9][0-9,]*(?:\.\d{1,2})?", line)
        candidates = [value for value in amounts if value.replace(",", "") not in rate_values]
        if candidates:
            return _number(candidates[-1])
    return None


def _line_values(text: str) -> dict:
    invoice_match = INVOICE_NUMBER_PATTERN.search(text)
    date_match = DATE_PATTERN.search(text)
    total_match = TOTAL_PATTERN.search(text)
    subtotal_match = SUBTOTAL_PATTERN.search(text)
    vendor_match = VENDOR_PATTERN.search(text)
    buyer_match = BUYER_PATTERN.search(text)
    eway_match = EWAY_NUMBER_PATTERN.search(text)
    vehicle_match = VEHICLE_PATTERN.search(text)
    transport_document_match = TRANSPORT_DOCUMENT_PATTERN.search(text)
    transporter_match = TRANSPORTER_PATTERN.search(text)
    return {
        "invoice_number": (
            invoice_match.group(1).strip(" .,:;#")
            if invoice_match and _clean_text(invoice_match.group(1)) not in {"UNREADABLE", "UNKNOWN", "NONE", "NA", "N A"}
            else None
        ),
        "invoice_date": _date(date_match.group(1)) if date_match else None,
        "gstins": sorted({value.upper() for value in GSTIN_PATTERN.findall(text)}),
        "total_amount": _number(total_match.group(1)) if total_match else None,
        "subtotal": _number(subtotal_match.group(1)) if subtotal_match else None,
        "cgst": _tax_amount(text, "CGST"),
        "sgst": _tax_amount(text, "SGST"),
        "igst": _tax_amount(text, "IGST"),
        "vendor_name": vendor_match.group(1).strip(" .,:;") if vendor_match else None,
        "buyer_name": buyer_match.group(1).strip(" .,:;") if buyer_match else None,
        "eway_bill_number": eway_match.group(1).strip(" .,:;") if eway_match else None,
        "vehicle_number": vehicle_match.group(1).strip(" .,:;") if vehicle_match else None,
        "transport_document_number": transport_document_match.group(1).strip(" .,:;") if transport_document_match else None,
        "transporter_name": transporter_match.group(1).strip(" .,:;") if transporter_match else None,
    }


def _classification_details(text: str, copy_type: str, evidence: dict) -> dict:
    lines = [_clean_text(line) for line in text.splitlines() if line.strip()]
    invoice_signals = []
    eway_signals = []
    invoice_heading = any(INVOICE_HEADING_PATTERN.match(line) for line in lines)
    invoice_wording = bool(re.search(r"\b(?:tax\s+)?invoice\b", text, re.IGNORECASE))
    eway_heading = any(EWAY_HEADING_PATTERN.match(line) for line in lines)
    credit_note_heading = any(CREDIT_NOTE_HEADING_PATTERN.match(line) for line in lines)
    debit_note_heading = any(DEBIT_NOTE_HEADING_PATTERN.match(line) for line in lines)
    purchase_order_heading = any(PURCHASE_ORDER_HEADING_PATTERN.match(line) for line in lines)
    delivery_challan_heading = any(DELIVERY_CHALLAN_HEADING_PATTERN.match(line) for line in lines)

    invoice_score = 0.0
    if invoice_heading:
        invoice_score += 5.0
        invoice_signals.append("invoice heading")
    if copy_type != "unspecified":
        invoice_score += 1.0
        invoice_signals.append(f"{copy_type} invoice copy label")
    if evidence["invoice_number"]:
        invoice_score += 1.8
        invoice_signals.append("invoice number")
    if evidence["invoice_date"]:
        invoice_score += 0.9
        invoice_signals.append("invoice date")
    if evidence["gstins"]:
        invoice_score += min(1.6, 0.8 * len(evidence["gstins"]))
        invoice_signals.append(f"{len(evidence['gstins'])} GSTIN{'s' if len(evidence['gstins']) != 1 else ''}")
    party_labels = sum(bool(re.search(pattern, text, re.IGNORECASE)) for pattern in (
        r"\b(?:vendor|supplier|seller)\b",
        r"\b(?:buyer|customer|bill\s+to|ship\s+to)\b",
    ))
    if party_labels:
        invoice_score += min(1.0, 0.5 * party_labels)
        invoice_signals.append("supplier or buyer details")

    table_headers = sum(bool(re.search(pattern, text, re.IGNORECASE)) for pattern in (
        r"\bdescription\b",
        r"\b(?:qty|quantity)\b",
        r"\bunit\s+price\b",
        r"\bamount\b",
    ))
    if table_headers >= 2:
        invoice_score += 1.5
        invoice_signals.append("invoice line-item table headings")
    elif re.search(r"\b(?:item|description)\b.{0,40}\b(?:quantity|qty|amount)\b", text, re.IGNORECASE | re.DOTALL):
        invoice_score += 0.8
        invoice_signals.append("item description and amount")

    if evidence["subtotal"] is not None or re.search(r"\b(?:taxable\s+value|taxable\s+amount|subtotal)\b", text, re.IGNORECASE):
        invoice_score += 1.0
        invoice_signals.append("taxable value or subtotal")
    tax_labels = sum(bool(re.search(rf"\b{label}\b", text, re.IGNORECASE)) for label in ("CGST", "SGST", "IGST"))
    if tax_labels:
        invoice_score += min(1.8, 0.7 * tax_labels)
        invoice_signals.append("GST tax breakdown")
    if evidence["total_amount"] is not None or re.search(
        r"\b(?:grand\s+total|invoice\s+total|net\s+payable|amount\s+payable)\b", text, re.IGNORECASE
    ):
        invoice_score += 1.2
        invoice_signals.append("invoice total")

    if eway_heading:
        eway_score = 4.2
        eway_signals.append("e-way bill page heading")
    else:
        eway_score = 0.0
    if re.search(r"\be[\s-]?way\s+bill\b", text, re.IGNORECASE):
        eway_score += 0.9
        eway_signals.append("e-way bill reference")
    if evidence["eway_bill_number"]:
        eway_score += 1.8
        eway_signals.append("e-way bill number")
    if EWAY_VALIDITY_PATTERN.search(text):
        eway_score += 1.2
        eway_signals.append("e-way bill validity")
    if re.search(r"\bpart\s*[ab]\b", text, re.IGNORECASE):
        eway_score += 1.0
        eway_signals.append("Part A or Part B section")
    if evidence["vehicle_number"]:
        eway_score += 0.55
        eway_signals.append("vehicle number")
    if evidence["transport_document_number"]:
        eway_score += 0.7
        eway_signals.append("transport document number")
    if evidence["transporter_name"] or re.search(r"\btransporter\s+details\b", text, re.IGNORECASE):
        eway_score += 0.55
        eway_signals.append("transporter details")

    return {
        "invoice_score": round(invoice_score, 2),
        "eway_bill_score": round(eway_score, 2),
        "invoice_signals": list(dict.fromkeys(invoice_signals)),
        "eway_bill_signals": list(dict.fromkeys(eway_signals)),
        "invoice_heading": invoice_heading,
        "invoice_wording": invoice_wording,
        "eway_heading": eway_heading,
        "credit_note_heading": credit_note_heading,
        "debit_note_heading": debit_note_heading,
        "purchase_order_heading": purchase_order_heading,
        "delivery_challan_heading": delivery_challan_heading,
    }


def _classify_document(text: str, average_confidence: float) -> tuple[str, str, list[str], dict]:
    normalized = _clean_text(text)
    warnings = []
    copy_type = "unspecified"
    for label, cues in COPY_TYPE_CUES.items():
        if any(re.search(cue, normalized, re.IGNORECASE) for cue in cues):
            copy_type = label
            break

    evidence = _line_values(text)
    details = _classification_details(text, copy_type, evidence)
    invoice_score = details["invoice_score"]
    eway_score = details["eway_bill_score"]

    def result(document_type: str, reason: str, candidate_type: str | None = None):
        return document_type, copy_type, warnings, {
            **details,
            "decision": document_type,
            "candidate_type": candidate_type,
            "reason": reason,
        }

    if details["credit_note_heading"]:
        return result("credit_note", "Credit note heading identifies the page's primary purpose.")
    if details["debit_note_heading"]:
        return result("debit_note", "Debit note heading identifies the page's primary purpose.")

    # Explicit invoice headings have priority over transport references printed on an invoice.
    if details["invoice_heading"]:
        return result("tax_invoice", "Invoice heading identifies the page's primary purpose.")

    if details["purchase_order_heading"]:
        return result("purchase_order", "Purchase order heading identifies the page's primary purpose.")
    if details["delivery_challan_heading"]:
        return result("delivery_challan", "Delivery challan heading identifies the page's primary purpose.")

    if eway_score >= 3.1 and eway_score > invoice_score + 0.45:
        return result("eway_bill", "E-way bill structure is stronger than the invoice evidence on this page.")

    if invoice_score >= 3.2 and invoice_score >= eway_score + 0.45:
        return result("tax_invoice", "Invoice identity and financial structure outweigh transport references.")

    if eway_score >= 3.1 and eway_score >= invoice_score:
        return result("eway_bill", "E-way bill signals identify the page as a supporting transport document.")

    if details["invoice_wording"] and eway_score < 1.0:
        warnings.append("Only a generic invoice reference was found; verify the page classification and fields.")
        return result("tax_invoice", "Invoice wording is the only readable document-type cue.")

    if not normalized.strip() or average_confidence < 0.12:
        warnings.append("No readable OCR text was found on this page.")
        return result("unknown_or_unreadable", "OCR text is missing or too faint.")

    if invoice_score >= 2.1:
        warnings.append("Invoice evidence is present, but the page type is ambiguous; review this page before saving.")
        return result(
            "unknown_or_unreadable",
            "Invoice evidence is incomplete or conflicts with transport-document evidence.",
            candidate_type="tax_invoice",
        )

    if eway_score >= 2.1:
        warnings.append("E-way bill evidence is incomplete; review this page before excluding it from extraction.")
        return result("unknown_or_unreadable", "E-way bill evidence is incomplete and lacks a clear page heading.")

    if any(re.search(cue, normalized, re.IGNORECASE) for cue in (r"\btransport(?:er|ation)\b", r"\bconsignment\b", r"\bdispatch\b")):
        return result("supporting_document", "Transport or dispatch details are present without invoice structure.")
    warnings.append("The page type could not be classified confidently.")
    return result("unknown_or_unreadable", "No document type had enough primary-purpose evidence.")


def _token_similarity(left: str, right: str) -> float:
    def tokens(text):
        text = COPY_NOISE.sub(" ", text)
        return {token for token in re.findall(r"[A-Z0-9]+", _clean_text(text)) if len(token) > 1}

    left_tokens, right_tokens = tokens(left), tokens(right)
    if not left_tokens or not right_tokens:
        return 0.0
    return len(left_tokens & right_tokens) / len(left_tokens | right_tokens)


def _split_pages(ocr_lines: list[dict]) -> list[dict]:
    pages = {}
    current_page = 1
    for line in ocr_lines:
        if not isinstance(line, dict):
            continue
        text = str(line.get("text") or "").strip()
        marker = PAGE_MARKER.match(text)
        if marker:
            current_page = int(marker.group(1))
            pages.setdefault(current_page, {"page_number": current_page, "lines": []})
            continue
        page_number = line.get("page_number", current_page)
        try:
            page_number = max(1, int(page_number))
        except (TypeError, ValueError):
            page_number = current_page
        pages.setdefault(page_number, {"page_number": page_number, "lines": []})["lines"].append(line)

    return [pages[number] for number in sorted(pages)]


def _make_page(page_data: dict) -> dict:
    lines = page_data["lines"]
    text = "\n".join(str(line.get("text") or "") for line in lines).strip()
    scores = []
    for line in lines:
        try:
            score = float(line.get("confidence"))
        except (TypeError, ValueError):
            continue
        if 0 <= score <= 1:
            scores.append(score)
    average_confidence = sum(scores) / len(scores) if scores else (0.5 if text else 0.0)
    document_type, copy_type, warnings, classification_evidence = _classify_document(text, average_confidence)
    evidence = _line_values(text)
    known_identity_fields = sum(bool(evidence[field]) for field in ("invoice_number", "gstins", "invoice_date", "vendor_name"))
    quality = round(min(1.0, average_confidence * 0.85 + known_identity_fields * 0.035 + min(len(lines), 20) * 0.002), 3)
    return {
        "page_number": page_data["page_number"],
        "document_type": document_type,
        "copy_type": copy_type,
        "ocr_confidence": round(average_confidence, 3),
        "quality_score": quality,
        "line_count": len([line for line in lines if str(line.get("text") or "").strip()]),
        "invoice_number": evidence["invoice_number"],
        "invoice_date": evidence["invoice_date"],
        "gstins": evidence["gstins"],
        "vendor_name": evidence["vendor_name"],
        "buyer_name": evidence["buyer_name"],
        "total_amount": evidence["total_amount"],
        "subtotal": evidence["subtotal"],
        "cgst": evidence["cgst"],
        "sgst": evidence["sgst"],
        "igst": evidence["igst"],
        "eway_bill_number": evidence["eway_bill_number"],
        "vehicle_number": evidence["vehicle_number"],
        "transport_document_number": evidence["transport_document_number"],
        "transporter_name": evidence["transporter_name"],
        "candidate_type": classification_evidence["candidate_type"],
        "classification_evidence": classification_evidence,
        "text": text,
        "warnings": warnings,
        "invoice_identity": None,
        "copy_group_id": None,
    }


def _invoice_identity(page: dict) -> tuple[str, bool] | None:
    invoice_number = _identity_key(page.get("invoice_number"))
    if not invoice_number:
        return None
    gstins = ",".join(page.get("gstins") or [])
    vendor_name = _identity_key(page.get("vendor_name"))
    invoice_date = _identity_key(page.get("invoice_date"))
    if gstins:
        return f"{invoice_number}|gstin:{gstins}", True
    if vendor_name and invoice_date:
        return f"{invoice_number}|vendor:{vendor_name}|date:{invoice_date}", True
    return f"{invoice_number}|unverified", False


def _invoice_pages(pages: list[dict]) -> list[dict]:
    invoice_pages = [
        page for page in pages
        if page["document_type"] in {"tax_invoice", "credit_note", "debit_note"}
    ]
    for page in invoice_pages:
        identity = _invoice_identity(page)
        if identity:
            key, confident = identity
            page["invoice_identity"] = key
            page["identity_confident"] = confident

    strong_identities_by_number = defaultdict(set)
    for page in invoice_pages:
        identity = page.get("invoice_identity")
        if page.get("invoice_number") and identity and "|unverified" not in identity:
            strong_identities_by_number[_identity_key(page["invoice_number"])].add(identity)
    for page in invoice_pages:
        identity = page.get("invoice_identity")
        number_key = _identity_key(page.get("invoice_number"))
        if identity and "|unverified" in identity and len(strong_identities_by_number[number_key]) == 1:
            page["invoice_identity"] = next(iter(strong_identities_by_number[number_key]))
            page["identity_confident"] = False

    numbered_pages = [page for page in invoice_pages if page.get("invoice_identity")]
    numbered_by_number = defaultdict(set)
    for page in numbered_pages:
        if page.get("invoice_number"):
            numbered_by_number[_identity_key(page["invoice_number"])].add(page["invoice_identity"])
    unnumbered_clusters = []
    for page in invoice_pages:
        if page.get("invoice_identity"):
            continue
        ocr_number = _identity_key(page.get("invoice_number"))
        if ocr_number and len(numbered_by_number.get(ocr_number, set())) == 1:
            page["invoice_identity"] = next(iter(numbered_by_number[ocr_number]))
            page["identity_confident"] = False
            continue
        related = []
        for candidate in numbered_pages:
            same_vendor = bool(set(page.get("gstins") or []) & set(candidate.get("gstins") or []))
            same_date = bool(page.get("invoice_date") and page.get("invoice_date") == candidate.get("invoice_date"))
            same_total = page.get("total_amount") is not None and page.get("total_amount") == candidate.get("total_amount")
            if same_vendor and same_date and same_total:
                related.append(candidate["invoice_identity"])
        if len(set(related)) == 1:
            page["invoice_identity"] = related[0]
            page["identity_confident"] = False
            continue

        gstins = ",".join(page.get("gstins") or [])
        date = _identity_key(page.get("invoice_date"))
        total = page.get("total_amount")
        if gstins and date and total is not None:
            cluster = next(
                (
                    item for item in unnumbered_clusters
                    if item["gstins"] == gstins
                    and item["date"] == date
                    and item["total"] == total
                    and _token_similarity(page["text"], item["representative"]) >= 0.72
                ),
                None,
            )
            if cluster:
                page["invoice_identity"] = cluster["identity"]
            else:
                identity = f"missing|gstin:{gstins}|date:{date}|total:{total}|group:{len(unnumbered_clusters) + 1}"
                page["invoice_identity"] = identity
                page["identity_confident"] = False
                unnumbered_clusters.append({
                    "identity": identity,
                    "gstins": gstins,
                    "date": date,
                    "total": total,
                    "representative": page["text"],
                })

    identity_keys = list(dict.fromkeys(page["invoice_identity"] for page in invoice_pages if page.get("invoice_identity")))
    if len(identity_keys) == 1:
        for page in invoice_pages:
            if not page.get("invoice_identity"):
                page["invoice_identity"] = identity_keys[0]
                page["identity_confident"] = False

    for page in pages:
        if page.get("identity_confident") is None:
            page["identity_confident"] = False
    return invoice_pages


def analyze_document_pages(ocr_lines: list[dict]) -> dict:
    """Classify every OCR page, identify likely copies, and choose an extraction set."""
    pages = [_make_page(page) for page in _split_pages(ocr_lines)]
    _invoice_pages(pages)

    identity_keys = []
    for page in pages:
        identity = page.get("invoice_identity")
        if identity and identity not in identity_keys:
            identity_keys.append(identity)

    invoice_groups = []
    copy_groups = []
    for group_index, identity in enumerate(identity_keys, start=1):
        group_pages = [page for page in pages if page.get("invoice_identity") == identity]
        group_id = f"invoice-{group_index}"
        assigned = {}
        unlabelled_clusters = []
        current_unlabelled_id = None
        copy_sequence = 0
        last_copy_id = None

        for page in group_pages:
            if page["document_type"] not in {"tax_invoice", "credit_note", "debit_note"}:
                continue
            if page["copy_type"] != "unspecified":
                copy_id = f"{group_id}-{page['copy_type']}"
                assigned[page["page_number"]] = copy_id
                current_unlabelled_id = None
                last_copy_id = copy_id
                continue

            similar_cluster = next(
                (
                    cluster for cluster in unlabelled_clusters
                    if _token_similarity(page["text"], cluster["representative"]) >= 0.72
                ),
                None,
            )
            same_unlabeled_copy_evidence = bool(
                similar_cluster
                and set(page.get("gstins") or []) & set(similar_cluster["representative_page"].get("gstins") or [])
                and page.get("invoice_date")
                and page.get("invoice_date") == similar_cluster["representative_page"].get("invoice_date")
                and page.get("total_amount") is not None
                and page.get("total_amount") == similar_cluster["representative_page"].get("total_amount")
                and _token_similarity(page["text"], similar_cluster["representative"]) >= 0.82
            )
            if same_unlabeled_copy_evidence or (page.get("invoice_number") and similar_cluster):
                copy_sequence += 1
                current_unlabelled_id = f"{group_id}-copy-{copy_sequence}"
                unlabelled_clusters.append({"representative": page["text"], "representative_page": page, "copy_group_id": current_unlabelled_id})
            elif not page.get("invoice_number") and last_copy_id:
                current_unlabelled_id = last_copy_id
            elif current_unlabelled_id:
                pass
            else:
                copy_sequence += 1
                current_unlabelled_id = f"{group_id}-copy-{copy_sequence}"
                unlabelled_clusters.append({"representative": page["text"], "representative_page": page, "copy_group_id": current_unlabelled_id})
            assigned[page["page_number"]] = current_unlabelled_id
            last_copy_id = current_unlabelled_id

        # Attach invoice continuation pages to the latest identified copy.
        active_copy_group = None
        for page in group_pages:
            if page["page_number"] in assigned:
                active_copy_group = assigned[page["page_number"]]
            elif page["document_type"] in {"tax_invoice", "credit_note", "debit_note"} and active_copy_group:
                assigned[page["page_number"]] = active_copy_group

        if not assigned:
            copy_sequence += 1
            assigned = {page["page_number"]: f"{group_id}-copy-{copy_sequence}" for page in group_pages}

        for page in group_pages:
            page["copy_group_id"] = assigned.get(page["page_number"])

        grouped_copy_pages = defaultdict(list)
        for page in group_pages:
            grouped_copy_pages[page["copy_group_id"]].append(page)
        for copy_id, members in grouped_copy_pages.items():
            labels = [page["copy_type"] for page in members if page["copy_type"] != "unspecified"]
            quality = sum(page["quality_score"] for page in members) / max(1, len(members))
            copy_groups.append({
                "copy_group_id": copy_id,
                "invoice_group_id": group_id,
                "copy_type": labels[0] if labels else "unspecified",
                "page_numbers": [page["page_number"] for page in members],
                "quality_score": round(quality, 3),
            })

        invoice_number = next((page["invoice_number"] for page in group_pages if page["invoice_number"]), None)
        invoice_groups.append({
            "invoice_group_id": group_id,
            "invoice_number": invoice_number,
            "page_numbers": [page["page_number"] for page in group_pages],
            "copy_group_ids": list(grouped_copy_pages),
            "identity_confident": bool(
                invoice_number
                and "|unverified" not in identity
                and not identity.startswith("missing|")
                and all(page.get("identity_confident", False) for page in group_pages)
            ),
        })

    # Link supporting pages by invoice number when possible; use the only identified invoice as a weak association.
    for page in pages:
        if page["document_type"] in {"eway_bill", "purchase_order", "delivery_challan", "supporting_document"}:
            matching = [group for group in invoice_groups if page.get("invoice_number") and page["invoice_number"] == group["invoice_number"]]
            if len(matching) == 1:
                page["invoice_group_id"] = matching[0]["invoice_group_id"]
            elif len(invoice_groups) == 1:
                page["invoice_group_id"] = invoice_groups[0]["invoice_group_id"]
            else:
                page["invoice_group_id"] = None
        elif page.get("invoice_identity"):
            page["invoice_group_id"] = f"invoice-{identity_keys.index(page['invoice_identity']) + 1}"

    selected_copy_group = None
    extraction_page_numbers = []
    if len(invoice_groups) == 1:
        candidate_groups = [group for group in copy_groups if group["invoice_group_id"] == invoice_groups[0]["invoice_group_id"]]
        if candidate_groups:
            selected_copy_group = max(candidate_groups, key=lambda group: (group["quality_score"], -min(group["page_numbers"])))
            invoice_groups[0]["primary_copy_group_id"] = selected_copy_group["copy_group_id"]
            extraction_page_numbers = list(selected_copy_group["page_numbers"])

    conflicts = []
    conflict_fields = ("invoice_number", "invoice_date", "gstins", "subtotal", "cgst", "sgst", "igst", "total_amount")
    for field in conflict_fields:
        values = defaultdict(list)
        for page in pages:
            value = page.get(field)
            if value not in (None, [], "") and page["document_type"] in {"tax_invoice", "credit_note", "debit_note"}:
                normalized = tuple(value) if isinstance(value, list) else value
                values[normalized].append(page["page_number"])
        if len(values) > 1:
            conflicts.append({
                "field": field,
                "values": [
                    {"value": value if not isinstance(value, tuple) else list(value), "page_numbers": page_numbers}
                    for value, page_numbers in values.items()
                ],
            })

    warnings = []
    for page in pages:
        warnings.extend(f"Page {page['page_number']}: {warning}" for warning in page["warnings"])
        if page["document_type"] in {"tax_invoice", "credit_note", "debit_note"} and page["ocr_confidence"] < 0.55:
            warnings.append(f"Page {page['page_number']} has low OCR confidence and needs review.")
        if page["document_type"] in {"tax_invoice", "credit_note", "debit_note"} and not page.get("invoice_number"):
            warnings.append(f"Page {page['page_number']} has no confidently read invoice number.")
    for conflict in conflicts:
        warnings.append(f"Conflicting {conflict['field'].replace('_', ' ')} values were found across invoice pages.")
    for group in invoice_groups:
        if not group["identity_confident"]:
            warnings.append(f"Invoice identity for page group {group['invoice_group_id']} is uncertain; verify the vendor and invoice number.")
    multiple_invoice_message = None
    if len(invoice_groups) > 1:
        page_descriptions = ", ".join(
            f"{group['invoice_number'] or 'unknown invoice'} on page(s) {', '.join(map(str, group['page_numbers']))}"
            for group in invoice_groups
        )
        multiple_invoice_message = f"This PDF contains multiple different invoice identities: {page_descriptions}. Split the PDF and upload each invoice separately."
        warnings.append(multiple_invoice_message)
    if any(page["document_type"] == "unknown_or_unreadable" for page in pages):
        warnings.append("One or more pages could not be classified confidently; inspect every page before saving.")

    public_pages = []
    for page in pages:
        public_pages.append({key: value for key, value in page.items() if key != "text"})
    support_pages = [
        {
            "page_number": page["page_number"],
            "document_type": page["document_type"],
            "invoice_group_id": page.get("invoice_group_id"),
            "eway_bill_number": page.get("eway_bill_number"),
            "transport_document_number": page.get("transport_document_number"),
            "vehicle_number": page.get("vehicle_number"),
            "transporter_name": page.get("transporter_name"),
            "gstins": page["gstins"],
            "invoice_date": page["invoice_date"],
        }
        for page in pages
        if page["document_type"] in {"eway_bill", "purchase_order", "delivery_challan", "supporting_document"}
    ]

    return {
        "page_count": len(pages),
        "pages": public_pages,
        "invoice_groups": invoice_groups,
        "copy_groups": copy_groups,
        "supporting_documents": support_pages,
        "conflicts": conflicts,
        "warnings": list(dict.fromkeys(warnings)),
        "multiple_invoices_detected": len(invoice_groups) > 1,
        "multiple_invoice_message": multiple_invoice_message,
        "review_required": bool(warnings or conflicts),
        "primary_copy_group_id": selected_copy_group["copy_group_id"] if selected_copy_group else None,
        "extraction_page_numbers": extraction_page_numbers,
        "field_sources": {},
    }


def select_extraction_lines(ocr_lines: list[dict], analysis: dict) -> list[dict]:
    selected_pages = set(analysis.get("extraction_page_numbers") or [])
    if not selected_pages:
        selected_pages = {
            page["page_number"]
            for page in analysis.get("pages", [])
            if page.get("document_type") in {"tax_invoice", "credit_note", "debit_note"}
            or page.get("candidate_type") in {"tax_invoice", "credit_note", "debit_note"}
        }
    if not selected_pages:
        return [line for line in ocr_lines if not PAGE_MARKER.match(str(line.get("text") or ""))]
    return [
        line for line in ocr_lines
        if line.get("page_number") in selected_pages
        or (
            PAGE_MARKER.match(str(line.get("text") or ""))
            and int(PAGE_MARKER.match(str(line.get("text") or "")).group(1)) in selected_pages
        )
    ]


def add_extraction_field_evidence(analysis: dict, invoice: dict, ocr_lines: list[dict] | None = None) -> dict:
    """Attach best-effort source pages and fill missing fields from unambiguous OCR evidence."""
    page_text_by_number = defaultdict(list)
    for line in ocr_lines or []:
        if not isinstance(line, dict) or line.get("page_marker"):
            continue
        page_number = line.get("page_number", 1)
        try:
            page_number = int(page_number)
        except (TypeError, ValueError):
            continue
        if line.get("text"):
            page_text_by_number[page_number].append(str(line["text"]))
    source_fields = {
        "invoice_number": "invoice_number",
        "invoice_date": "invoice_date",
        "vendor_gstin": "gstins",
        "subtotal": "subtotal",
        "cgst": "cgst",
        "sgst": "sgst",
        "igst": "igst",
        "total_amount": "total_amount",
        "vendor_name": "vendor_name",
        "customer_name": "buyer_name",
    }
    invoice_pages = [
        page for page in analysis["pages"]
        if page.get("invoice_group_id") == (analysis["invoice_groups"][0]["invoice_group_id"] if analysis["invoice_groups"] else None)
        and page["document_type"] in {"tax_invoice", "credit_note", "debit_note"}
    ]
    if not invoice_pages:
        invoice_pages = analysis["pages"]

    for field, evidence_field in source_fields.items():
        value = invoice.get(field)
        matching_pages = []
        for page in invoice_pages:
            evidence_value = page.get(evidence_field)
            if field == "vendor_gstin" and isinstance(evidence_value, list):
                found = bool(evidence_value) if value in (None, "") else any(
                    _identity_key(value) == _identity_key(candidate) for candidate in evidence_value
                )
            elif value is None or value == "":
                found = evidence_value not in (None, [], "")
            elif field in {"subtotal", "cgst", "sgst", "igst", "total_amount"}:
                try:
                    found = evidence_value is not None and round(float(value), 2) == round(float(evidence_value), 2)
                except (TypeError, ValueError):
                    found = False
            else:
                found = evidence_value is not None and _identity_key(str(value)) == _identity_key(str(evidence_value))
            if found:
                matching_pages.append(page)

        if value in (None, "") and len(matching_pages) > 0:
            distinct = {
                tuple(page.get(evidence_field) or []) if isinstance(page.get(evidence_field), list) else page.get(evidence_field)
                for page in matching_pages
            }
            if len(distinct) == 1:
                fallback = matching_pages[0].get(evidence_field)
                if field == "vendor_gstin" and isinstance(fallback, list):
                    source_text = "\n".join(page_text_by_number[matching_pages[0]["page_number"]])
                    labeled_vendor = re.search(r"\b(?:vendor|supplier|seller)\s+(?:gstin|gst\s+no)\b[^\n]*?([0-9]{2}[A-Z0-9]{13})", source_text, re.IGNORECASE)
                    fallback = labeled_vendor.group(1).upper() if labeled_vendor else (fallback[0] if len(fallback) == 1 else None)
                if fallback is not None:
                    invoice[field] = fallback

        selected_page = matching_pages[0] if matching_pages else (invoice_pages[0] if invoice_pages else None)
        if selected_page:
            analysis["field_sources"][field] = {
                "page_number": selected_page["page_number"],
                "confidence": selected_page["ocr_confidence"],
                "low_confidence": selected_page["ocr_confidence"] < 0.65,
            }

    if any(source["low_confidence"] for source in analysis["field_sources"].values()):
        analysis["review_required"] = True
        analysis["warnings"].append("One or more extracted fields came from low-confidence OCR text.")
    return invoice
