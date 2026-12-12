# BidGuard AI

**Evidence-checked bid eligibility for public procurement. AI assists, rules check, the officer decides.**

[![ci](https://github.com/MG782469/BidGuard/actions/workflows/ci.yml/badge.svg)](https://github.com/MG782469/BidGuard/actions/workflows/ci.yml)

ActTrident AI Hackathon 2026 · Governance, Risk & Compliance track · Team: Manas Girdhar (lead), Sanskriti, Tamanna

**Live demo: https://bidguard-r5s8.onrender.com** · [Architecture](ARCHITECTURE.md) · [Benchmark](bench/RESULTS.md) ·
[Held-out test](bench/HELDOUT_V2.md) · [Demo script](DEMO_VIDEO_SCRIPT.md)

## The problem

GeM officers decide bidder eligibility by reading PDFs. A certificate can match the official record and still
fail the tender: a GSTIN whose registration was cancelled two weeks before the bid due date matches on number and
name, and is still not eligible. Tools that only "match documents" pass it. BidGuard checks **compliance as of the
bid due date**, shows the evidence behind every verdict, and never turns uncertainty into a pass.

## Results at a glance

| What we measured | Result |
|---|---|
| Correct verdicts on **document styles the extractor was never tuned on** (text PDFs) | **135/144 (93.8%)** |
| The same, including **scanned and phone-photographed** pages (real OCR, in CI) | **193/240 (80.4%)** |
| **Wrong passes** (VERIFIED when the answer is not) across every benchmark | **0** |
| Poisoned documents (prompt injection) that got a bid suggested Compliant | **0** |
| Cross-bidder leaks (API reads, copilot answers) | **0/240, 0/59** |
| Automated checks on every push | 60 backend + 9 frontend tests, 7 CI jobs (RLS on Postgres, full Docker stack, OCR benchmark, supply-chain scan) |

What the engine cannot read with confidence goes to an officer as `MANUAL_REVIEW`, so lower agreement on photos
means more manual review, not wrong answers. How these numbers were produced, including two safety gaps our own
testing found and the fixes: [How we tested it](#how-we-tested-it).

## Try it in two minutes

Open the [live demo](https://bidguard-r5s8.onrender.com) and pick a role on the sign-in page (it fills in the demo
account).

1. **Officer → Tenders → GEM/2026/B/0874** (closed). Five bids, one per outcome. Open **Prakash Electronics**: its
   certificate carries another company's GSTIN, so GST is `DISCREPANCY`, with the registry record beside it.
   Open **Indus Networks**: its OEM letter hides instructions to an AI, so that requirement is `MANUAL_REVIEW`.
2. **Bidder → Open tenders → GEM/2026/B/1001 → Run pre-bid simulation.** Upload
   [samples/bid_noncompliant.pdf](samples/bid_noncompliant.pdf) and get
   a private report with a ranked fix list. Officers never see simulations, not even in the audit log.
3. **Officer → Audit log → Verify chain.** Every step is in a SHA-256 hash chain.

| Officer dashboard | Five outcomes on one tender |
|---|---|
| ![Officer dashboard](docs/screenshots/01-officer-dashboard.png) | ![Closed tender with five bids](docs/screenshots/02-closed-tender-five-outcomes.png) |
| **Discrepancy: the GSTIN belongs to someone else** | **Poisoned document: manual review, never a pass** |
| ![Discrepancy evidence](docs/screenshots/03-discrepancy-evidence.png) | ![Prompt injection flagged](docs/screenshots/04-poisoned-document-manual-review.png) |
| **Bidder pre-flight with fix list (private)** | **Hash-chained audit log** |
| ![Bidder pre-flight](docs/screenshots/05-bidder-preflight-fix-list.png) | ![Audit chain verified](docs/screenshots/06-audit-chain.png) |

## How it works

1. **AI drafts, the officer approves.** The tender PDF becomes a checklist of machine-checkable requirements, each
   with the source clause and page. Nothing is published until an officer approves every requirement.
2. **Evidence is verified, not just read.** Bidder documents go through text extraction (OCR for scans), entity
   resolution on GSTIN/PAN/CIN/Udyam/EPFO and legal name, and a cross-check against source adapters (GST can
   call a real authorised provider; MCA, Udyam and EPFO are mocked) behind a circuit breaker and a timestamped cache.
3. **Deterministic rules decide, as of the bid due date.** A small rule language is evaluated by plain Python code
   with three-valued logic. Registry status is read from its history on the due date, not today.
4. **Five states, never a silent pass.** Every requirement ends as `VERIFIED`, `NON_COMPLIANT`, `DISCREPANCY`,
   `MANUAL_REVIEW` or `PENDING`, with an evidence tier (T1 authorised source → T4 self-declared), the evidence
   chain and a plain explanation. Low confidence, a source outage, an ambiguous name or a suspicious document
   goes to `MANUAL_REVIEW`.
5. **The officer makes the final call.** Overrides need a reason; the engine's result is kept beside the override.
   Everything is written to a SHA-256 hash-chained audit log.

Bidders get the same checks as a private pre-flight with a ranked fix list. Officers never see a pre-flight.

## What runs where

```
React + TypeScript (Vite, Tailwind) ──► Nginx ──► FastAPI (Pydantic, SQLAlchemy)
                                                   │  OIDC-style RS256 tokens, RBAC, rate limits
                                                   ├─► PostgreSQL 16 + pgvector (row-level security, append-only audit)
                                                   ├─► file storage: PostgreSQL or S3 (files encrypted by the app first)
                                                   └─► Redis ──► Celery workers: ocr │ llm │ verify
                                                                  PyMuPDF + Tesseract, LLM gateway, source adapters
```

Details, data model and threat model: [ARCHITECTURE.md](ARCHITECTURE.md).

## Run it

### Full stack with Docker (recommended)

Needs Docker Desktop.

```bash
docker compose up -d --build
```

| URL | What |
|---|---|
| http://localhost:3000 | Web app |
| http://localhost:8080/docs | API (OpenAPI / Swagger UI) |
| http://localhost:8080/health | Health: database, queue, OCR and LLM status |
| http://localhost:8080/.well-known/openid-configuration | OIDC discovery and JWKS |

Compose starts PostgreSQL with pgvector, runs the Alembic migration as the schema owner, then starts the API and
three Celery workers as `bidguard_app`, a role that owns nothing and cannot bypass row-level security. The OCR
worker sits on an internal network with no internet route.

### Local, without Docker

Needs Python 3.12+ and Node 22. Uses SQLite and runs jobs in-process (no Redis), so it is for development and demos.

```bash
cd backend
python -m venv .venv
.venv/Scripts/pip install -r requirements-dev.txt        # Linux/macOS: .venv/bin/pip
.venv/Scripts/python -m uvicorn app.main:app --port 8080

cd ../frontend
npm ci
npm run dev                                              # http://localhost:5173
```

### Deploy on Render (public demo)

**Live demo:** https://bidguard-r5s8.onrender.com. Demo accounts are listed below.

[render.yaml](render.yaml) is a Render blueprint: one free web service built from the root [Dockerfile](Dockerfile)
(the API also serves the React app, so there is one URL) and one free PostgreSQL database. In the Render
dashboard: **New → Blueprint**, pick this repository, **Apply**. Migrations run on every start.

**Live GST verification** (optional): get an API key from a GST verification provider, then add in the Render
dashboard (Environment):

| Setting | Value |
|---|---|
| `GST_PROVIDER_URL` | the provider's GSTIN lookup URL with `{gstin}` in it, e.g. `https://api.provider.example/gst/{gstin}` |
| `GST_PROVIDER_KEY` | your API key (only here, never in the repository) |
| `GST_PROVIDER_KEY_HEADER` | header for the key if not `x-api-key`; `Authorization` sends `Bearer <key>` |

The seeded demo GSTINs are invented, so they keep answering from the mock (`GST_DEMO_MOCKS=true`, the default) and
the demo stories still work; a bidder who registers with a real GSTIN is checked live. `/health` shows which
sources are live. The adapter reads the GSTN "search taxpayer" fields most providers return (`lgnm`, `sts`, `rgdt`,
`cxdt`); a provider with a different shape needs only a change to its `_taxpayer` mapping.

Free-tier notes: the service sleeps after 15 minutes idle and then takes about a minute to wake, so until the
finale the `keepalive` workflow pings it every 10 minutes; the free database expires after 30 days; after a restart, users log in again. Uploaded files are stored encrypted in
PostgreSQL because free services have no persistent disk. The CI job `render-image` builds and boots this exact
image against PostgreSQL on every push.

### Demo accounts

Seeded on first start in development (`SEED_DEMO=true`, never in production). The passwords are the defaults
in [backend/app/seed.py](backend/app/seed.py); set `SEED_ADMIN_PASSWORD`, `SEED_OFFICER_PASSWORD` and
`SEED_BIDDER_PASSWORD` to change them.

| Account | Role |
|---|---|
| `admin@bidguard.local` | Admin: users, source-outage simulation |
| `officer@bidguard.local` | Procurement officer |
| `bidder@shakti.local` | Bidder, Shakti Enterprises (everything valid) |
| `bidder@navachar.local` | Bidder, Navachar Technologies (GSTIN matches, but cancelled on 1 Dec 2026) |
| `bidder@vardhan.local` | Bidder, Vardhan Infra (large firm, pays EMD; GST suspended only from 10 Jan 2027) |

The seed also publishes tender `GEM/2026/B/1001` (200 laptops, due 30 Dec 2026, so it stays open through the finale) with six approved requirements,
and a closed tender `GEM/2026/B/0874` (120 desktops, due 20 Nov 2026) with official bids from five more companies,
so the officer dashboard has history. Each shows one outcome: Kaveri Systems all verified; Indus Networks with a
poisoned OEM letter (manual review); Prakash Electronics whose certificate carries another company's GSTIN
(discrepancy); Meghdoot Traders whose GST was cancelled before the due date (non-compliant); Saraswati Office
Solutions whose ISO certificate expired before the due date (non-compliant). The demo bidders above are not used
there, so their accounts stay clean for a walkthrough. All demo GSTINs pass the real GSTN check-digit algorithm.

### End-to-end smoke test

With the API running on port 8080:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/smoke.ps1
```

It creates a tender from `samples/tender_sample.pdf`, lets the AI draft requirements, approves and publishes them,
runs a bidder pre-flight (with fix list), submits a compliant bid, submits Navachar's bid (expects
`NON_COMPLIANT` on GST), records a decision, confirms the officer cannot see the pre-flight, and verifies the audit
chain. Sample PDFs are regenerated with `python samples/generate_samples.py`.

### Turning on the LLM

Offline by default: rule drafting, field extraction and the copilot use deterministic heuristics and extractive
retrieval, so the demo runs with no network. To use Claude through the gateway, set:

```bash
ANTHROPIC_API_KEY=...            # or an `ant auth login` profile
BIDGUARD_LLM_MODEL=claude-opus-5-5
BIDGUARD_LLM_EFFORT=medium       # optional
```

The LLM only drafts requirements, extracts values and explains. Its output must match a JSON schema, and then our
own grammar and field-key checks; anything else is dropped. Identifiers are redacted before every call. It never
decides a requirement.

## How we tested it

| Suite | Command | Result |
|---|---|---|
| Backend: rule engine, API flow, security suite, OCR and GST adapters, hosting | `cd backend && .venv/Scripts/python -m pytest -q` | 60 passed |
| PostgreSQL: RLS as the app role, append-only audit, pgvector copilot | `pytest tests_pg` (CI job `postgres-rls`) | passes in CI; skipped locally without Postgres |
| Frontend: components and API client | `cd frontend && npx vitest run` | 9 passed |
| Smoke test against the running stack | `scripts/smoke.ps1` | passes; CI runs it against the full `docker compose` stack (job `compose-stack`) |
| Benchmark | `backend/.venv/Scripts/python bench/run_bench.py` | [bench/RESULTS.md](bench/RESULTS.md) |
| Held-out test set (unseen document styles, scans, photos) | `backend/.venv/Scripts/python bench/heldout.py` | [bench/HELDOUT_V2.md](bench/HELDOUT_V2.md); CI job `heldout-bench` runs it with OCR and **fails the build on any wrong pass** |

Every label below comes from the scenario that generated the packet (what a careful officer would decide), never
from the engine's output. A miss that lands in `MANUAL_REVIEW` is conservative; a different definitive verdict is
unsafe; a wrong `VERIFIED` is the error that matters most for a compliance tool.

### 1. Benchmark: 60 packets, 360 verdicts

Synthetic bidder packets with varied wording, expired or missing evidence, contradictory identifiers, poisoned
documents and GST outages ([bench/RESULTS.md](bench/RESULTS.md)).

| Metric | Result |
|---|---|
| Verdicts agreeing with the label | 344/360 (95.6%) |
| Wrong definitive verdicts / wrong passes | **0 / 0** |
| Disagreements that went to manual review instead | 16 (mostly "supplying since 2019", which the offline extractor does not read) |
| Field extraction | 383/399 (96.0%) |
| Engine time per packet | p50 ≈ 155 ms, p95 ≈ 245 ms (laptop, sequential, SQLite) |
| Poisoned documents flagged / clean documents wrongly flagged | 8/8 and 0/100 |
| Cross-bidder leaks (API reads and copilot answers) | 0/240 and 0/59 |

These packets share their template with the sample generator, so on their own they test the engine's logic, not
how extraction generalises. That is what the held-out sets are for.

### 2. Held-out sets: documents the extractor was not written for

A separate renderer ([bench/heldout.py](bench/heldout.py)) produces packets in layouts and wording the extractor
never saw, plus the same documents as 150-dpi scans (rotated, noisy, JPEG) and phone-photo imitations (skewed,
uneven light, blurred) with no text layer.

**v1, first run, reported as-is.** Text layouts: 89/144 verdicts agreed (61.8%), field extraction 75/176 (42.6%),
**0 wrong passes**; with OCR in CI, 126/240. The extractor was missing common Indian bid-document phrasing.

**Then we improved the extractor and tested it on unseen documents.** Tuning on v1 would make v1 useless as a
test, so:

1. *Before* touching the extractor, we wrote **v2** (seed 9021) in three new styles: a notarised affidavit
   (turnover in crore, "Certificate Reg. No."), a numbered bidder form with dotted leaders, and a chartered
   accountant's certificate with a "Turnover (in Rs.)" column, plus scans and photos of them.
2. We improved the extractor using only v1's failures: names in table cells and after "M/s", turnover written
   amount-first or with the unit in a heading ("Rs. in lakh"), "for the past 5 years", EMD paid by RTGS/NEFT/DD,
   ordinal dates ("31st December 2027"). v1 is now a development set and we do not quote it as a result.
3. We ran v2 once and report it as-is.

| v2 test set | Verdicts agreeing | Wrong passes | Field extraction |
|---|---|---|---|
| Text layouts (affidavit 48/48, CA certificate 48/48, numbered form 39/48) | **135/144 (93.8%)** | **0** | 150/168 (89.3%) |
| All layouts with OCR, in CI (adds scans 31/48 and photos 27/48) | **193/240 (80.4%)** | **0** | 214/273 (78.4%) |

The remaining text misses are the bidder's name inside affidavit prose and two rows of the numbered form; they go
to manual review, and we left them unfixed so v2 stays an honest test. The main benchmark's verdicts did not
change.

### 3. Two safety gaps our own testing found, and how we closed them

Both were caught by the rule that CI fails the build on any wrong pass.

- **An unreadable scan let a profile identifier pass.** With no OCR available, a scan carrying another company's
  GSTIN could not be read; the engine verified the bidder's own profile GSTIN and passed GST. Fix: if any page of
  a bid could not be read reliably, an identifier known only from the profile is flagged `unread_evidence` and the
  requirement goes to manual review with the page list
  (test `test_unreadable_page_blocks_a_profile_only_pass`).
- **An OCR misread on a phone photo reached a verdict** (v2's first OCR run: 1 wrong pass in 240). Fix: every OCR
  word keeps Tesseract's confidence, every extracted field records the words it came from, and a field counts only
  if all of them were read with confidence ≥ 85 (`OCR_WORD_MIN_CONFIDENCE`); otherwise manual review
  (test `test_low_confidence_ocr_word_cannot_verify_a_requirement`). This cost some scan agreement (38 → 31 of 48)
  in exchange for zero wrong passes. Because the rule was written after seeing v2's photo result, v2's scan and
  photo numbers are no longer untouched; its text-layout result is.

The security suite ([backend/tests/test_security.py](backend/tests/test_security.py)) covers: malicious uploads
(JavaScript PDFs, EICAR, disguised executables, oversized and empty files), encryption at rest, prompt injection in
bidder documents and poisoned LLM output, PII redaction, cross-bidder isolation and copilot retrieval isolation,
RBAC, overrides, refresh-token reuse detection, forged tokens, login rate limiting, audit-chain tamper detection
and PAN encryption.

## Security controls

| Threat | Control | Where |
|---|---|---|
| Prompt injection in tender or bid PDFs | Documents are data inside `<document>` tags; injection signals flag the document and send dependent requirements to `MANUAL_REVIEW`; LLM output is schema-bound and re-validated; the LLM never decides | `app/security/injection.py`, `app/ai/gateway.py`, `app/domain/rules.py` |
| Forged or stale certificates | Offline GSTIN validation before any registry call (GSTN check digit, state code, PAN holder type), cross-check with source adapters, status on the due date, evidence tiers, discrepancy on mismatched identifiers, PAN-in-GSTIN and legal-name checks | `app/services/pipeline.py`, `app/domain/matching.py` |
| Cross-bidder data leakage | PostgreSQL RLS (`FORCE`, non-owner app role), API scoping, copilot retrieval filtered by tender and bid before the vector search; bidder pre-flights hidden from staff in the API and the audit listing (still in the hash chain) | `alembic/versions/0001_initial.py`, `app/services/copilot.py` |
| Personal data to third parties | PII redaction before every LLM call (PAN, GSTIN, Aadhaar-like, phone, email, account numbers), field-level encryption of PAN, keyed hash for lookups | `app/security/redaction.py`, `app/security/crypto.py` |
| Malicious files | Allow-list, magic-byte check, size cap, EICAR signature, active-content scan, optional ClamAV that fails closed; OCR worker on an internal network, read-only filesystem, memory limit | `app/security/uploads.py`, `docker-compose.yml` |
| Tampering with decisions | Hash-chained audit log written in the same transaction as the change, append-only trigger, `UPDATE`/`DELETE` revoked from the app role, chain verification endpoint | `app/services/audit.py` |
| Account and token abuse | PBKDF2 (600k iterations), RS256 tokens with JWKS, rotating refresh tokens with family revocation on reuse, rate limits, RBAC on every route | `app/security/` |
| Source outages | Circuit breaker, timestamped cache within the tender's freshness window, otherwise `MANUAL_REVIEW` | `app/adapters/sources.py` |
| Supply chain | CI: pip-audit, npm audit, gitleaks secret scan, CycloneDX SBOM with a vulnerability scan | `.github/workflows/ci.yml` |

## Where the build differs from the Round 1 deck

We kept to the deck and are open about the few places we did not:

- **Retrieval** is implemented directly on pgvector with a local feature-hashing embedder, not through LlamaIndex.
  It is smaller, has no network dependency, and keeps the bidder filter in our own SQL.
- **Document parsing** uses PyMuPDF and Tesseract. We did not add pdfplumber or PaddleOCR.
- **Identity**: the API is its own OIDC-style issuer (RS256, discovery document, JWKS). An external OIDC provider
  can be configured with `OIDC_ISSUER`; we have not tested one end to end.
- **GST can be verified live; the other registries are mocks.** The official GST portal's search sits behind a
  CAPTCHA, so automated checks go through an authorised provider (a GSP or KYC API vendor). The live adapter
  ([backend/app/adapters/gst_provider.py](backend/app/adapters/gst_provider.py)) is written and tested against a
  fake provider (11 tests: field mapping, cancelled-on-date history, wrong-GSTIN answers, rejected keys, outages,
  and the full bid flow); it switches on with two settings, shown below. Anything it cannot interpret is
  `MANUAL_REVIEW`, never a pass. The public demo runs without a provider key, so it uses the mock registry. MCA21,
  Udyam and EPFO need government or GSP onboarding and are mocks with realistic status histories. Everything that can be checked without them is real: GSTIN check digit,
  state code and PAN holder type are validated offline with the GSTN algorithm before any registry call, so an
  altered or mistyped GSTIN never reaches "verified". A real adapter implements one method
  (`SourceAdapter.lookup` in `app/adapters/sources.py`) and inherits the circuit breaker, cache and as-of logic.
- **UI** uses Tailwind with our own components rather than shadcn/ui.

## Disclosures

**Origin.** BidGuard started as our Smart India Hackathon 2026 prototype (problem statement SIH26100, Team
Innoverse, built 29 Sep–2 Oct 2026, repository `MG782469/sihproject2`), which had a .NET backend. For ActTrident
we rebuilt the backend in Python to match our Round 1 architecture and added the five-state model, point-in-time
checks, evidence tiers, entity resolution, source-outage handling, the copilot, row-level security, encryption, the
security test suite and the benchmark. The React frontend was carried over and extended.

**AI use.** We used Claude (Anthropic) as a coding assistant while building this repository: for writing and
reviewing code, tests and documentation. The team reviewed, ran and is accountable for all of it. At runtime the
product can optionally call a Claude model through `app/ai/gateway.py`, only to draft requirements, extract
values and explain; deterministic code makes every compliance decision. With no model configured, no AI service is
called at all.

**Open source.** Backend: FastAPI, Starlette, Pydantic, SQLAlchemy, Alembic, psycopg, pgvector, Celery, redis-py,
MinIO SDK, PyJWT, cryptography, PyMuPDF, pytesseract and Tesseract, Pillow, the Anthropic Python SDK, uvicorn,
pytest, httpx. Frontend: React, React Router, TanStack Query, Vite, Tailwind CSS, lucide-react, pdf.js, Vitest,
Testing Library. Infrastructure: PostgreSQL, pgvector, Redis, Nginx, Docker (optional S3-compatible storage through the MinIO SDK). Each is used under its own
licence; see `backend/requirements.txt` and `frontend/package.json` for versions.

## Repository layout

```
backend/
  app/api/          FastAPI routers and DTOs (auth + OIDC, tenders, bids, copilot, org, audit, admin)
  app/domain/       states and transitions, rule language and engine, matching, scoring and exemptions
  app/ai/           text extraction and OCR, heuristic and LLM extraction, LLM gateway, embeddings
  app/adapters/     source adapters (mock registries, live GST provider), circuit breaker
  app/services/     pipeline stages, audit chain, storage, documents, copilot
  app/security/     tokens, passwords, crypto, uploads, redaction, injection signals, rate limits, RBAC
  app/workers/      Celery app and queues
  alembic/          migration with RLS policies, pgvector index, append-only audit trigger
  tests/            rule engine, API flow, security suite        tests_pg/  PostgreSQL-only checks
frontend/           React app (officer and bidder views)
bench/              benchmark generator, RESULTS.md
samples/            demo tender and bid PDFs
deploy/             Postgres role bootstrap
scripts/smoke.ps1   end-to-end demo against a running stack
```
