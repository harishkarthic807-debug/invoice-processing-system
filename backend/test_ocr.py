from paddleocr import PaddleOCR

print("Initializing OCR...", flush=True)

ocr = PaddleOCR(
    lang="en",
    use_doc_orientation_classify=False,
    use_doc_unwarping=False,
    use_textline_orientation=False
)

print("Reading invoice...", flush=True)

results = ocr.predict("sample_invoice.jpg")

for result in results:
    data = result.json
    invoice_data = data.get("res", data)

    texts = invoice_data.get("rec_texts", [])
    scores = invoice_data.get("rec_scores", [])

    print("\n========== OCR RESULTS ==========")

    for text, score in zip(texts, scores):
        print(f"{text} | Confidence: {score:.3f}")

    print("\n========== OCR COMPLETED ==========")