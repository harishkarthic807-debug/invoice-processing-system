
import json
import urllib.request
import urllib.error

from invoice_schema import InvoiceData


OLLAMA_URL = "http://localhost:11434/api/chat"
MODEL_NAME = "qwen2.5:3b"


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
    "cgst": null,
    "sgst": null,
    "igst": null,
    "total_amount": null
}}

Rules:
1. Do not invent or guess missing values.
2. Use null when a value is missing or unreadable.
3. Return amounts as numbers, not strings.
4. Keep GSTIN and invoice number as strings.
5. Convert dates to YYYY-MM-DD format.
6. Do not confuse subtotal with total amount.
7. Extract only information supported by the OCR text.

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
            f"Could not connect to Ollama: {error}"
        ) from error

    except (KeyError, TypeError, ValueError) as error:
        raise RuntimeError(
            f"Invoice extraction or JSON validation failed: {error}"
        ) from error
