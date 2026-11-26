from datetime import datetime
from decimal import Decimal
from typing import Any

from models import InvoiceAuditEvent, InvoiceRecord


def json_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def add_audit_event(
    db,
    record: InvoiceRecord,
    event_type: str,
    description: str,
    details: dict[str, Any] | None = None,
) -> InvoiceAuditEvent:
    event = InvoiceAuditEvent(
        invoice_id=record.id,
        event_type=event_type,
        description=description,
        details=details or {},
    )
    db.add(event)
    return event


def changed_field_values(before: dict, after: dict) -> dict[str, dict[str, Any]]:
    changes = {}
    for field, new_value in after.items():
        old_value = before.get(field)
        if isinstance(old_value, (int, float, Decimal)) and not isinstance(old_value, bool):
            try:
                same = Decimal(str(old_value)) == Decimal(str(new_value))
            except Exception:
                same = old_value == new_value
        else:
            same = old_value == new_value
        if not same:
            changes[field] = {"old": json_value(old_value), "new": json_value(new_value)}
    return changes
