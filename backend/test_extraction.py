
from invoice_extraction import extract_invoice_fields


sample_ocr_results = [
    {"text": "ABC TECHNOLOGIES", "confidence": 0.975},
    {"text": "TAX INVOICE", "confidence": 1.0},
    {"text": "Invoice Number: INV-2026-001", "confidence": 0.994},
    {"text": "Invoice Date: 24-11-2026", "confidence": 0.990},
    {"text": "Vendor GSTIN: 33ABCDE1234F1Z5", "confidence": 0.998},
    {"text": "Customer: XYZ Solutions", "confidence": 0.998},
    {"text": "Subtotal:", "confidence": 1.0},
    {"text": "10000", "confidence": 1.0},
    {"text": "CGST (9%):", "confidence": 0.999},
    {"text": "900", "confidence": 1.0},
    {"text": "SGST (9%):", "confidence": 0.999},
    {"text": "900", "confidence": 1.0},
    {"text": "Total Amount:", "confidence": 1.0},
    {"text": "11800", "confidence": 1.0}
]


result = extract_invoice_fields(sample_ocr_results)

print("\n========== STRUCTURED INVOICE ==========")

for field, value in result.items():
    print(f"{field}: {value}")

print("\nExtraction completed!")
