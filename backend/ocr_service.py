
import platform
import tempfile
from pathlib import Path

from paddleocr import PaddleOCR
from PIL import Image, ImageOps

print("Loading PaddleOCR model...")

ocr = PaddleOCR(
    lang="en",
    use_doc_orientation_classify=False,
    use_doc_unwarping=False,
    use_textline_orientation=False
)

print("PaddleOCR ready!")


APPLE_SILICON_OCR_MAX_SIDE = 1296


def _predict_safely(file_path: str):
    # Paddle's native CPU runtime can segfault on large images on Apple Silicon.
    # Keep the original upload intact and resize only the temporary OCR input.
    is_apple_silicon = platform.system() == "Darwin" and platform.machine().lower() in {"arm64", "aarch64"}
    if not is_apple_silicon:
        return ocr.predict(file_path)

    with Image.open(file_path) as source_image:
        if max(source_image.size) <= APPLE_SILICON_OCR_MAX_SIDE:
            return ocr.predict(file_path)

        image = ImageOps.exif_transpose(source_image).convert("RGB")
        image.thumbnail(
            (APPLE_SILICON_OCR_MAX_SIDE, APPLE_SILICON_OCR_MAX_SIDE),
            Image.Resampling.LANCZOS,
        )
        with tempfile.TemporaryDirectory(prefix="invoice-ocr-") as temporary_directory:
            prepared_path = Path(temporary_directory) / "prepared.png"
            image.save(prepared_path, format="PNG")
            return ocr.predict(str(prepared_path))


def extract_text(file_path: str):
    results = _predict_safely(file_path)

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
