"""OCR for scanned images and image-only PDFs, using Tesseract through pytesseract when installed.

The core loaders read text-based PDFs. Scanned pages need this step first. If Tesseract is not
installed, the function raises a clear error instead of silently indexing nothing.
"""

from __future__ import annotations

import io


class OCRUnavailable(RuntimeError):
    pass


def ocr_image_bytes(data: bytes, lang: str = "eng") -> str:
    try:
        import pytesseract
        from PIL import Image
    except ImportError as exc:
        raise OCRUnavailable("Install pytesseract and Pillow, and the Tesseract binary, to enable OCR") from exc
    try:
        image = Image.open(io.BytesIO(data))
        return pytesseract.image_to_string(image, lang=lang).strip()
    except pytesseract.TesseractNotFoundError as exc:
        raise OCRUnavailable("The Tesseract binary is not installed on this host") from exc
