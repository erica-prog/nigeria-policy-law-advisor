"""Is the Anthropic API usable with the configured key? (docs/38)

Every keyed nightly job scores a failed model call as zero. When the key is
revoked or the account runs out of credit, every job then "falls below its
threshold" and comments on the eval-gate issues, which reads as a quality
regression when nothing in the repository changed. That happened from
2026-10-30 (401 invalid x-api-key) and again from 2026-11-14 (400 credit
balance too low).

Two modes, both standard library only, so the nightly workflow can run this
before installing anything:

  python3 scripts/check_anthropic_access.py
      One messages call with max_tokens=1 (a few input tokens; listing models
      is free but does not reveal an empty balance). Exit 0 when usable or
      when the failure is transient (rate limit, overload, 5xx, network),
      because the jobs retry those themselves; exit 3 when the key, its
      permissions, the balance or the usage limit makes every call fail.

  python3 scripts/check_anthropic_access.py --scan FILE
      Look in an eval's output for the same account errors, for a balance
      that runs out partway through a run. Exit 3 and print the reason when
      found, exit 0 otherwise.

The reason goes to stdout, to `GITHUB_OUTPUT` as `reason=` and `available=`
when that variable is set, and as an `::error::` annotation. The key itself
is never printed; anything shaped like one is redacted from the reason.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

API_URL = "https://api.anthropic.com/v1/messages"
DEFAULT_MODEL = "claude-haiku-5-5"
OUTAGE_EXIT = 3

# Messages from the API's own error bodies. They say the account, not the
# code, is the problem, so every call in the run fails the same way.
ACCOUNT_MARKERS: tuple[tuple[str, str], ...] = (
    ("authentication_error", "the Anthropic API rejected the key (authentication_error)"),
    ("invalid x-api-key", "the Anthropic API rejected the key (invalid x-api-key)"),
    ("permission_error", "the key is not permitted to use the API (permission_error)"),
    ("credit balance is too low", "the Anthropic account's credit balance is too low"),
    ("api usage limits", "the Anthropic account reached its API usage limit"),
)

KEY_SHAPE = re.compile(r"sk-ant-[A-Za-z0-9_\-]+")


@dataclass(frozen=True)
class Result:
    available: bool
    reason: str
    transient: bool = False


def redact(text: str) -> str:
    return KEY_SHAPE.sub("[redacted-key]", text)


def account_problem(text: str) -> str | None:
    """The account error in `text`, if any (case-insensitive)."""
    lowered = text.lower()
    for marker, reason in ACCOUNT_MARKERS:
        if marker in lowered:
            return reason
    return None


def classify(status: int, body: str, model: str) -> Result:
    """Turn one HTTP response into a verdict."""
    if 200 <= status < 300:
        return Result(True, f"the API answered a call to {model}")
    message = body
    try:
        error = json.loads(body).get("error") or {}
        message = f"{error.get('type', '')}: {error.get('message', '')}"
    except (ValueError, AttributeError):
        pass
    message = redact(message)[:300]
    known = account_problem(body)
    if known:
        return Result(False, f"{known}. HTTP {status}: {message}")
    if status == 401:
        return Result(False, f"the Anthropic API rejected the key. HTTP 401: {message}")
    if status == 403:
        return Result(False, f"the key is not permitted to use the API. HTTP 403: {message}")
    if status == 404:
        return Result(False, f"{model} is not available to this key. HTTP 404: {message}")
    if status == 429 or status >= 500:
        return Result(True, f"transient: HTTP {status}: {message}", transient=True)
    return Result(False, f"unexpected answer to the access check. HTTP {status}: {message}")


def _post(key: str, model: str, workspace: str, timeout: float) -> tuple[int, str]:
    headers = {
        "x-api-key": key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    if workspace.strip():
        headers["anthropic-workspace-id"] = workspace.strip()
    payload = {"model": model, "max_tokens": 1, "messages": [{"role": "user", "content": "ok"}]}
    request = urllib.request.Request(
        API_URL, data=json.dumps(payload).encode(), headers=headers, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read().decode(errors="replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode(errors="replace")


def probe(
    key: str,
    model: str,
    workspace: str = "",
    *,
    post=_post,
    attempts: int = 3,
    sleep=time.sleep,
) -> Result:
    if not key.strip():
        return Result(False, "ANTHROPIC_API_KEY is empty: the repository secret is missing")
    result = Result(True, "not checked", transient=True)
    for attempt in range(attempts):
        try:
            status, body = post(key.strip(), model, workspace, 30.0)
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            result = Result(True, f"transient: {redact(str(error))[:200]}", transient=True)
        else:
            result = classify(status, body, model)
        if not result.transient:
            return result
        if attempt < attempts - 1:
            sleep(2**attempt)
    return result


def report(result: Result, output: str | None) -> int:
    if result.available:
        print(("warning: " if result.transient else "ok: ") + result.reason)
    else:
        print(f"::error::Anthropic API unavailable - {result.reason.replace('::', ' -- ')}")
    if output:
        with open(output, "a", encoding="utf-8") as handle:
            handle.write(f"available={'true' if result.available else 'false'}\n")
            handle.write(f"transient={'true' if result.transient else 'false'}\n")
            handle.write(f"reason={result.reason.splitlines()[0] if result.reason else ''}\n")
    return 0 if result.available else OUTAGE_EXIT


def main(argv: list[str] | None = None, *, post=_post) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scan", type=Path, help="look for account errors in this file")
    parser.add_argument("--model", default=os.environ.get("ACCESS_CHECK_MODEL", DEFAULT_MODEL))
    args = parser.parse_args(argv)
    output = os.environ.get("GITHUB_OUTPUT")
    if args.scan is not None:
        text = args.scan.read_text(errors="replace") if args.scan.exists() else ""
        found = account_problem(text)
        result = Result(False, found) if found else Result(True, "no account errors in the output")
        return report(result, output)
    result = probe(
        os.environ.get("ANTHROPIC_API_KEY", ""),
        args.model,
        os.environ.get("ANTHROPIC_WORKSPACE_ID", ""),
        post=post,
    )
    return report(result, output)


if __name__ == "__main__":
    sys.exit(main())
