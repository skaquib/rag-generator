"""Input validation shared by the API and web UI: upload limits, filename sanitising,
and question limits. Limits come from the typed settings in config.py."""

from __future__ import annotations

import re
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .config import get_settings
from .loaders import SUPPORTED_EXTENSIONS


class UploadError(ValueError):
    pass


def safe_filename(name: str) -> str:
    """Strip directories and unusual characters so an upload can't escape its temp dir."""
    base = Path(name.replace("\\", "/")).name
    base = re.sub(r"[^A-Za-z0-9._ -]+", "_", base).strip(" .")
    if not base:
        raise UploadError("Invalid file name")
    return base[:150]


def validate_upload(name: str, size: int) -> str:
    s = get_settings()
    clean = safe_filename(name)
    ext = Path(clean).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise UploadError(f"Unsupported file type '{ext}'. Allowed: {', '.join(sorted(SUPPORTED_EXTENSIONS))}")
    if size > s.max_upload_mb * 1024 * 1024:
        raise UploadError(f"{clean} is larger than the {s.max_upload_mb:g} MB limit")
    if size == 0:
        raise UploadError(f"{clean} is empty")
    return clean


def validate_question(question: str) -> str:
    q = (question or "").strip()
    if not q:
        raise ValueError("Question must not be empty")
    limit = get_settings().max_question_chars
    if len(q) > limit:
        raise ValueError(f"Question is longer than {limit} characters")
    return q


@contextmanager
def staged_uploads(files: list[tuple[str, bytes]]):
    """Write validated uploads to a private temp dir; yields (paths, display_names) and cleans up."""
    if not files:
        raise UploadError("No files uploaded")
    max_files = get_settings().max_files
    if len(files) > max_files:
        raise UploadError(f"At most {max_files} files per upload")
    with tempfile.TemporaryDirectory(prefix="rag_upload_") as tmp:
        paths, names = [], {}
        for i, (name, data) in enumerate(files):
            clean = validate_upload(name, len(data))
            # prefix with an index so two uploads with the same name can't overwrite each other
            path = Path(tmp) / f"{i}_{clean}"
            path.write_bytes(data)
            paths.append(path)
            names[str(path)] = clean
        yield paths, names
