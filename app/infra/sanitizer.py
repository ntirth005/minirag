"""Validation of uploaded files and extraction of their text."""

import io
import re

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from app.infra.errors import InputError

# Vercel rejects request bodies over 4.5 MB, so 4 MB is close to the ceiling.
MAX_FILE_BYTES = 4 * 1024 * 1024
# About 37k tokens; ingest has to finish inside the 60 s function limit.
MAX_TEXT_CHARS = 150_000
MAX_PDF_PAGES = 75
MIN_PDF_CHARS = 20
ALLOWED_EXTENSIONS = (".txt", ".md", ".pdf")


def safe_filename(name: str) -> str:
    """Strip any path and control characters; the name is only used as a display label."""
    base = re.split(r"[\\/]", name)[-1]
    return re.sub(r"[\x00-\x1f\x7f]", "", base).strip()[:160] or "upload"


def extract_pdf_text(data: bytes) -> str:
    """Extract text page by page, prefixing each page with a heading so chunks keep page provenance."""
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise InputError("ERR_UNSUPPORTED_MEDIA_TYPE", "Encrypted PDFs are not supported.")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise InputError(
                "ERR_PAYLOAD_TOO_LARGE", f"PDF has {len(reader.pages)} pages; the limit is {MAX_PDF_PAGES}."
            )
        pages = [(i, (p.extract_text() or "").strip()) for i, p in enumerate(reader.pages, start=1)]
    except PyPdfError as e:
        raise InputError("ERR_UNSUPPORTED_MEDIA_TYPE", "The file is not a readable PDF.") from e
    text = "\n\n".join(f"## Page {i}\n\n{t}" for i, t in pages if t)
    if len(re.sub(r"\s", "", "".join(t for _, t in pages))) < MIN_PDF_CHARS:
        raise InputError("ERR_PDF_NO_TEXT_LAYER", "This PDF has no extractable text (it may be a scan).")
    return text


def extract_upload(filename: str, data: bytes) -> tuple[str, str]:
    """Return (display_name, text) for an uploaded file, or raise InputError."""
    name = safe_filename(filename)
    ext = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in ALLOWED_EXTENSIONS:
        raise InputError("ERR_UNSUPPORTED_MEDIA_TYPE", "Only .txt, .md and .pdf files are supported.")
    if len(data) > MAX_FILE_BYTES:
        raise InputError(
            "ERR_PAYLOAD_TOO_LARGE", f"File exceeds the {MAX_FILE_BYTES // (1024 * 1024)} MB limit."
        )
    if ext == ".pdf":
        if not data.startswith(b"%PDF-"):
            raise InputError("ERR_UNSUPPORTED_MEDIA_TYPE", "The file content is not a PDF.")
        text = extract_pdf_text(data)
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as e:
            raise InputError("ERR_UNSUPPORTED_MEDIA_TYPE", "Text files must be UTF-8 encoded.") from e
        if "\x00" in text:
            raise InputError("ERR_UNSUPPORTED_MEDIA_TYPE", "The file looks binary, not text.")
    if len(text) > MAX_TEXT_CHARS:
        raise InputError("ERR_PAYLOAD_TOO_LARGE", f"Extracted text exceeds {MAX_TEXT_CHARS:,} characters.")
    if len(text.strip()) < 20:
        raise InputError("ERR_VALIDATION_FAILED", "The file contains too little text to index.")
    return name, text
