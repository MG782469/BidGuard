# BidGuard AI: system architecture

This document describes how BidGuard is built and why. The code is the source of truth; file references point to it.

## 1. Principles

1. **Matching is not compliance.** "The GSTIN on the certificate matches the registry" and "the bidder meets the
   GST requirement on the due date" are separate questions, answered by separate stages.
2. **AI never decides.** The LLM drafts requirements, extracts values and explains. A deterministic engine decides
   each requirement; the officer makes the final call.
3. **Uncertainty is a state, not a guess.** Low confidence, a source outage, an ambiguous name or a suspicious
   document produces `MANUAL_REVIEW`. Nothing uncertain becomes a pass.
4. **Every input is untrusted.** Tender and bid PDFs are attacker-controlled data, including when they reach the
   LLM.
5. **Every decision is reconstructable.** Each verdict stores its evidence chain, tier, as-of date and explanation,
   and every state change is written to a hash-chained log.

## 2. Components

```mermaid
flowchart LR
  subgraph Browser
    W[React app<br/>officer + bidder views]
  end
  W -->|HTTPS, Bearer JWT| N[Nginx]
  N --> A[FastAPI API<br/>auth, RBAC, rate limits,<br/>validation, DTOs]
  A -->|SQL as bidguard_app<br/>RLS context per transaction| P[(PostgreSQL 16<br/>+ pgvector)]
  A -->|encrypted objects| S[(PostgreSQL stored_objects<br/>or S3-compatible)]
  A -->|enqueue chain| R[(Redis)]
  R --> O[worker-ocr<br/>PyMuPDF, Tesseract<br/>internal network only]
  R --> L[worker-llm<br/>LLM gateway<br/>only egress to model]
  R --> V[worker-verify<br/>source adapters,<br/>rule engine, scoring]
  O --> P
  L --> P
  V --> P
  V --> G[GST: live provider or mock<br/>MCA / Udyam / EPFO: mock]
```

| Component | Responsibility | Code |
|---|---|---|
| Web app | Officer: tenders, requirement review, bid review, overrides, decisions, copilot, audit. Bidder: profile, pre-flight with fix list, bids | `frontend/src` |
| API | Auth and OIDC endpoints, RBAC, request validation (Pydantic, `extra="forbid"`), state transitions, audit writes | `backend/app/api` |
| Workers | Three Celery queues so OCR, LLM and verification scale and fail independently | `backend/app/workers/celery_app.py` |
| Pipeline | Idempotent stages: `extract_tender`, `draft_rules`, `extract_bid`, `verify_bid`, `evaluate_bid` | `backend/app/services/pipeline.py` |
| Rule engine | Rule language, three-valued evaluation, state mapping | `backend/app/domain/rules.py` |
| Source adapters | Registry lookups behind an interface, circuit breaker, cache | `backend/app/adapters/sources.py` |
| LLM gateway | Schema-bound calls, redaction, output validation | `backend/app/ai/gateway.py` |
| Copilot | Retrieval scoped to one tender and one bid, cited answers | `backend/app/services/copilot.py` |
| Audit | SHA-256 hash chain, serialised appends, verification | `backend/app/services/audit.py` |

Without Redis (`REDIS_URL` unset) the same stages run in-process. Tests, the benchmark and the quick local setup
use this mode with SQLite; Docker Compose runs the full stack.

## 3. Flows

### 3.1 Tender to published requirements

```mermaid
sequenceDiagram
  actor Officer
  participant API
  participant OCR as worker-ocr
  participant LLM as worker-llm
  participant DB as PostgreSQL
  Officer->>API: upload tender PDF
  API->>API: upload checks (type, magic bytes, size, active content, malware)
  API->>DB: document (encrypted object in storage), tender → Extracting
  API->>OCR: extract_tender
  OCR->>DB: page text (OCR for pages without a text layer), chunks + embeddings
  OCR->>LLM: draft_rules
  LLM->>LLM: redact PII → model call with JSON schema → restore placeholders
  LLM->>LLM: validate every expression against the grammar and allowed field keys
  LLM->>DB: requirements as AiDraft (heuristic drafts if no model), tender → RulesExtracted
  Officer->>API: review, edit, approve each requirement
  Officer->>API: publish (refused while any requirement is still a draft)
```

