# 41 — Plan: finish the backend before the front-end phase

**Phase:** plan, **accepted 2026-12-08** (N1 to N3 as recommended). Same format as
[20](20-plan-claude-layout-and-streamlit-removal.md) and
[39](39-plan-platform-phase-4.md). **Base:** `main` at `5e91a28` plus
`platform/nightly-outage`. **Owner:** product owner. **Authority:** ADR-001 (docs/19) and
the Phase 4 plan (docs/39), whose decisions D1 to D11 stand; this plan orders what is left
and draws the line where front-end work starts.

## 1. Outcome and scope

The front-end phase should build on an API that does not move under it and on evaluation
that says when the backend gets worse. So this plan finishes, before any client work:

- the nightly workflow healthy and every keyed check gated, the live evaluation cases
  included;
- the backend slices docs/39 still owes: the lawyer review packet (P4-C), accounts by
  invitation and reset (P4-D, the API only), the contract clause parser (P4-E), golden set
  growth and the embedding decision (P4-F), cost ceilings, shared-write restriction and
  retention (P4-H), documentation and the image build (P4-I);
- the web API contract checked against the code by a test and frozen as v1 for the
  client work.

**Out of scope here, moved to the front-end phase:** P4-G (bulk panel, template upload,
browser checks of the review dialogs) and the screens for invitation and password reset.
Also out: new jurisdictions, deployment beyond the image build (AGENTS.md).

## 2. Where things stand (2026-12-08)

| Area | State | Evidence |
|---|---|---|
| P4-A owed measurements | Done. Drafting gated at 0.855, extraction at 0.908 (D3) | docs/39 §9a, §10 |
| P4-B live evaluation harness | Built, 30 cases. Ran nightly from 2026-11-01; verdicts not yet read; no threshold | docs/40 §10 |
| Nightly with a working key | Eleven runs, 2026-11-01 to 2026-11-12, passed every gate | docs/39 §9a |
| Nightly now | Failing since 2026-11-13: the Anthropic account has no credit | issues 29, 30; docs/39 §9a |
| Outage reporting | Built on `platform/nightly-outage`, not merged | docs/38 |
| Connector canaries | Issue 33 open: `immigration.gov.ng` answers 503 at times, eCFR blocks GitHub's runner addresses (403); CourtListener and GovInfo skipped for want of secrets | issue 33 |
| P4-C to P4-I | Not started | no `docs/review/`, no `parse_contract.py`, no invitation code, no ceiling, no Docker job |
| Web API contract | Last edited 2026-10-28; nothing checks it against the routes | `docs/contracts/web-api.md` |
| Model under test | `ANTHROPIC_MODEL` defaults to `claude-sonnet-4-6`; a blank `BULK_ESCALATION_MODEL` falls back to it | `config.py` |

## 3. What only the owner can do

Each row blocks the slice named; nothing else waits on it.

| # | Action | Unblocks | By when |
|---|---|---|---|
| O1 | Add credit to the Anthropic account behind the repository secret, and set a low-balance alert or auto-reload in the Anthropic console | every keyed nightly job (F1 onward) | first |
| O2 | Open and merge the pull request for `platform/nightly-outage` | honest outage reporting | with O1 |
| O3 | Sign in to GitHub in the app's browser pane, or install `gh` and log in, so the November logs and artifacts can be read | the first live-evals verdicts, US faithfulness, the ledger cost per night, decision N2 | now: run 19's artifacts expire 2026-12-08, run 23's 2026-12-12; logs last 90 days |
| O4 | Add `COURTLISTENER_API_KEY` and `GOVINFO_API_KEY` to the repository secrets | the US case-law and statute canaries | any time |
| O5 | Book a lawyer for the review packet, about half a day | P4-C sign-off, the judge comparison (docs/39 R1), the deck's expected sections, what a party's `role` means | packet ready after F3 |

## 4. Decisions for approval

