"""Uploading and reading documents. Text extraction is cached by content hash, so jobs are idempotent."""

from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.ai.text_extraction import extract_text
from app.models import Document, ExtractionCache, new_id
from app.security.crypto import sha256_hex
from app.security.injection import scan_text
from app.security.uploads import check_upload
from app.services import storage


@dataclass
class DocumentText:
    pages: list[str]
    ocr_pages: list[int]
    signed: bool
    ocr_words: dict[int, list[tuple[str, float]]] = field(default_factory=dict)


def store(db: Session, *, file_name: str, data: bytes, uploaded_by: str | None, tender_id: str | None = None,
          bid_id: str | None = None, org_id: str | None = None, doc_type: str | None = None) -> Document:
    checked = check_upload(file_name, data)
    doc_id = new_id()
    key = f"{'tenders' if bid_id is None else 'bids'}/{bid_id or tender_id}/{doc_id}"
    storage.put(key, checked.data)
    doc = Document(id=doc_id, tender_id=tender_id, bid_id=bid_id, org_id=org_id, file_name=checked.file_name,
                   content_type=checked.content_type, size_bytes=len(checked.data), sha256=sha256_hex(checked.data),
                   storage_key=key, doc_type=(doc_type or None), uploaded_by=uploaded_by)
    db.add(doc)
    db.flush()
    return doc


def read_text(db: Session, doc: Document) -> DocumentText:
    cached = db.get(ExtractionCache, (doc.sha256, "text"))
    if cached is None:
        data = storage.get(doc.storage_key)
        parsed = extract_text(data, doc.file_name)  # raises UnreadableDocument
        try:
            result = {"pages": parsed.pages, "ocrPages": sorted(parsed.ocr_pages), "signed": parsed.signed,
                      "ocrWords": {str(k): [[w, c] for w, c in v] for k, v in parsed.ocr_words.items()}}
        finally:
            parsed.close()
        cached = ExtractionCache(sha256=doc.sha256, kind="text", result=result)
        db.add(cached)
        db.flush()
    r = cached.result
    doc.ocr_used = bool(r["ocrPages"])
    doc.signed = bool(r["signed"])
    doc.injection_flags = scan_text("\n".join(r["pages"])) or None
    words = {int(k): [(w, float(c)) for w, c in v] for k, v in (r.get("ocrWords") or {}).items()}
    return DocumentText(r["pages"], r["ocrPages"], r["signed"], words)


def locate(db: Session, doc: Document, page: int | None, value: str) -> list[float] | None:
    """Bounding box of a value for the evidence viewer (text-layer pages only)."""
    if page is None:
        return None
    import fitz

    data = storage.get(doc.storage_key)
    try:
        pdf = fitz.open(stream=data, filetype="pdf" if doc.content_type == "application/pdf" else "png")
    except Exception:
        return None
    try:
        if page < 1 or page > len(pdf):
            return None
        hits = pdf[page - 1].search_for(value)
        if not hits:
            return None
        r = hits[0]
        return [round(r.x0, 1), round(r.y0, 1), round(r.x1, 1), round(r.y1, 1)]
    finally:
        pdf.close()