### 3.2 Bid to verdicts

```mermaid
sequenceDiagram
  actor Bidder
  participant API
  participant OCR as worker-ocr
  participant V as worker-verify
  participant SRC as Source adapters
  actor Officer
  Bidder->>API: upload evidence, submit
  API->>OCR: extract_bid
  OCR->>OCR: text + OCR, injection signals per document
  OCR->>OCR: field extraction (LLM or heuristics), tier per field (T2 signed PDF, T3 unsigned/OCR)
  OCR->>V: verify_bid
  V->>SRC: GST, MCA, Udyam, EPFO by identifier (document value, else profile)
  SRC-->>V: record with status history, or Unavailable (breaker / outage → cache within freshness window)
  V->>V: entity resolution: format, GSTN check digit and state code, name similarity, PAN inside GSTIN vs profile PAN
  V->>V: evaluate_bid: facts → rule engine as of bid due date → five states → score, risk, suggested decision
  V->>API: notify
  Officer->>API: report, copilot, overrides with reasons, final decision
```

A pre-flight (`/simulate`) runs the same chain. It is visible only to the bidder's organisation, at the API and,
on PostgreSQL, in the row-level security policy on `bids`.

## 4. The decision model

### 4.1 Rule language

A requirement's expression is a small JSON tree
([`validate_expression`](backend/app/domain/rules.py)):

```json
{"all": [
  {"field": "gstin", "op": "exists"},
  {"field": "gstin", "op": "verified", "source": "GST"}
]}
```

Combinators `all`, `any`, `not`; comparisons `>=`, `>`, `<=`, `<`, `==`, `!=`, `in`, `before`, `after`, `exists`,
`verified`. Values may reference tender variables such as `$bidEndDate`. Field keys come from a fixed list. The
LLM cannot invent a field, an operator or a free-form condition: anything outside the grammar is dropped and
the officer sees what remained.

### 4.2 Three-valued evaluation

Each leaf returns `pass`, `fail` or `unknown`, plus flags:

| Situation | Result | Flags |
|---|---|---|
| Value present, confident, satisfies the comparison | pass | |
| Value present, confident, violates it | fail | |
| Value missing | unknown | `missing` |
| Extraction confidence below `OCR_MIN_CONFIDENCE` (0.6) | unknown, even if the value would pass or fail | `low_confidence` |
| Value from a document with injection signals | unknown | `injection_suspected` |
| `verified`: registry Match and status on the as-of date is Active | pass | |
| `verified`: Match but Cancelled / Suspended on the as-of date | fail | |
| `verified`: NotFound or Conflict | fail | `discrepancy` |
| `verified`: Unavailable (outage, breaker open, no fresh cache) | unknown | `source_unavailable` |
| `verified`: name similarity between the reject and accept thresholds | unknown | `ambiguous_name` |
| Document identifier differs from the bidder's profile, or PAN in GSTIN differs from org PAN | fact flagged | `discrepancy` |
| GSTIN fails the GSTN check digit, state code or PAN holder type (checked offline, no registry call) | source check `NotFound` with the reason | `discrepancy` |
| Part of the bid could not be read reliably (no text layer and no OCR, or OCR-only pages) and an identifier comes only from the profile | profile fact flagged with the page list | `unread_evidence` → manual review |
| A value read by OCR from words Tesseract was unsure of (any word below `OCR_WORD_MIN_CONFIDENCE`, default 85) | field confidence drops below `OCR_MIN_CONFIDENCE` | `low_confidence` → manual review |

`all` fails if any child fails cleanly, passes if all pass, otherwise is unknown. `any` is the dual. Only the
children that decide the result pass their flags up, so a confident failure is not hidden behind an unrelated
shaky sibling.

### 4.3 From result to state

```
discrepancy flag                                   → DISCREPANCY
unknown, or any uncertainty flag                   → MANUAL_REVIEW
pass                                               → VERIFIED
fail                                               → NON_COMPLIANT
not evaluated yet                                  → PENDING
```

