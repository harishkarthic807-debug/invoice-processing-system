
from invoice_schema import InvoiceData

invoice = InvoiceData(
    invoice_number="INV-2026-001",
    invoice_date="2026-11-24",
    vendor_name="ABC TECHNOLOGIES",
    vendor_gstin="33ABCDE1234F1Z5",
    customer_name="XYZ Solutions",
    subtotal=10000,
    cgst=900,
    sgst=900,
    igst=None,
    total_amount=11800
)

print(invoice.model_dump())
