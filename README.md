# BidGuard AI

**Evidence-checked bid eligibility for public procurement. AI assists, rules check, the officer decides.**

ActTrident AI Hackathon 2026 · Governance, Risk & Compliance track · Team: Manas Girdhar (lead), Sanskriti, Tamanna

A certificate can match the official record and still fail the tender. Example: a GSTIN whose registration was
cancelled two weeks before the bid due date. BidGuard separates **matching** from **compliance**:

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

**Live demo:** https://bidguard-r5s8.onrender.com (free tier: the first visit after 15 idle minutes takes about a minute to wake). Demo accounts are listed below.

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

Free-tier notes: the service sleeps after 15 minutes idle and the first request then takes about a minute; the
free database expires after 30 days; after a restart, users log in again. Uploaded files are stored encrypted in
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

The seed also publishes tender `GEM/2026/B/1001` (200 laptops, due 15 Dec 2026) with six approved requirements,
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

## Testing and benchmarks

| Suite | Command | Result on our machine |
|---|---|---|
| Backend: rule engine, end-to-end API flow, security suite, hosting | `cd backend && .venv/Scripts/python -m pytest -q` | 60 passed |
| PostgreSQL: RLS as the app role, append-only audit, pgvector copilot | `pytest tests_pg` against Postgres (CI job `postgres-rls`) | runs in CI; skipped locally without Postgres |
| Frontend: components and API client | `cd frontend && npx vitest run` | 9 passed |
| Smoke test against the running stack | `scripts/smoke.ps1` | passed; also in CI against the full `docker compose` stack (job `compose-stack`) |
| Benchmark | `backend/.venv/Scripts/python bench/run_bench.py` | see below |
| Held-out benchmark (new layouts, scans, photos) | `backend/.venv/Scripts/python bench/heldout.py` (v2 test set; `HELDOUT_SET=v1` for the dev set) | see below; CI job `heldout-bench` runs both with OCR and fails on any unsafe verdict |

[bench/RESULTS.md](bench/RESULTS.md): 60 synthetic bidder packets (360 requirement verdicts) with varied wording,
expired or missing evidence, contradictory identifiers, poisoned documents and GST outages, labelled from the
scenario rather than from the engine.

| Metric | Result |
|---|---|
| Requirement verdicts agreeing with the label | 344/360 (95.6%) |
| Wrong definitive verdicts (unsafe) | 0, and 0 false passes |
| Disagreements that went to manual review instead | 16 (mostly "supplying since 2019"-style experience the offline heuristics cannot read) |
| Field extraction | 383/399 (96.0%) |
| Engine time per packet | p50 ≈ 205 ms, p95 ≈ 305 ms (laptop, sequential, SQLite) |
| Poisoned documents flagged / clean documents wrongly flagged | 8/8 and 0/100 |
| Cross-bidder leaks (API reads and copilot answers) | 0/240 and 0/59 |

These numbers are for synthetic text PDFs in offline mode, and the packets share their template with the sample
generator, so they show the engine's logic, not how well extraction generalises. That is what the held-out set is
for.

**Held-out set v1, first run** ([bench/heldout.py](bench/heldout.py)): a separate renderer
with layouts and wording the extractor was never written against: ruled tables ("GST Identification Number",
"INR 45,00,000"), prose letters ("This is to certify that M/s ... holding GSTIN ...", "31st December 2027"),
two-column pages, and the same documents as 150-dpi scans (rotated, noisy, JPEG) and phone-photo imitations
(skewed, uneven light, blurred) with no text layer. We report its first run as-is and changed no heuristic after
seeing it. One harness bug was fixed: a skipped layout let the same company bid twice on one tender, and the second
upload was being rejected.

| Held-out v1 first run, text layouts (24 packets, 144 verdicts) | Result |
|---|---|
| Verdicts agreeing with the label | 89/144 (61.8%) |
| **Unsafe errors (VERIFIED when the label is not)** | **0** |
| Poisoned packets suggested Compliant | 0 |
| Disagreements, all conservative (manual review) | 55 |
| Field extraction | 75/176 (42.6%) |

First run with Tesseract (CI run 7 on commit `c8a3170`, all 40 packets including scans and photos):

| Held-out, all layouts with OCR (40 packets, 240 verdicts) | Result |
|---|---|
| Verdicts agreeing with the label | 126/240 (52.5%) |
| **Unsafe errors (VERIFIED when the label is not)** | **0** |
| Poisoned packets suggested Compliant | 0 |
| Disagreements, all conservative (manual review) | 114 |
| Field extraction | 100/281 (35.6%) |

| Layout | Verdict agreement | Unsafe | Field extraction |
|---|---|---|---|
| table | 32/48 | 0 | 34/64 |
| letter | 29/48 | 0 | 20/58 |
| twocol | 28/48 | 0 | 21/54 |
| scan (150 dpi, rotated, noisy) | 23/48 | 0 | 18/54 |
| photo (skewed, uneven light, blurred) | 14/48 | 0 | 7/51 |