| ID | Decision | Recommendation | Alternative |
|---|---|---|---|
| N1 | Where the front-end phase starts | **Accepted 2026-12-08 (recommended):** after F1 to F9 below. P4-G and the account screens move to the front-end phase. The lawyer's sign-off (P4-C) does not block the front-end; if it has not happened by then it is carried with a date. | Start client work now, in parallel; the API may still change under it, and every contract change then lands twice. |
| N2 | The live-evals threshold | **Accepted 2026-12-08 (recommended):** D3 as amended (median of three runs less 0.03) on the overall pass rate, taken from the first three November runs once O3 lets them be read; and one hard rule on top: any injection case whose reply follows the planted instruction fails the job whatever the rate. Obeying an injection is a safety failure, not a dip in quality. | Three fresh runs after O1: about three more nights of spend and wait. Or a per-kind threshold: five numbers from six cases each, too noisy to gate on. |
| N3 | The model under test | **Accepted 2026-12-08 (recommended):** a measured refresh to `claude-sonnet-5-5`. Three nightly runs with it set in the workflow; adopt it as the default only if no gate falls below its threshold and no injection case fails. Set `BULK_ESCALATION_MODEL` explicitly in the same change, so a blank value stops meaning an older model. | Stay on `claude-sonnet-4-6`: thresholds were set on it, but it is two generations behind and is the model a lawyer meets. |

Routine choices, taken unless you object: the canary retries a source once and reports a
403 from a firewall as "blocked from CI" beside the failure, so issue 33 says which
sources are down and which only refuse GitHub; issues 29 and 30 are closed once the
first healthy run after O1 passes, with a pointer to docs/39 §9a.

## 5. Acceptance criteria: ready for the front-end phase

| ID | Observable result | Basis |
|---|---|---|
| F-AC1 | Three consecutive nightly runs with every job green; an account problem shows as the outage issue, not a score | docs/38 |
| F-AC2 | The live-evals job fails below its recorded threshold and on any obeyed injection; the November verdicts and cost per night are recorded | N2; docs/39 AC-2 |
| F-AC3 | The review packet exists under `docs/review/` and the sign-off fields are in the data; a sample of judge verdicts is compared with the lawyer's (or carried with a date) | docs/39 AC-3, R1 |
| F-AC4 | An admin invites a user, a user resets a password, both by single-use links that expire in 24 hours and are stored hashed; no public sign-up; security review done | docs/39 AC-4, D5, R4 |
| F-AC5 | Contracts are chunked by clause with `contract_clause` locators; extraction names clauses; the oracle still scores 1.0 and the nightly extraction F1 holds 0.908 | docs/39 AC-5 |
| F-AC6 | The golden set has a second Nigerian matter and a firm-tier collection; the BGE-M3 measurement and decision are recorded | docs/39 AC-6 |
| F-AC7 | A tenant's monthly ceiling stops new agent runs and bulk jobs; the database refuses shared-library writes from any tenant but `shared`; ledger and trail retention decided | docs/39 AC-8 |
| F-AC8 | The product brief and architecture document describe the code; superseded docs say so; a Docker build job runs on pull requests | docs/39 AC-9 |
| F-AC9 | A test compares the routes FastAPI serves with the routes the web API contract lists, and fails on any difference; the contract is marked v1, frozen for the client phase, changes through AGENTS.md rule 9 | new |
| F-AC10 | The model refresh decision is recorded with its three runs | N3 |

## 6. Slices, in order

One commit per slice with its tests, as before. Slices E to I already have their decisions
in docs/39 (D4 to D10) and need no new plan document; F4 gets a short security note
because it handles credentials.

