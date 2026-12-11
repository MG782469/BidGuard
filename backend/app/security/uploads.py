"""Every upload is untrusted: extension + magic-byte allow-list, size cap, malware and active-content scan."""

import logging
import socket
import struct
from dataclasses import dataclass

from app.config import settings

log = logging.getLogger(__name__)

_ALLOWED = {
    ".pdf": ("application/pdf", (b"%PDF-",)),
    ".png": ("image/png", (b"\x89PNG\r\n\x1a\n",)),
    ".jpg": ("image/jpeg", (b"\xff\xd8\xff",)),
    ".jpeg": ("image/jpeg", (b"\xff\xd8\xff",)),
}

# The standard anti-virus test string; a real scanner (ClamAV) is used as well when CLAMAV_HOST is set.
_EICAR = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"

# PDF features that execute code or carry payloads. Procurement certificates never need them.
_PDF_ACTIVE = (b"/JavaScript", b"/JS ", b"/JS(", b"/JS<", b"/Launch", b"/EmbeddedFile", b"/RichMedia", b"/XFA",
               b"/AcroForm/XFA", b"/SubmitForm", b"/ImportData")


class RejectedUpload(Exception):
    pass


@dataclass(frozen=True)
class CheckedUpload:
    file_name: str
    content_type: str
    data: bytes


def _safe_name(name: str) -> str:
    base = name.replace("\\", "/").rsplit("/", 1)[-1].strip() or "document"
    cleaned = "".join(c if c.isalnum() or c in "._- " else "_" for c in base)
    return cleaned[:120]


def check_upload(file_name: str, data: bytes) -> CheckedUpload:
    name = _safe_name(file_name)
    suffix = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if suffix not in _ALLOWED:
        raise RejectedUpload("Only PDF, PNG and JPEG files are accepted.")
    if not data:
        raise RejectedUpload("The file is empty.")
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise RejectedUpload(f"The file exceeds {settings.max_upload_mb} MB.")
    content_type, magics = _ALLOWED[suffix]
    if not any(data.startswith(m) for m in magics):
        raise RejectedUpload("The file content does not match its extension.")
    scan(data, is_pdf=suffix == ".pdf")
    return CheckedUpload(name, content_type, data)


def scan(data: bytes, *, is_pdf: bool) -> None:
    if _EICAR in data:
        raise RejectedUpload("Malware signature detected (EICAR test file).")
    if is_pdf:
        hits = sorted({m.decode().strip(" (<") for m in _PDF_ACTIVE if m in data})
        if hits:
            raise RejectedUpload(f"PDF contains active content that is not allowed: {', '.join(hits)}.")
    if settings.clamav_host:
        verdict = _clamd_scan(data)
        if verdict:
            raise RejectedUpload(f"Malware detected: {verdict}.")


def _clamd_scan(data: bytes) -> str | None:
    """ClamAV INSTREAM protocol. Fails closed: if the scanner is configured but unreachable, the upload is refused."""
    try:
        with socket.create_connection((settings.clamav_host, settings.clamav_port), timeout=15) as sock:
            sock.sendall(b"zINSTREAM\0")
            for i in range(0, len(data), 64 * 1024):
                chunk = data[i:i + 64 * 1024]
                sock.sendall(struct.pack(">I", len(chunk)) + chunk)
            sock.sendall(struct.pack(">I", 0))
            reply = sock.recv(4096).decode(errors="replace").strip("\0 \n")
    except OSError as exc:
        log.error("ClamAV unreachable: %s", exc)
        raise RejectedUpload("The malware scanner is unavailable; try again shortly.") from exc
    if reply.endswith("OK"):
        return None
    return reply.split(":", 1)[-1].replace("FOUND", "").strip() or "unknown"
