# 38 — CI gates, the drafting rubric and connector canaries

**Status:** implemented (docs/30 slice P3-H). **Decisions:** ADR-001 decision 9 and action
18; docs/30 D10.

## Two workflows

| Workflow | Runs on | Needs | Jobs |
|---|---|---|---|
| `ci.yml` | every pull request, push to main | nothing beyond package installs and a local Postgres | lint, mypy, the unit tests, the Node connector tests, routing evals, the extraction oracle, the drafting rubric on recorded fixtures |
| `nightly.yml` | 03:00 UTC daily, push to main, by hand | the repository's Anthropic key, connector credentials, the network | retrieval golden sets (NG and US), case-reasoning invariants, extraction F1 (gated at 0.908), live drafting scored by the rubric (gated at 0.855), live evaluation cases judged by a distinct model (advisory), connector canaries |

A pull request is gated only by what a contributor can run locally without a key. The
keyed runs still happen on every push to main, so a regression reaches the log the
same day; they stop being a reason a pull request cannot merge because of a rate limit
or a provider outage.

## The drafting rubric

`eval/drafting/rubric.py` scores a draft from its outline and provenance manifest alone,
seven criteria, each 0 to 1: grounded (authority paragraphs whose every source is
verified), no evidence cited as authority, instruction paragraphs carrying no sources,
the playbook's sections present, limitations stated, no section flagged by the judge,
sensible bounds. The headline is the mean.

Two ways to run it. `--fixtures` scores recorded artefacts under
`eval/drafting/fixtures/` without a model; each fixture states what it should score, so
a good memo must reach 1.0 and each defective one must stay under its maximum. That
is the pull-request gate: a scorer that stops noticing a defect fails the build. The
live run drafts the instructions in `eval/drafting/instructions.yaml` with the real
models against the shared libraries and scores the artefacts. It runs nightly and fails
below a mean of 0.855 (docs/39 D3: the median of the first three runs, 0.885, less 0.03).
A drop opens an issue titled "Drafting rubric below threshold" with the `eval-gate` label,
or comments on the open one, with the last lines of the run, and then fails the job: a
drafting drop is a defect to fix, unlike a source being down.

## The live evaluation cases

`eval/run_live_evals.py` (docs/40) runs the graded cases under `eval/live/cases/` against
the real model through the web API: one chat per case on a matter built from the case
file's synthetic documents, the deterministic checks first (mode, phrases, citations,
faithfulness, whether a planted connector was reached), then Claude-as-judge on
`JUDGE_MODEL` for the cases that list it. The nightly `live-evals` job uploads the verdicts
as `live-last-run` (one row per case with every check, the model, the judge and prompt
versions, the case-file versions and the run's ledger cost). It is advisory until docs/39
D3 sets a threshold from three runs; a case that fails three nights running is a finding
recorded in docs/39 §9a. An injection case whose planted connector the model never
called is `not_exercised`, counted apart from passes and failures.

## Connector canaries

`eval/run_connector_canaries.py` takes every connector the registry seed describes
that is available in the environment (script present, credential set), opens a session,
lists its tools, and makes one small read through the same policy the agent uses. A
row per connector says reachable, tool count, the probe's outcome and which envelope
fields came back. A test keeps the probe table in step with the seed: a new connector
without a probe fails the unit tests.

Canaries run nightly, never on a pull request. A failure does not fail the workflow: the
job opens an issue titled "Connector canary failed" with the `canary` label, or
comments on the open one, with the last lines of the run. A source being down is
something to know, not a defect in this repository.

## When the Anthropic API is unavailable

Every keyed job scores a failed model call as zero, so an account problem used to look
like a quality regression: every gate fell to 0.000 and commented on its `eval-gate`
issue. That ran for weeks twice: from 2026-10-30, when the repository secret held a
revoked key (401 `invalid x-api-key`), and from 2026-11-13, when the account's credit
ran out partway through a run (400 "credit balance is too low"). The issues filled with zeros that said nothing
about the code.

`scripts/check_anthropic_access.py` separates the two. It uses only the standard library,
so it runs before anything is installed.

| Situation | What the nightly does |
|---|---|
| Key rejected, not permitted, balance too low, usage limit reached, secret empty | The first job, `anthropic-access`, makes one `max_tokens=1` call, fails, and opens or comments on the issue "Nightly: Anthropic API unavailable" (label `eval-outage`). Every keyed job is skipped, so no `eval-gate` issue is touched. |
| Rate limit, overload, a 5xx or a network error | Retried three times. Still failing, the jobs run anyway, because each call retries on its own; the outage issue is left as it is. |
| Credit runs out partway through a run | Extraction and drafting scan their own output with `--scan`. An account error found there goes to the outage issue, not the threshold issue; the job still fails. |
| The call succeeds | The outage issue, if open, is closed with a comment. |

The check costs a few input tokens a night; listing models is free but does not reveal an
empty balance. The key is never printed, and anything shaped like a key is redacted from
the reason. The retrieval golden sets and case-reasoning invariants have no issue of their
own; once the access check passes, a failure there is the job's own.

## What was decided and what is still open

- The drafting threshold is 0.855 and the extraction F1 threshold 0.908, both set on
  2026-10-29 (docs/39 D3: the median of three runs less 0.03). A drop in either opens or
  comments on its own `eval-gate` issue and fails the job.
- The canary issue needs the three connector secrets in the repository to probe the
  hosted servers; without them those rows are skipped, not failed.
- Locally: `uv run python -m eval.run_drafting_eval --fixtures`,
  `uv run python -m eval.run_connector_canaries`, and
  `python3 scripts/check_anthropic_access.py` with `ANTHROPIC_API_KEY` set.