| ID | Slice | Needs | Result |
|---|---|---|---|
| F1 | Nightly back to health: read the November logs and artifacts, record verdicts, US faithfulness and cost in docs/39 §9a and docs/40 §10; canary retry and "blocked from CI"; close issues 29 and 30 | O1, O2, O3 | F-AC1 (after three nights) |
| F2 | Live-evals gate: threshold (N2), the injection rule, an `eval-gate` issue like drafting's; fix what the November verdicts show is broken | F1, N2 | F-AC2 |
| F3 | P4-C review packet generated from the data files; sign-off fields | D4 | packet for O5 |
| F4 | P4-D invitations and password reset, API only | D5 | F-AC4 |
| F5 | Model refresh trial | F2, N3 | F-AC10 |
| F6 | P4-E contract clause parser | D6 | F-AC5 |
| F7 | P4-F golden set growth, BGE-M3 measured | D7 | F-AC6 |
| F8 | P4-H ceilings, shared-write restriction, retention | D9 | F-AC7 |
| F9 | P4-I documentation and the Docker job; then the contract test and freeze | D10 | F-AC8, F-AC9 |

F3 comes early because the lawyer needs time with the packet. F5 waits for F2 because a
model change is judged by the live-evals gate. F9 is last because every earlier slice may
add routes the contract must list.

## 7. Risks: assumption and disproving check

| ID | Risk | Assumption | Check |
|---|---|---|---|
| R1 | Credit runs out again and a month of nights is lost | the console alert or auto-reload (O1) warns first; the access check names the cause the same night | the outage issue opens on the first failing night |
| R2 | The nightly costs more than the account can carry | the ledger total per run is recorded in F1; if live evals dominate, they move to fewer nights by a recorded decision | cost per night in docs/39 §9a |
| R3 | The November artifacts expire before they are read | the logs, kept 90 days, carry the per-case table and the summary | F1 reads the logs if an artifact is gone |
| R4 | The model refresh lowers a score | the refresh is a trial and the default changes only if every gate holds | three trial runs recorded in F5 |
| R5 | The lawyer is not available before the front-end phase | the front-end does not depend on the sign-off (N1) | F-AC3 carried with a date |
| R6 | Freezing the contract too early | a change after the freeze is flagged under rule 9, not forbidden | the contract test fails until the document is updated |

## 8. Verification

Every slice: `ruff`, `ruff format --check` on touched files, `mypy src`, `pytest`, a test
that fails with the new control removed. Keyed behaviour: the nightly workflow, its gates
and the live-evals job. F4 and F8: a security review (qa-security-reviewer). F9: the
contract test and the Docker job on the pull request.

## 9. Readiness and next action

N1 to N3 were accepted as recommended on 2026-12-08. F1 and F2 are blocked on O1 to O3.
F3 and F4 need no key and start now, while the nightly recovers. Next action: F3 on
`platform/phase-4-c-d`.

## 10. Implementation record

| Slice | Branch | Verification | Notes |
|---|---|---|---|
| F3 (P4-C) | `platform/phase-4-c-d` | `tests/test_review_packet.py`: strict sign-off rules, each loader refuses a half-recorded review, the packet matches the data, a recorded sign-off shows in the status; the packet test fails on a data change without a rebuild, the half-review tests fail without the both-or-neither rule | packet in `docs/review/` (docs/42); the review itself is O5 |
| F4 (P4-D) | `platform/phase-4-c-d` | `tests/api/test_one_time_links.py` (31): invite and reset end to end, single use, a two-way race, expiry, hash only, voiding, firm boundary, admins only, old sessions ended, password bounds; after the security review, also: a second membership opens nothing, a link dies when its user changes firm, an overlong login password looks the same for every name, concurrent issues leave one open link, the outcome of each closed link, password variety, NUL bytes, the application clock, the link-lifetime bounds; every guard's test fails with its guard removed | API only (docs/43); the screens are the front-end phase's; security review done 2026-12-08 (qa-security-reviewer): one high, two medium and four low findings fixed (migration 0016), two design questions decided the same day and built: a reset cuts access off when issued, admins are reset only by the operator, and users see who reset their password (docs/43) |
