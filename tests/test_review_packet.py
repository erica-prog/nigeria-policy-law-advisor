"""The lawyer review packet and the sign-off fields (docs/39 D4, docs/42).

A sign-off is a name and a date in the data file; half of one, or the old
yes/no flag, fails at load. The packet in docs/review/ is generated from the
data and must match it, so a data change without a rebuild fails here."""

import json
import shutil
from datetime import date, timedelta

import pytest
import yaml

from policy_advisor.jurisdictions import load_taxonomy
from policy_advisor.playbooks import InvalidPlaybook, parse_playbook
from policy_advisor.signoff import InvalidSignOff, SignOff, read_signoff
from policy_advisor.sources import load_seed
from scripts import build_review_packet as packet


def test_empty_fields_mean_not_reviewed():
    signoff = read_signoff({"reviewed_by": None, "reviewed_on": None}, "x")
    assert signoff == SignOff() and not signoff.signed
    assert signoff.describe() == "Not yet reviewed by a lawyer."


def test_a_name_and_a_date_are_a_sign_off_from_json_or_yaml():
    from_json = read_signoff({"reviewed_by": " A. Lawyer ", "reviewed_on": "2026-12-01"}, "x")
    from_yaml = read_signoff(yaml.safe_load("reviewed_by: A. Lawyer\nreviewed_on: 2026-12-01"), "x")
    assert from_json == from_yaml == SignOff("A. Lawyer", date(2026, 12, 1))
    assert from_json.describe() == "Reviewed by A. Lawyer on 2026-12-01."


@pytest.mark.parametrize(
    ("raw", "words"),
    [
        ({"reviewed_by": "A. Lawyer"}, "both"),
        ({"reviewed_on": "2026-12-01"}, "both"),
        ({"reviewed_by": "A. Lawyer", "reviewed_on": "1 December"}, "a date like"),
        ({"reviewed_by": True, "reviewed_on": "2026-12-01"}, "lawyer's name"),
        ({"reviewed_by_lawyer": True}, "was replaced"),
        (
            {"reviewed_by": "A. Lawyer", "reviewed_on": (date.today() + timedelta(1)).isoformat()},
            "future",
        ),
    ],
)
def test_a_half_recorded_review_is_refused(raw, words):
    with pytest.raises(InvalidSignOff, match=words):
        read_signoff(raw, "the file")


def test_the_taxonomy_carries_its_sign_off():
    taxonomy = load_taxonomy()
    assert taxonomy.signoff == SignOff() and taxonomy.reviewed_by_lawyer is False


def test_a_playbook_with_half_a_sign_off_does_not_load():
    path = packet.PLAYBOOKS / "immigration" / "ng.yaml"
    raw = yaml.safe_load(path.read_text())
    assert parse_playbook(dict(raw), origin="x").signoff == SignOff()
    with pytest.raises(InvalidPlaybook, match="both reviewed_by and reviewed_on"):
        parse_playbook({**raw, "reviewed_by": "A. Lawyer"}, origin="x")


def test_a_registry_row_with_the_old_flag_does_not_load(tmp_path):
    raw = json.loads(packet.SEED.read_text())
    raw["sources"][0] = {**raw["sources"][0], "reviewed_by_lawyer": True}
    path = tmp_path / "seed.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(InvalidSignOff, match="source web-official-ng"):
        load_seed(str(path))


def test_the_packet_in_the_repository_matches_the_data():
    stale = [
        name
        for name, text in packet.build().items()
        if (packet.OUT_DIR / name).read_text(encoding="utf-8") != text
    ]
    assert not stale, f"rebuild with: uv run python -m scripts.build_review_packet ({stale})"
    assert packet.main(["--check"]) == 0


def test_a_recorded_sign_off_shows_on_its_page_and_in_the_status(tmp_path, monkeypatch):
    copy = tmp_path / "playbooks"
    shutil.copytree(packet.PLAYBOOKS, copy)
    target = copy / "investigations" / "ng.yaml"
    target.write_text(
        target.read_text()
        .replace("reviewed_by: null", "reviewed_by: A. Lawyer")
        .replace("reviewed_on: null", "reviewed_on: 2026-12-01")
    )
    monkeypatch.setattr(packet, "PLAYBOOKS", copy)
    pages = packet.build()
    assert "1 of 4 signed off" in pages["README.md"]
    assert "Reviewed by A. Lawyer on 2026-12-01." in pages["04-playbooks.md"]
    assert pages["04-playbooks.md"].count("Not yet reviewed by a lawyer.") == 3
    assert packet.main(["--check"]) == 1  # docs/review no longer matches the data


def test_the_judge_sample_spreads_over_kinds_and_leaves_room_for_the_lawyer():
    rows = [
        {"id": f"{kind}-{n}", "kind": kind, "text": "An answer.", "judge": {"verdict": "PASS"}}
        for kind in ("injection", "citations", "research")
        for n in range(6)
    ] + [{"id": "unjudged", "kind": "routing", "text": "x"}]
    page = packet.judge_sample(
        {"model": "m", "judge_model": "j", "judge_prompt_version": "1", "rows": rows}, limit=6
    )
    chosen = [line for line in page.splitlines() if line.startswith("## ")]
    assert len(chosen) == 6 and "unjudged" not in page
    assert {line.split("(")[1] for line in chosen} == {"injection)", "citations)", "research)"}
    assert page.count("**Your verdict:**") == 6
