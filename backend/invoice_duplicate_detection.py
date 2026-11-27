import unicodedata

from sqlalchemy.orm import Session

from invoice_validation import GSTIN_PATTERN
from models import InvoiceRecord


def normalize_invoice_number(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = unicodedata.normalize("NFKC", str(value)).upper()
    normalized = "".join(character for character in normalized if not character.isspace())
    return normalized or None


def normalize_invoice_number_compact(value: str | None) -> str | None:
    normalized = normalize_invoice_number(value)
    if not normalized:
        return None
    compact = "".join(character for character in normalized if character.isalnum())
    return compact or None


def normalize_vendor_name(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = unicodedata.normalize("NFKC", str(value)).casefold()
    words = []
    current = []
    for character in normalized:
        if character.isalnum():
            current.append(character)
        elif current:
            words.append("".join(current))
            current = []
    if current:
        words.append("".join(current))
    return " ".join(words) or None


def normalize_vendor_gstin(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = "".join(
        character
        for character in unicodedata.normalize("NFKC", str(value)).upper()
        if not character.isspace()
    )
    return normalized or None


def gstin_is_valid(value: str | None) -> bool:
    return bool(value and GSTIN_PATTERN.fullmatch(value))


def normalized_identity_fields(invoice_data: dict) -> dict:
    return {
        "invoice_number_normalized": normalize_invoice_number(invoice_data.get("invoice_number")),
        "invoice_number_compact": normalize_invoice_number_compact(invoice_data.get("invoice_number")),
        "vendor_name_normalized": normalize_vendor_name(invoice_data.get("vendor_name")),
        "vendor_gstin_normalized": normalize_vendor_gstin(invoice_data.get("vendor_gstin")),
    }


def detect_duplicate_candidates(
    db: Session,
    invoice_data: dict,
    exclude_invoice_id: int | None = None,
) -> dict:
    incoming = normalized_identity_fields(invoice_data)
    invoice_number = incoming["invoice_number_normalized"]
    if not invoice_number:
        return {
            "classification": "no_duplicate",
            "matches": [],
            "message": "An invoice number is needed to check for duplicates.",
        }

    incoming_compact = normalize_invoice_number_compact(invoice_data.get("invoice_number"))
    matches = []
    invoice_match_filter = InvoiceRecord.invoice_number_normalized == invoice_number
    if incoming_compact:
        invoice_match_filter = invoice_match_filter | (
            InvoiceRecord.invoice_number_compact == incoming_compact
        )
    query = db.query(InvoiceRecord).filter(invoice_match_filter)
    query = query.filter(InvoiceRecord.archived_at.is_(None))
    if exclude_invoice_id is not None:
        query = query.filter(InvoiceRecord.id != exclude_invoice_id)

    for candidate in query.all():
        candidate_number = candidate.invoice_number_normalized or normalize_invoice_number(
            candidate.invoice_number
        )
        if not candidate_number:
            continue
        candidate_compact = normalize_invoice_number_compact(candidate_number)
        exact_number = candidate_number == invoice_number
        compact_number = bool(
            incoming_compact
            and candidate_compact
            and incoming_compact == candidate_compact
        )
        if not exact_number and not compact_number:
            continue

        incoming_gstin = incoming["vendor_gstin_normalized"]
        candidate_gstin = candidate.vendor_gstin_normalized or normalize_vendor_gstin(
            candidate.vendor_gstin
        )
        incoming_name = incoming["vendor_name_normalized"]
        candidate_name = candidate.vendor_name_normalized or normalize_vendor_name(
            candidate.vendor_name
        )

        if incoming_gstin and candidate_gstin:
            if incoming_gstin != candidate_gstin:
                # A different nonempty GSTIN must never merge two vendor identities.
                continue
            if gstin_is_valid(incoming_gstin) and gstin_is_valid(candidate_gstin):
                classification = "confirmed_duplicate" if exact_number else "possible_duplicate"
                evidence = ["vendor_gstin_match", "invoice_number_exact" if exact_number else "invoice_number_punctuation_variant"]
            elif incoming_name and candidate_name and incoming_name == candidate_name:
                classification = "possible_duplicate"
                evidence = ["vendor_name_match_with_unverified_gstin", "invoice_number_exact" if exact_number else "invoice_number_punctuation_variant"]
            else:
                continue
        elif incoming_name and candidate_name and incoming_name == candidate_name:
            classification = "possible_duplicate"
            evidence = ["vendor_name_match_without_two_gstins", "invoice_number_exact" if exact_number else "invoice_number_punctuation_variant"]
        else:
            continue

        matches.append({
            "invoice_id": candidate.id,
            "invoice_number": candidate.invoice_number,
            "vendor_name": candidate.vendor_name,
            "vendor_gstin": candidate.vendor_gstin,
            "classification": classification,
            "evidence": evidence,
            "submission_status": candidate.submission_status,
            "submission_in_progress": candidate.submission_in_progress,
        })

    matches.sort(key=lambda item: (item["classification"] != "confirmed_duplicate", item["invoice_id"]))
    classification = (
        "confirmed_duplicate"
        if any(match["classification"] == "confirmed_duplicate" for match in matches)
        else "possible_duplicate" if matches else "no_duplicate"
    )
    message = {
        "confirmed_duplicate": "A saved invoice has the same invoice number and vendor GSTIN.",
        "possible_duplicate": "A saved invoice may match. Review it before finance submission.",
        "no_duplicate": "No matching saved invoice was found.",
    }[classification]
    return {"classification": classification, "matches": matches, "message": message}


def duplicate_review_matches_current(record: InvoiceRecord, duplicate_check: dict) -> bool:
    if (
        record.duplicate_review_decision != "not_duplicate"
        or duplicate_check["classification"] != "possible_duplicate"
    ):
        return False
    reviewed_ids = sorted(record.duplicate_reviewed_candidate_ids or [])
    previous_matches = record.duplicate_matches or []
    current_matches = duplicate_check["matches"]

    def evidence_signature(match: dict) -> tuple:
        return (
            match["invoice_id"],
            match.get("invoice_number"),
            match.get("vendor_name"),
            match.get("vendor_gstin"),
            match.get("classification"),
            tuple(match.get("evidence") or []),
        )

    previous_signatures = sorted(evidence_signature(match) for match in previous_matches)
    current_signatures = sorted(evidence_signature(match) for match in current_matches)
    current_ids = sorted(match["invoice_id"] for match in current_matches)
    return bool(current_ids) and reviewed_ids == current_ids and previous_signatures == current_signatures
