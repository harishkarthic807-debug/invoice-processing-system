
import json
import os
import urllib.request
import urllib.error

from invoice_schema import InvoiceData


OLLAMA_BASE_URL = (os.getenv("OLLAMA_BASE_URL") or "http://127.0.0.1:11434").strip().rstrip("/")
OLLAMA_URL = f"{OLLAMA_BASE_URL}/api/chat"
MODEL_NAME = (os.getenv("OLLAMA_MODEL") or "qwen2.5:3b").strip()


def extract_invoice_fields(ocr_results):
    """
    Convert PaddleOCR output into structured invoice data.
    """

    # Convert OCR results into readable text
    if isinstance(ocr_results, list):
        invoice_text = "\n".join(
            item["text"]
            for item in ocr_results
            if isinstance(item, dict) and item.get("text")
        )
    else:
        invoice_text = str(ocr_results)

    prompt = f"""
You are an invoice data extraction assistant.

Extract the invoice fields from the OCR text below.

Return ONLY valid JSON with these exact keys:

{{
    "invoice_number": null,
    "invoice_date": null,
    "vendor_name": null,
    "vendor_gstin": null,
    "customer_name": null,
    "subtotal": null,
    "taxable_amount": null,
    "cgst": null,
    "sgst": null,
    "igst": null,
    "total_amount": null,
    "discount": null,
    "additional_charges": null,
    "freight": null,
    "tax_rate": null,
    "tax_rate_type": null,
    "line_items": []
}}

Rules:
1. Do not invent or guess missing values.
2. Use null when a value is missing or unreadable.
3. Return amounts as numbers, not strings.
4. Keep GSTIN and invoice number as strings.
5. Convert dates to YYYY-MM-DD format.
6. Do not confuse subtotal with total amount.
7. Extract only information supported by the OCR text.
8. Extract explicit discounts, additional charges/freight, stated GST rate, and line items when legible. A line item uses description, quantity, unit_price, and amount; use null for unknown values and never infer missing amounts.
9. Set tax_rate_type to "combined" only when the source identifies a combined GST rate, or "individual" only when it identifies a component rate. Otherwise use null; do not infer rate semantics.

OCR TEXT:
{invoice_text}
"""

    payload = {
        "model": MODEL_NAME,
        "messages": [
            {
                "role": "user",
                "content": prompt
            }
        ],
        "format": "json",
        "stream": False,
        "options": {
            "temperature": 0
        }
    }

    request = urllib.request.Request(
        OLLAMA_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST"
    )

    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            result = json.loads(response.read().decode("utf-8"))

        content = result["message"]["content"]

        # Parse and validate the model's JSON
        extracted_json = json.loads(content)
        invoice = InvoiceData.model_validate(extracted_json)

        return invoice.model_dump()

    except urllib.error.URLError as error:
        raise RuntimeError(
            f"Could not connect to Ollama at {OLLAMA_BASE_URL}. Set OLLAMA_BASE_URL "
            f"and ensure model {MODEL_NAME} is available: {error}"
        ) from error

    except (KeyError, TypeError, ValueError) as error:
        raise RuntimeError(
            f"Invoice extraction or JSON validation failed: {error}"
        ) from error
