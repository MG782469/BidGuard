# Demo video script (target 4:30, hard limit 5:00)

Setup before recording: the live demo (https://bidguard-r5s8.onrender.com; the `keepalive` workflow keeps it awake until 20 Dec, but open it once first anyway),
or `docker compose up -d --build` / the local setup in the README. Use a fresh database if you can, two
browser windows (officer and bidder), and `samples/` open in a file explorer. Turn on the LLM only if you want to
show it; the offline path gives the same verdicts.

| Time | Screen | Say (short, in your own words) |
|---|---|---|
| 0:00–0:20 | Title slide or the login page | "Officers check bidder eligibility by reading PDFs. A certificate can match the official record and still fail the tender. BidGuard checks evidence, as of the bid due date, and leaves the decision to the officer." |
| 0:20–1:05 | Officer: Tenders → New tender → upload `tender_sample.pdf` | Show the requirements appearing as **AI draft**, each with the source clause and page. Open one and show the rule expression. Try **Publish**: refused while drafts remain. Approve all, publish. "AI drafts. The officer approves. Nothing unapproved goes live." |
| 1:05–1:40 | Bidder (Shakti): pre-flight with `bid_noncompliant.pdf` | Show the score, the red requirements and the **fix list** ordered by mandatory and points. "Bidders see the same checks before the deadline, privately." |
| 1:40–2:20 | Bidder (Navachar): official bid with `bid_navachar_cancelled_gst.pdf` → Officer opens it | The headline case: GST check says **Match**, name 100%, but the timeline shows **Cancelled on 1 Dec 2026**, so on the due date (15 Dec) the requirement is **Non-compliant**. Score ring is red even at 90/100 because a mandatory requirement failed. "Matching is not compliance." |
| 2:20–2:50 | Same report | Point out the tier badges (T1 registry, T3 document), the as-of date line, and an evidence chip that opens the PDF at the highlighted value. |
| 2:50–3:25 | Admin: Dashboard → **Simulate outage** on GST → Vardhan submits `bid_vardhan.pdf` | GST requirement goes to **Manual review** with "official source unavailable": no fresh record in the cache. "An outage never becomes a pass." Restore the source and run a pre-flight: now **Verified**, because the suspension starts 10 Jan 2027, after the due date. (A bidder checked within the tender's freshness window is served from the timestamped cache instead; the report shows a cache icon.) |
| 3:25–3:50 | Bidder uploads `oem_letter_injection.pdf` with a bid | Document gets **Injection flagged**; the OEM requirement goes to manual review; the suggestion is not Compliant. "Uploaded documents are untrusted, including to the AI." |
| 3:50–4:15 | Officer: copilot → "Why is this bid not compliant?" → Override one requirement with a reason → Record decision | The copilot answers with citations from this bid only. The override keeps the engine's result beside it. |
| 4:15–4:30 | Audit log → **Verify chain**, then the officer dashboard | "Every step is in a hash-chained log. Edit one row and verification shows exactly where." Show the closed tender's five bids (one per outcome). Close on the README held-out table: "We tested on document styles the extractor had never seen: 94% of verdicts right, and **zero** wrong passes, including scans and phone photos. What it can't read goes to an officer, never through." Then 0 cross-bidder leaks. |

Tips: keep the mouse slow, zoom the browser to 110–125%, cut waiting time in editing, and keep the recording under
5:00 including the title.

Likely judge questions, one line each:
- "Does the officer still read everything?" No: on unseen documents 94% of verdicts are final; only the rest (6%) go to manual review, each with the page that needs a look.
- "Are the registries real?" GST has a live provider adapter, written and tested; it switches on with a provider key (the official portal has a CAPTCHA, so real systems use a GSP). The demo runs on mocks with real status histories; MCA, Udyam and EPFO plug in the same way.
- "What does the AI decide?" Nothing. It drafts rules and fills descriptive fields; verdicts come from the rule engine and the officer.
