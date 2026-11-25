
from invoice_extraction import extract_invoice_fields
from invoice_validation import validate_invoice


sample_ocr_results = [
    {"text": "ABC TECHNOLOGIES", "confidence": 0.975},
    {"text": "Invoice Number: INV-2026-001", "confidence": 0.994},
    {"text": "Invoice Date: 24-11-2026", "confidence": 0.990},
    {"text": "Vendor GSTIN: 33ABCDE1234F1Z5", "confidence": 0.998},
    {"text": "Customer: XYZ Solutions", "confidence": 0.998},
    {"text": "Subtotal: 10000", "confidence": 1.0},
    {"text": "CGST: 900", "confidence": 1.0},
    {"text": "SGST: 900", "confidence": 1.0},
    {"text": "Total Amount: 11800", "confidence": 1.0}
]


invoice = extract_invoice_fields(sample_ocr_results)

validation_result = validate_invoice(invoice)

print("\n========== VALIDATION RESULT ==========")
print(validation_result)
