"""The nightly's Anthropic access check (docs/38): a rejected key or an empty
balance is reported as an outage, never as a low score, and a transient
failure does not stop the run. The bodies below are the two the nightly met:
401 from 2026-10-30, 400 credit balance from 2026-11-14."""

import json
from pathlib import Path

import pytest

from scripts.check_anthropic_access import (
    OUTAGE_EXIT,
    account_problem,
    classify,
    main,
    probe,
)

KEY = "sk-ant-api03-not-a-real-key-000000"


def body(kind: str, message: str) -> str:
    return json.dumps({"type": "error", "error": {"type": kind, "message": message}})


INVALID_KEY = body("authentication_error", "invalid x-api-key")
NO_CREDIT = body(
    "invalid_request_error",
    "Your credit balance is too low to access the Anthropic API. Please go to Plans & Billing "
    "to upgrade or purchase credits.",
)

# How the eval scripts print a failed call: the exception's str() inside their
# own report, not the HTTP body on its own.
DRAFTING_OUTPUT = """case                                score    grounded
ng-late-defence-memo                0.000        0.00
    ! model call failed: Error code: 400 - {'type': 'error', 'error': {'type': 'invalid_request_error', 'message': 'Your credit balance is too low to access the Anthropic API. Please go to Plans & Billing to upgrade or purchase credits.'}, 'request_id': 'req_x'}
mean rubric score: 0.000 over 3 draft(s)
mean 0.000 is below 0.855
"""
EXTRACTION_OUTPUT = """documents: 12  mean F1: 0.000  job: failed  spent_tokens: 0
job did not finish: 12 of 12 documents not extracted: licence-001-kola-obi.txt (Error code: 401 - {'type': 'error', 'error': {'type': 'authentication_error', 'message': 'invalid x-api-key'}, 'request_id': 'req_y'})
"""
LOW_SCORE_OUTPUT = """ng-consent-judgment-slides          0.763        0.94
    - 5 expected section(s) missing
mean rubric score: 0.834 over 3 draft(s)
mean 0.834 is below 0.855
"""


@pytest.mark.parametrize(
    ("status", "text", "words"),
    [
        (401, INVALID_KEY, "rejected the key"),
        (400, NO_CREDIT, "credit balance is too low"),
        (403, body("permission_error", "not allowed"), "not permitted"),
        (
            400,
            body("invalid_request_error", "You have reached your specified API usage limits."),
            "usage limit",
        ),
        (404, body("not_found_error", "model: claude-x"), "not available to this key"),
    ],
)
def test_an_account_problem_is_an_outage_with_its_reason(status, text, words):
    result = classify(status, text, "claude-haiku-5-5")
    assert not result.available and not result.transient
    assert words in result.reason


@pytest.mark.parametrize("status", [429, 500, 529])
def test_a_rate_limit_or_overload_does_not_stop_the_run(status):
    result = classify(status, body("overloaded_error", "Overloaded"), "claude-haiku-5-5")
    assert result.available and result.transient


def test_a_success_is_available():
    assert classify(200, "{}", "claude-haiku-5-5").available


def test_the_scan_finds_both_failures_the_nightly_met_and_passes_a_real_low_score():
    assert "credit balance" in (account_problem(DRAFTING_OUTPUT) or "")
    assert "rejected the key" in (account_problem(EXTRACTION_OUTPUT) or "")
    assert account_problem(LOW_SCORE_OUTPUT) is None


def test_an_empty_secret_is_an_outage_without_a_call():
    calls: list[str] = []

    def post(*args):
        calls.append("called")
        return 200, "{}"

    result = probe("  ", "claude-haiku-5-5", post=post)
    assert not result.available and "secret is missing" in result.reason and not calls


def test_transient_failures_are_retried_then_let_through():
    answers = iter([(529, "{}"), (529, "{}"), (529, "{}")])
    waits: list[float] = []
    result = probe(KEY, "m", post=lambda *a: next(answers), sleep=waits.append)
    assert result.available and result.transient and waits == [1, 2]


def test_a_transient_failure_then_an_account_error_reports_the_account_error():
    answers = iter([(529, "{}"), (400, NO_CREDIT)])
    result = probe(KEY, "m", post=lambda *a: next(answers), sleep=lambda s: None)
    assert not result.available and "credit balance" in result.reason


def test_main_exits_3_writes_the_outputs_and_never_prints_the_key(tmp_path, monkeypatch, capsys):
    seen: dict[str, str] = {}

    def post(key, model, workspace, timeout):
        seen.update(key=key, workspace=workspace, model=model)
        return 401, body("authentication_error", f"invalid x-api-key {KEY}")

    output = tmp_path / "github_output"
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.setenv("ANTHROPIC_WORKSPACE_ID", "wrkspc_test")
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    assert main([], post=post) == OUTAGE_EXIT
    assert seen == {"key": KEY, "workspace": "wrkspc_test", "model": "claude-haiku-5-5"}
    printed = capsys.readouterr().out
    written = output.read_text()
    assert "::error::Anthropic API unavailable" in printed
    assert "available=false" in written and "transient=false" in written
    assert KEY not in printed and KEY not in written and "[redacted-key]" in written


def test_main_scan_mode(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    outage, low = tmp_path / "outage.txt", tmp_path / "low.txt"
    outage.write_text(DRAFTING_OUTPUT)
    low.write_text(LOW_SCORE_OUTPUT)
    assert main(["--scan", str(outage)]) == OUTAGE_EXIT
    assert main(["--scan", str(low)]) == 0
    assert main(["--scan", str(tmp_path / "absent.txt")]) == 0