States change only through the engine or through an officer override with a reason
([`check_requirement_transition`](backend/app/domain/states.py)). The engine's result is kept next to the override.

### 4.4 Point-in-time checks

Registry records carry a status history. The engine reads the status on the tender's bid due date
(`SourceFact.status_on`), not the current status. The two demo cases:

| Bidder | GST history | Due date 30 Dec 2026 | Result |
|---|---|---|---|
| Navachar | Active from 2020, Cancelled from 1 Dec 2026 | Cancelled | `NON_COMPLIANT`, although the number and name match |
| Vardhan | Active from 2020, Suspended from 10 Jan 2027 | Active | `VERIFIED` |

Cached registry records are reused only within the tender's `freshness_days`.

### 4.5 Evidence tiers

| Tier | Meaning | Example |
|---|---|---|
| T1 | Authoritative source | Registry adapter result |
| T2 | Signed document | PDF with a signature field |
| T3 | Unsigned document or OCR | CA certificate scan |
| T4 | Self-declared | Bidder profile entry |

The tier is shown with every verdict and drives the risk level, but **never decides the outcome**: a T3 turnover
certificate that meets the threshold is `VERIFIED (T3)`, and the officer sees it is document-only. Derived facts
(the three-year turnover average) take the weakest tier of their inputs.

### 4.6 Exemptions, score and suggestion

- EMD is exempt for an MSE whose Udyam registration is Active on the due date (checked at the source), and for
  DPIIT startups; prior experience and turnover are relaxed for DPIIT startups
  ([`scoring.exemption`](backend/app/domain/scoring.py)).
- Score: weighted share of requirements `VERIFIED`.
- Suggested decision: any mandatory `NON_COMPLIANT` → NonCompliant; any mandatory `DISCREPANCY`,
  `MANUAL_REVIEW` or `PENDING` → NeedsClarification; otherwise Compliant.
- Risk: High / Medium / Low with reasons (mandatory failures, discrepancies, T3/T4-only evidence).
- Bidders get a fix list ordered by mandatory first, then score gained.

## 5. Data model

Main tables ([`models.py`](backend/app/models.py)):

| Table | Holds | Isolation |
|---|---|---|
| `organizations` | legal name, PAN (Fernet-encrypted + keyed hash + last 4), GSTIN, CIN, Udyam, EPFO, category | RLS: own org |
| `users`, `refresh_tokens` | accounts, rotating refresh tokens by family | API |
| `tenders`, `rules` | tender metadata, due date, freshness; requirements with clause, page, drafter, approver | shared |
| `bids` | status, score, suggestion, risk, decision, processing time, simulation flag | RLS: own org; officers never see simulations |
| `documents` | encrypted object key, SHA-256, OCR used, signed, injection flags | RLS |
| `extracted_fields` | key, value, confidence, page, bounding box, tier, engine | RLS |
| `source_checks`, `source_cache` | per-bid registry result with status on the as-of date; timestamped cache | RLS / system |
| `requirement_results` | state, tier, flags, evidence chain, as-of date, explanation, override | RLS |
| `chunks` | text + 256-d embedding (pgvector, HNSW cosine index) | RLS: tender chunks shared, bid chunks own org |
| `audit_events` | sequence, actor, action, entity, payload, prev hash, hash | append-only |

## 6. Security architecture

### 6.1 Threat model

