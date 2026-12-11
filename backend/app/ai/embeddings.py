"""Local feature-hashing embedder (unigrams + bigrams, signed hashing, L2-normalised).

It needs no model download and no network, so bid text never leaves the deployment to be embedded. The vectors
go into pgvector; swapping in a neural embedder only means changing `embed` and EMBEDDING_DIM.
"""

import hashlib
import math
import re

from app.models import EMBEDDING_DIM

_TOKEN = re.compile(r"[a-z0-9]+")
_STOP = {"the", "a", "an", "of", "and", "or", "to", "in", "for", "on", "is", "be", "by", "with", "as", "at", "shall",
         "should", "must", "are", "this", "that", "from", "it", "its", "will", "has", "have", "any", "all"}


def _tokens(text: str) -> list[str]:
    words = [w for w in _TOKEN.findall(text.lower()) if w not in _STOP]
    return words + [f"{a}_{b}" for a, b in zip(words, words[1:], strict=False)]


def embed(text: str) -> list[float]:
    vec = [0.0] * EMBEDDING_DIM
    for token in _tokens(text):
        h = int.from_bytes(hashlib.blake2b(token.encode(), digest_size=8).digest(), "little")
        vec[h % EMBEDDING_DIM] += 1.0 if (h >> 63) & 1 == 0 else -1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=False))


def chunk_pages(pages: list[str], max_chars: int = 700) -> list[tuple[int, str]]:
    """Split each page into paragraph-sized passages, keeping the page number for citations."""
    out: list[tuple[int, str]] = []
    for page_no, text in enumerate(pages, start=1):
        buffer = ""
        for para in re.split(r"\n\s*\n|\n(?=\d+\.)", text or ""):
            para = " ".join(para.split())
            if not para:
                continue
            if len(buffer) + len(para) + 1 > max_chars and buffer:
                out.append((page_no, buffer))
                buffer = ""
            buffer = f"{buffer} {para}".strip()
        if buffer:
            out.append((page_no, buffer))
    return out
