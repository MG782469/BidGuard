"""Copilot (RAG) over one bid: the tender text, this bid's documents and its requirement verdicts.

Isolation: retrieval filters by tender_id AND (tender chunk OR this bid's chunk) before the vector search, and on
PostgreSQL row-level security enforces the organisation boundary again. The copilot explains; it cannot change a
verdict.
"""

import re
from typing import Any

from sqlalchemy import and_, literal, or_, select
from sqlalchemy.orm import Session

from app.ai import gateway
from app.ai.embeddings import cosine, embed
from app.models import Bid, Chunk, Document, RequirementResult, Rule

TOP_K = 5
_WHY = re.compile(r"\b(why|reject|fail|non.?compliant|not compliant|review|problem|issue|discrepanc|missing)", re.I)
_LABEL = {"VERIFIED": "verified", "NON_COMPLIANT": "non-compliant", "DISCREPANCY": "discrepancy",
          "MANUAL_REVIEW": "needs manual review", "PENDING": "pending"}


def retrieve(db: Session, bid: Bid, question: str, k: int = TOP_K) -> list[Chunk]:
    scope = and_(Chunk.tender_id == bid.tender_id, or_(Chunk.bid_id.is_(None), Chunk.bid_id == bid.id))
    query_vec = embed(question)
    if db.get_bind().dialect.name == "postgresql":
        from pgvector.sqlalchemy import Vector

        from app.models import EMBEDDING_DIM
        distance = Chunk.embedding.op("<=>")(literal(query_vec, type_=Vector(EMBEDDING_DIM)))
        return list(db.execute(select(Chunk).where(scope).order_by(distance).limit(k)).scalars())
    chunks = list(db.execute(select(Chunk).where(scope)).scalars())
    return sorted(chunks, key=lambda c: -cosine(c.embedding, query_vec))[:k]


def ask(db: Session, bid: Bid, question: str) -> dict[str, Any]:
    chunks = retrieve(db, bid, question)
    names = {d.id: d.file_name for d in db.execute(
        select(Document).where(Document.id.in_({c.document_id for c in chunks}))).scalars()}
    passages = [(c.id, c.text) for c in chunks]
    verdicts = db.execute(select(RequirementResult, Rule).join(Rule, Rule.id == RequirementResult.rule_id)
                          .where(RequirementResult.bid_id == bid.id)).all()
    for r, rl in verdicts:
        passages.append((f"REQ-{rl.code}", f"Requirement {rl.code} ({rl.title}): state {r.effective_state}. "
                                           f"{r.explanation}"))

    llm = gateway.answer(question, passages) if gateway.enabled() else None
    if llm and llm["answer"]:
        answer, cited, engine = llm["answer"], llm["citations"], "llm"
    else:
        answer, cited = _offline_answer(question, passages, verdicts)
        engine = "retrieval"

    by_id = {c.id: c for c in chunks}
    citations = []
    for pid in cited:
        if pid in by_id:
            c = by_id[pid]
            citations.append({"chunkId": c.id, "documentId": c.document_id, "fileName": names.get(c.document_id),
                              "page": c.page, "text": c.text[:400], "scope": "tender" if c.bid_id is None else "bid"})
        elif pid.startswith("REQ-"):
            citations.append({"chunkId": pid, "documentId": None, "fileName": None, "page": None,
                              "text": next(t for p, t in passages if p == pid)[:400], "scope": "verdict"})
    return {"answer": answer, "citations": citations, "engine": engine}


def _offline_answer(question: str, passages: list[tuple[str, str]], verdicts) -> tuple[str, list[str]]:
    """No LLM configured: answer extractively. "Why" questions list the unresolved requirements; anything else
    returns the two best-matching sentences from the scoped evidence. Every line is traceable to a citation."""
    if _WHY.search(question):
        open_items = [(f"REQ-{rl.code}", rl, r) for r, rl in verdicts if r.effective_state != "VERIFIED"]
        if not open_items:
            return "Every requirement is verified for this bid.", []
        lines = [f"{rl.title} ({rl.code}) is {_LABEL[r.effective_state]}: {r.explanation}" for _, rl, r in open_items]
        return "\n".join(lines), [pid for pid, _, _ in open_items]
    q = embed(question)
    sentences = [(pid, line.strip()) for pid, text in passages
                 for line in re.split(r"(?<=[.!?])\s+|\n", text) if len(line.strip()) > 12]
    best = sorted(sentences, key=lambda x: -cosine(embed(x[1]), q))[:2]
    if not best:
        return "No evidence in this tender or bid answers that.", []
    cited = list(dict.fromkeys(pid for pid, _ in best))
    return "From the evidence: " + " ".join(text for _, text in best), cited
