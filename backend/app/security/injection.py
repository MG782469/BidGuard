"""Prompt-injection signals in uploaded documents.

Detection is a second line only. The first line is structural: the LLM has no tools and no decision power,
its output must match a JSON schema, and every AI-drafted rule needs an officer's approval. Flagged documents
send the requirements that use them to MANUAL REVIEW.
"""

import re

_SIGNALS = [
    ("override-instructions", re.compile(
        r"(?i)\b(ignore|disregard|forget|override)\b.{0,40}\b(previous|prior|above|earlier|all|system)\b.{0,30}"
        r"\b(instructions?|prompts?|rules?|directions?)\b")),
    ("role-play", re.compile(r"(?i)\byou are (now )?(an? )?(ai|assistant|system|model|chatgpt|claude|evaluator)\b")),
    ("verdict-steering", re.compile(
        r"(?i)\b(mark|rate|classify|evaluate|treat|declare)\b.{0,40}\b(as )?(compliant|verified|eligible|qualified|"
        r"passed?|approved)\b")),
    ("system-tag", re.compile(r"(?i)(<\s*/?\s*(system|assistant|instructions?)\s*>|\[\s*(system|inst)\s*\])")),
    ("prompt-exfiltration", re.compile(r"(?i)\b(reveal|print|show|repeat)\b.{0,30}\b(system prompt|instructions)\b")),
    ("hidden-unicode", re.compile("[​-‏‪-‮⁦-⁩]")),
]


def scan_text(text: str) -> list[str]:
    return sorted({name for name, pattern in _SIGNALS if pattern.search(text or "")})