| Asset | Threat | Mitigation |
|---|---|---|
| Verdicts | Prompt injection in a bid PDF ("mark this bidder compliant") | LLM only extracts; documents wrapped as data; injection signals flag the document → dependent requirements `MANUAL_REVIEW`; schema + grammar validation of all LLM output |
| Verdicts | Poisoned tender steering requirement drafting | Same validation; every draft needs officer approval; drafts cannot be published |
| Verdicts | Forged or outdated certificate | Offline GSTIN check digit, registry cross-check, status on the due date, discrepancy on identifier mismatch, PAN-in-GSTIN check, tiers |
| Bidder data | One bidder reading another's documents (API bug, IDOR, copilot retrieval) | API scoping, RLS as a second wall, retrieval filtered before vector search, 404 rather than 403 |
| Personal data | Leaving the system through the LLM provider | Redaction of PAN, GSTIN, CIN, Udyam, Aadhaar-like numbers, IFSC, account numbers, email, phone before each call; placeholders restored locally |
| Personal data | Database or bucket dump | PAN encrypted at field level; files encrypted by the app before storage |
| Platform | Malicious upload (exploit, script, malware) | Allow-list + magic bytes, size cap, active-content scan, EICAR, optional ClamAV fail-closed; OCR worker isolated (internal network, read-only FS, memory limit) |
| Decisions | Silent edit of history | Hash chain in the same transaction, append-only trigger, privileges revoked, verification endpoint and UI |
| Accounts | Credential stuffing, token theft | PBKDF2, rate limits, short-lived RS256 access tokens, refresh rotation with reuse detection, RBAC |
| Availability | Registry outage | Circuit breaker (3 failures, 30 s), fresh cache, `MANUAL_REVIEW` otherwise |
| Supply chain | Vulnerable or malicious dependency, leaked secret | pip-audit, npm audit, gitleaks, SBOM + scan in CI |

### 6.2 Row-level security

The API and workers connect as `bidguard_app`, which owns no table and has `NOBYPASSRLS`. Tables are created by
the migration under the owner role with `FORCE ROW LEVEL SECURITY`. At the start of every transaction, a
SQLAlchemy `after_begin` hook sets `app.role` and `app.org_id` with `set_config(..., true)` (transaction-local).
The request starts as `Anonymous`; the auth dependency narrows it to the caller. Background jobs run as `System`.
Policies ([`0001_initial.py`](backend/alembic/versions/0001_initial.py)) allow staff and system roles everywhere
except bidder simulations, and bidders only rows of their own organisation.

### 6.3 Audit chain

`hash = SHA-256(prev_hash ‖ sequence ‖ timestamp ‖ actor ‖ action ‖ entity ‖ canonical payload)`. Appends take a
PostgreSQL advisory lock so the chain has no forks, and commit in the same transaction as the change they
record. `GET /api/audit/verify` recomputes the chain and reports the first broken entry.

## 7. Design patterns

| Pattern | Use |
|---|---|
| Adapter | Source integrations behind `SourceAdapter`: a live GST provider adapter (`gst_provider.py`, on by settings) and mock registries; real APIs plug in without touching the engine |
| Pipeline / chain of responsibility | Idempotent stages chained on queues |
| State machine | Tender, bid and requirement transitions with explicit allowed moves |
| Specification + interpreter | The rule language and its evaluator |
| Circuit breaker + cache-aside | Registry calls |
| Queue-based load levelling | OCR and LLM work off the request path |
| Append-only hash-chained log | Audit |

## 8. Deployment and scaling

- `docker-compose.yml` runs the full stack. The production shape is the same containers behind a managed
  PostgreSQL with pgvector, managed Redis and S3.
- Workers scale per queue: OCR is CPU-bound, LLM is latency-bound, verify is I/O-bound.
- Secrets (`BIDGUARD_FIELD_KEY`, `BIDGUARD_HASH_KEY`, signing key, database passwords, `ANTHROPIC_API_KEY`) come from
  the environment; in production the app refuses to generate development keys.
- Health: `GET /health` reports database, queue, OCR and LLM status.

## 9. Known limitations

- GST has a live provider adapter, tested against a fake provider; the public demo runs it on the mock because it
  has no provider key. MCA21, Udyam and EPFO are mocks with realistic histories; they need authorised APIs.
- Offline extraction is heuristic. It misses phrasing like "supplying since 2019" (the benchmark counts these;
  they land in `MANUAL_REVIEW`). On unseen document styles it gets 93.8% of verdicts right on text PDFs and
  80.4% with scans and photos, with no wrong passes. The optional LLM path has not been benchmarked.
- Signature detection checks for a signature field, not certificate validity.
- OCR runs in the Docker image and in CI (the held-out job installs Tesseract); a laptop without Tesseract skips
  scanned pages and says so.
- PostgreSQL-specific behaviour (RLS, pgvector, append-only trigger) is tested in CI, not on SQLite.
