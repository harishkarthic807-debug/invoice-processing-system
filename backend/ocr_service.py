
from paddleocr import PaddleOCR

print("Loading PaddleOCR model...")

ocr = PaddleOCR(
    lang="en",
    use_doc_orientation_classify=False,
    use_doc_unwarping=False,
    use_textline_orientation=False
)

print("PaddleOCR ready!")


def extract_text(file_path: str):
    results = ocr.predict(file_path)

    extracted_data = []

    for result in results:
        data = result.json
        invoice_data = data.get("res", data)

        texts = invoice_data.get("rec_texts", [])
        scores = invoice_data.get("rec_scores", [])

        for text, score in zip(texts, scores):
            extracted_data.append({
                "text": text,
                "confidence": round(float(score), 3)
            })

    return extracted_data
