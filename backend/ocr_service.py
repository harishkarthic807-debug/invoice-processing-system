
import platform
import tempfile
from threading import Lock
from pathlib import Path

from PIL import Image, ImageOps

APPLE_SILICON_OCR_MAX_SIDE = 1296
_ocr = None
_ocr_lock = Lock()


def _predict_with_ocr(file_path: str):
    global _ocr
    with _ocr_lock:
        if _ocr is None:
            from paddleocr import PaddleOCR

            print("Loading PaddleOCR model...", flush=True)
            _ocr = PaddleOCR(
                lang="en",
                device="cpu",
                use_doc_orientation_classify=False,
                use_doc_unwarping=False,
                use_textline_orientation=False,
            )
            print("PaddleOCR ready!", flush=True)
        return _ocr.predict(file_path)


def _predict_safely(file_path: str):
    # Paddle's native CPU runtime can segfault on large images on Apple Silicon.
    # Keep the original upload intact and resize only the temporary OCR input.
    is_apple_silicon = platform.system() == "Darwin" and platform.machine().lower() in {"arm64", "aarch64"}
    if not is_apple_silicon:
        return _predict_with_ocr(file_path)

    with Image.open(file_path) as source_image:
        if max(source_image.size) <= APPLE_SILICON_OCR_MAX_SIDE:
            return _predict_with_ocr(file_path)

        image = ImageOps.exif_transpose(source_image).convert("RGB")
        image.thumbnail(
            (APPLE_SILICON_OCR_MAX_SIDE, APPLE_SILICON_OCR_MAX_SIDE),
            Image.Resampling.LANCZOS,
        )
        with tempfile.TemporaryDirectory(prefix="invoice-ocr-") as temporary_directory:
            prepared_path = Path(temporary_directory) / "prepared.png"
            image.save(prepared_path, format="PNG")
            return _predict_with_ocr(str(prepared_path))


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
