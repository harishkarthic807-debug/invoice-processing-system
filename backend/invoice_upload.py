"""Safe validation and OCR support for uploaded invoice documents."""

import math
import os
import re
import tempfile
import warnings
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image, UnidentifiedImageError

from ocr_service import extract_text


MAX_UPLOAD_SIZE_BYTES = 20 * 1024 * 1024
MAX_PDF_PAGES = 20
MAX_IMAGE_PIXELS = 30_000_000
MAX_RENDERED_PAGE_PIXELS = 12_000_000
PDF_RENDER_SCALE = 2.0
UPLOAD_CHUNK_SIZE = 1024 * 1024

EXTENSION_TO_KIND = {
    ".pdf": "pdf",
    ".png": "png",
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
}

KIND_TO_MIME_TYPES = {
    "pdf": {"application/pdf"},
    "png": {"image/png"},
    "jpeg": {"image/jpeg", "image/jpg", "image/pjpeg"},
}


class UploadValidationError(ValueError):
    """The uploaded file is not an allowed, readable invoice document."""


class DocumentProcessingError(RuntimeError):
    """A supported document could not be rendered or read by OCR."""


class PasswordProtectedPdfError(UploadValidationError):
    """The PDF is encrypted and cannot be read without a password."""


def detect_and_validate_upload(file_path: str | Path, filename: str, content_type: str | None) -> str:
    """Validate extension, MIME type, file signature, and image structure."""
    extension = Path(filename).suffix.lower()
    expected_kind = EXTENSION_TO_KIND.get(extension)
    if expected_kind is None:
        raise UploadValidationError("Unsupported file type. Choose a PDF, PNG, JPG, or JPEG invoice.")

    with open(file_path, "rb") as uploaded_file:
        header = uploaded_file.read(8)

    if header.startswith(b"%PDF-"):
        detected_kind = "pdf"
    elif header.startswith(b"\x89PNG\r\n\x1a\n"):
        detected_kind = "png"
    elif header.startswith(b"\xff\xd8\xff"):
        detected_kind = "jpeg"
    else:
        raise UploadValidationError("The file content does not match a supported PDF or image format.")

    if detected_kind != expected_kind:
        raise UploadValidationError("The file extension does not match its content. Rename or re-export the file and try again.")

    declared_mime = (content_type or "").split(";", 1)[0].strip().lower()
    accepted_mime_types = KIND_TO_MIME_TYPES[detected_kind]
    if declared_mime and declared_mime != "application/octet-stream" and declared_mime not in accepted_mime_types:
        raise UploadValidationError("The file MIME type does not match its content. Choose a valid PDF, PNG, JPG, or JPEG file.")

    if detected_kind != "pdf":
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(file_path) as image:
                    if image.format not in {"PNG", "JPEG"}:
                        raise UploadValidationError("The uploaded image is not a supported PNG or JPEG image.")
                    if image.width * image.height > MAX_IMAGE_PIXELS:
                        raise UploadValidationError("The image is too large to process safely.")
                    image.verify()
        except UploadValidationError:
            raise
        except (Image.DecompressionBombError, Image.DecompressionBombWarning):
            raise UploadValidationError("The image is too large to process safely.") from None
        except (UnidentifiedImageError, OSError, ValueError):
            raise UploadValidationError("The image is damaged or unreadable. Choose a valid PNG or JPEG image.") from None

    return detected_kind


def _open_pdf(file_path: str | Path):
    try:
        return pdfium.PdfDocument(str(file_path))
    except pdfium.PdfiumError as error:
        message = str(error).lower()
        with open(file_path, "rb") as uploaded_file:
            pdf_header = uploaded_file.read(MAX_UPLOAD_SIZE_BYTES)
        if "password" in message or "encrypt" in message or re.search(rb"/Encrypt\b", pdf_header):
            raise PasswordProtectedPdfError("This PDF is password-protected. Remove the password and upload it again.") from None
        if re.search(rb"/Type\s*/Pages\b", pdf_header) and re.search(rb"/Count\s+0\b", pdf_header):
            raise UploadValidationError("This PDF contains no pages.") from None
        raise UploadValidationError("The PDF is corrupted or cannot be opened.") from None
    except (OSError, ValueError):
        raise UploadValidationError("The PDF is corrupted or cannot be opened.") from None


def _render_pdf_page(document, page_index: int, output_path: str) -> None:
    page_number = page_index + 1
    page = None
    try:
        page = document[page_index]
        width, height = page.get_size()
        if not math.isfinite(width) or not math.isfinite(height) or width <= 0 or height <= 0:
            raise DocumentProcessingError(f"PDF page {page_number} has invalid dimensions.")
        scale = min(PDF_RENDER_SCALE, math.sqrt(MAX_RENDERED_PAGE_PIXELS / (width * height)))
        bitmap = page.render(scale=scale, rotation=0)
        try:
            bitmap.to_pil().save(output_path, format="PNG")
        finally:
            bitmap.close()
    except DocumentProcessingError:
        raise
    except Exception:
        raise DocumentProcessingError(f"PDF page {page_number} could not be rendered for OCR.") from None
    finally:
        if page is not None:
            page.close()


def extract_document_text(file_path: str | Path, document_kind: str) -> list[dict]:
    """Run OCR once per image/page and return ordered OCR text for one extraction call."""
    if document_kind != "pdf":
        return [
            {**line, "page_number": 1}
            for line in extract_text(str(file_path))
            if isinstance(line, dict)
        ]

    document = _open_pdf(file_path)
    with document:
        page_count = len(document)
        if page_count == 0:
            raise UploadValidationError("This PDF contains no pages.")
        if page_count > MAX_PDF_PAGES:
            raise UploadValidationError(f"This PDF has {page_count} pages. The limit is {MAX_PDF_PAGES} pages.")

        combined_text = []
        with tempfile.TemporaryDirectory(prefix="invoice-pdf-pages-") as page_directory:
            for page_index in range(page_count):
                page_number = page_index + 1
                page_path = os.path.join(page_directory, f"page-{page_number}.png")
                _render_pdf_page(document, page_index, page_path)
                combined_text.append({
                    "text": f"--- Page {page_number} ---",
                    "confidence": 1.0,
                    "page_number": page_number,
                    "page_marker": True,
                })
                try:
                    page_text = extract_text(page_path)
                except Exception:
                    raise DocumentProcessingError(f"OCR could not read PDF page {page_number}.") from None
                finally:
                    try:
                        os.unlink(page_path)
                    except FileNotFoundError:
                        pass

                if isinstance(page_text, list) and any(
                    isinstance(item, dict) and item.get("text") for item in page_text
                ):
                    combined_text.extend(
                        {**item, "page_number": page_number}
                        for item in page_text
                        if isinstance(item, dict)
                    )

    if not any(
        isinstance(item, dict)
        and item.get("text")
        and not item.get("page_marker")
        for item in combined_text
    ):
        raise DocumentProcessingError("No readable text was found in the document. Upload a clearer invoice.")
    return combined_text