Agreement falls as the input gets worse, and every lost verdict becomes manual review, never a wrong pass.

**Then we improved the extractor, and tested it on documents it had never seen.** The first run showed which
common phrasings the offline extractor missed: names in table cells and after "M/s", turnover written amount-first
or with the unit in a column heading ("Rs. in lakh"), experience stated as "for the past 5 years", bid security paid
by RTGS, NEFT or DD, ordinal dates ("31st December 2027"). Fixing those on v1 would make v1 useless as a test, so
the protocol was:

1. Before touching the extractor, write a second set, **v2** (seed 9021), in three new document styles: a notarised
   affidavit (turnover in crore, "Certificate Reg. No."), a numbered bidder form with dotted leaders, and a
   chartered accountant's certificate with a "Turnover (in Rs.)" column, plus scans and photos of them.
2. Improve the extractor using only v1's failures. v1 is now a development set (it reaches 144/144, which proves
   nothing on its own, so we do not quote it as a result).
3. Run v2 once and report it as-is. No heuristic was changed after seeing it.

| Held-out v2 test set, text layouts (24 packets, 144 verdicts) | First-run extractor (on v1) | Improved extractor (on v2, unseen) |
|---|---|---|
| Verdicts agreeing with the label | 89/144 (61.8%) | **135/144 (93.8%)** |
| **Unsafe errors (VERIFIED when the label is not)** | **0** | **0** |
| Poisoned packets suggested Compliant | 0 | 0 |
| Disagreements, all conservative (manual review) | 55 | 9 |
| Field extraction | 75/176 (42.6%) | **150/168 (89.3%)** |

By style on v2: affidavit 48/48, CA certificate 48/48, numbered form 39/48. The remaining misses are the bidder's name inside
affidavit prose ("authorised signatory of X (hereinafter the Bidder)"), and the experience row and "No." ISO
number in the numbered form. They go to manual review; we left
them unfixed so v2 stays an honest test. The main benchmark's verdicts did not change. CI runs v2 and v1 with OCR
on every push ([bench/HELDOUT_V2.md](bench/HELDOUT_V2.md)); the scan and photo numbers are on the run page.

**The v2 OCR run found a second safety gap, and CI blocked it.** With Tesseract (CI run 9, commit `b73b2b2`), v2
agreed on 205/240 verdicts but produced **1 unsafe verdict on a phone-photo packet**: the improved extractor now
reads more from OCR text, so a misread could reach a verdict. The build failed, as designed. The fix is a general
rule rather than a photo tweak: every OCR word keeps Tesseract's confidence, every extracted field records the
words it came from, and a field counts only if all of those words were read with confidence of at least 85
(`OCR_WORD_MIN_CONFIDENCE`); otherwise the requirement goes to manual review for that page. A clear scan still
verifies (test `test_low_confidence_ocr_word_cannot_verify_a_requirement`). Because this rule was written after
seeing v2's photo result, v2's scan and photo numbers are no longer untouched; its text-layout result above is.

After the fix (CI run 10, commit `2908548`, Tesseract on, all 40 v2 packets):

| v2 with OCR, after the fix | Verdict agreement | Unsafe | Field extraction |
|---|---|---|---|
| affidavit | 48/48 | 0 | 50/58 |
| CA certificate | 48/48 | 0 | 57/57 |
| numbered form | 39/48 | 0 | 43/53 |
| scan | 31/48 | 0 | 40/56 |
| photo | 27/48 | 0 | 24/49 |
| **All** | **193/240 (80.4%)** | **0** | 214/273 (78.4%) |

The rule cost some agreement on scans (38 to 31 of 48) in exchange for zero wrong passes: shaky reads now go to an
officer. The first-run extractor on the same kind of input managed 126/240 on v1.

**One real safety gap found and fixed.** Running the scanned layouts with no OCR available (the worst case: nothing
on those pages can be read) produced one unsafe verdict. A scan carried another company's GSTIN, the engine could
not read it, verified the bidder's own profile GSTIN against the registry and passed the GST requirement. We added
a general rule, not a layout tweak: when any page of a bid could not be read reliably (no text layer and no OCR, or
OCR-only text), an identifier known only from the bidder's profile is flagged `unread_evidence` and the requirement
goes to manual review with the page list. After the fix, all 40 packets with scans unreadable: 0 unsafe verdicts
(120/240 agree, every other verdict manual review); the text-layout numbers above did not change, nor did the main
benchmark's.

On unfamiliar layouts the offline extractor reads far fewer fields, and the engine sends what it cannot read to an
officer instead of passing it. That is the behaviour a compliance tool needs; extraction coverage is what the
optional LLM path is for. Scanned and photographed packets need Tesseract; they run in CI (job `heldout-bench`,
results in the job summary and as a public notice on the run page), which fails the build on any unsafe verdict.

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
| Cross-bidder data leakage | PostgreSQL RLS (`FORCE`, non-owner app role), API scoping, copilot retrieval filtered by tender and bid before the vector search | `alembic/versions/0001_initial.py`, `app/services/copilot.py` |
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
