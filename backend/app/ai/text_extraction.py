"""PDF / image text extraction. Native text layer first; Tesseract OCR only for pages without one."""

import functools
import io
import logging
import re
from dataclasses import dataclass, field

import fitz  # PyMuPDF

log = logging.getLogger(__name__)

_MIN_NATIVE_CHARS = 20
_IMAGE_TYPES = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg"}


class UnreadableDocument(Exception):
    pass


@functools.cache
def tesseract_available() -> bool:
    try:
        import pytesseract
        pytesseract.get_tesseract_version()
        return True
    except Exception:  # binary missing or not on PATH
        return False


@dataclass
class DocumentText:
    pages: list[str]
    ocr_used: bool
    _doc: fitz.Document = field(repr=False)
    _ocr_pages: set[int] = field(default_factory=set, repr=False)
    # page -> [(word, confidence 0-100)] for OCR pages, in reading order
    ocr_words: dict[int, list[tuple[str, float]]] = field(default_factory=dict, repr=False)

    def locate(self, page: int | None, value: str) -> list[float] | None:
        """Bounding box [x0, y0, x1, y1] of the value on its page, for evidence deep-links (text-layer pages only)."""
        if page is None or page < 1 or page > len(self._doc) or page in self._ocr_pages:
            return None
        hits = self._doc[page - 1].search_for(value)
        if not hits:
            return None
        r = hits[0]
        return [round(r.x0, 1), round(r.y0, 1), round(r.x1, 1), round(r.y1, 1)]

    @property
    def ocr_pages(self) -> set[int]:
        return set(self._ocr_pages)

    @property
    def signed(self) -> bool:
        """True when the PDF carries a signature field (a T2 candidate; certificate validation is out of scope)."""
        if not self._doc.is_pdf:
            return False
        for page in self._doc:
            for widget in page.widgets() or []:
                if widget.field_type == fitz.PDF_WIDGET_TYPE_SIGNATURE:
                    return True
        return False

    def close(self) -> None:
        self._doc.close()


def extract_text(data: bytes, filename: str) -> DocumentText:
    suffix = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    try:
        doc = fitz.open(stream=data, filetype=_IMAGE_TYPES.get(suffix, "pdf"))
    except Exception as exc:
        raise UnreadableDocument(f"Cannot open {filename}: {exc}") from exc

    pages: list[str] = []
    ocr_pages: set[int] = set()
    ocr_words: dict[int, list[tuple[str, float]]] = {}
    for number, page in enumerate(doc, start=1):
        text = page.get_text("text") if doc.is_pdf else ""
        if len(text.strip()) < _MIN_NATIVE_CHARS:
            result = _ocr(page)
            if result is not None:
                text, words = result if isinstance(result, tuple) else (result, [])
                ocr_pages.add(number)
                if words:
                    ocr_words[number] = words
        pages.append(text)

    return DocumentText(pages, bool(ocr_pages), doc, ocr_pages, ocr_words)


def _ocr(page: fitz.Page) -> tuple[str, list[tuple[str, float]]] | None:
    """OCR one page. Returns the text (one line per OCR line) and every word with Tesseract's confidence."""
    if not tesseract_available():
        log.warning("Page %s has no text layer and Tesseract is not installed; skipping OCR", page.number + 1)
        return None
    import pytesseract
    from PIL import Image

    pix = page.get_pixmap(dpi=200)
    image = Image.open(io.BytesIO(pix.tobytes("png")))
    data = pytesseract.image_to_data(image, lang="eng", output_type=pytesseract.Output.DICT)
    lines: dict[tuple[int, int, int], list[str]] = {}
    words: list[tuple[str, float]] = []
    for i, word in enumerate(data["text"]):
        word = (word or "").strip()
        conf = float(data["conf"][i])
        if not word or conf < 0:
            continue
        lines.setdefault((data["block_num"][i], data["par_num"][i], data["line_num"][i]), []).append(word)
        words.append((word, conf))
    return "\n".join(" ".join(ws) for ws in lines.values()), words


def _tokens(text: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9]+", text.upper())


def ocr_confidence(words: list[tuple[str, float]] | None, source: str) -> float | None:
    """Lowest OCR confidence (0-100) among the words a value was read from; None when it cannot be told.

    `source` is the text the extractor matched; parts joined by " | " are looked up separately. A part whose words
    are not found in order is looked up token by token, and only if nothing matches does it use the page median.
    """
    if not words:
        return None
    flat = [(t, conf) for word, conf in words for t in _tokens(word)]
    if not flat:
        return None
    confs = sorted(c for _, c in flat)
    median = confs[len(confs) // 2]
    lowest = 100.0
    for part in source.split(" | "):
        want = _tokens(part)
        if not want:
            continue
        found = None
        for i in range(len(flat) - len(want) + 1):
            if all(flat[i + k][0] == want[k] for k in range(len(want))):
                found = min(flat[i + k][1] for k in range(len(want)))
                break
        if found is None:  # not in order: take each distinctive token (has a digit, or 4+ letters) on its own
            hits = [next((c for t, c in flat if t == w), None) for w in want if re.search(r"\d", w) or len(w) >= 4]
            hits = [c for c in hits if c is not None]
            found = min(hits) if hits else median
        lowest = min(lowest, found)
    return lowest
