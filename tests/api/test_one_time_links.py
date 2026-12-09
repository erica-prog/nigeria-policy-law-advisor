"""Invitations and password reset by one-time link (docs/43; docs/39 D5).

Each guard named in docs/43's threat table has a test here: single use, a
race between two completions, expiry, a new link voiding the old, only a
hash stored, no reach into another firm, admins only, old sessions ended,
and the password bounds."""

import hashlib
import threading

import pytest
from fastapi.testclient import TestClient

from policy_advisor import tenancy
from policy_advisor.api import one_time_links as links
from policy_advisor.api.credentials import create_user
from policy_advisor.db import connect
from tests.api.conftest import USERS

NEW_PASSWORD = "correct horse battery"


def _admin(api, name="ada", tenant="default"):
    create_user(name, f"{name.title()} Admin", f"{name}-pass-12345", rounds=4)
    tenancy.add_user_to_tenant(name, tenant, "admin")
    return api.login(name, f"{name}-pass-12345")


def _anonymous(api) -> TestClient:
    return TestClient(api.app, raise_server_exceptions=False)


def _invite(admin, username="carol", role="lawyer"):
    response = admin.post(
        "/api/tenant/invitations",
        json={"username": username, "display_name": "Carol Counsel", "role": role},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _complete(client, token, password=NEW_PASSWORD):
    return client.post(
        "/api/auth/one-time-link/complete", json={"token": token, "password": password}
    )


def test_an_invited_colleague_sets_a_password_and_logs_in(api):
    ada = _admin(api)
    link = _invite(ada, role="reviewer")
    assert link["purpose"] == "invite" and link["link_path"] == f"/#/set-password/{link['token']}"

    anonymous = _anonymous(api)
    refused = anonymous.post("/api/auth/login", json={"username": "carol", "password": "x" * 12})
    assert refused.status_code == 401  # no password until the link is used

    info = anonymous.post("/api/auth/one-time-link", json={"token": link["token"]})
    assert info.status_code == 200
    assert info.json()["username"] == "carol" and info.json()["purpose"] == "invite"

    assert _complete(anonymous, link["token"]).status_code == 204
    carol = api.login("carol", NEW_PASSWORD)
    me = carol.get("/api/me").json()
    assert me["tenant_id"] == "default" and me["role"] == "reviewer"


def test_a_link_works_once(api):
    link = _invite(_admin(api))
    anonymous = _anonymous(api)
    assert _complete(anonymous, link["token"]).status_code == 204
    again = _complete(anonymous, link["token"], "another long password")
    assert again.status_code == 410 and again.json()["error"]["code"] == "link_invalid"
    assert (
        anonymous.post("/api/auth/one-time-link", json={"token": link["token"]}).status_code == 410
    )


def test_two_completions_at_once_only_one_wins(api):
    link = _invite(_admin(api))
    results: list[int] = []

    def attempt(password):
        results.append(_complete(_anonymous(api), link["token"], password).status_code)

    threads = [
        threading.Thread(target=attempt, args=(p,))
        for p in ("first long password", "second long password")
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results) == [204, 410]


def test_an_expired_link_is_refused(api):
    link = _invite(_admin(api))
    with connect() as conn:
        conn.execute(
            "UPDATE one_time_links SET expires_at = now() - interval '1 minute' "
            "WHERE token_hash = %s",
            (links.token_hash(link["token"]),),
        )
    assert _complete(_anonymous(api), link["token"]).status_code == 410


def test_only_the_hash_is_stored(api):
    link = _invite(_admin(api))
    with connect() as conn:
        rows = conn.execute("SELECT token_hash FROM one_time_links").fetchall()
    stored = [r["token_hash"] for r in rows]
    assert stored == [hashlib.sha256(link["token"].encode()).hexdigest()]
    assert link["token"] not in stored


def test_a_new_reset_link_voids_the_old_one(api):
    ada = _admin(api)
    first = ada.post("/api/tenant/users/alice/reset-link")
    second = ada.post("/api/tenant/users/alice/reset-link")
    assert first.status_code == second.status_code == 201
    anonymous = _anonymous(api)
    assert _complete(anonymous, first.json()["token"]).status_code == 410
    assert _complete(anonymous, second.json()["token"]).status_code == 204
    api.login("alice", NEW_PASSWORD)


def test_issuing_a_reset_cuts_off_access_at_once(api):
    """Decision 2 (docs/43): the old password and every session stop working
    when the link is issued, before anyone uses it."""
    alice = api.login("alice")
    assert alice.get("/api/me").status_code == 200
    token = _admin(api).post("/api/tenant/users/alice/reset-link").json()["token"]

    assert alice.get("/api/me").status_code == 401
    old_password = _anonymous(api).post(
        "/api/auth/login", json={"username": "alice", "password": USERS["alice"]}
    )
    assert old_password.status_code == 401
    assert _complete(_anonymous(api), token).status_code == 204
    api.login("alice", NEW_PASSWORD)


def test_a_reset_ends_every_older_session(api):
    alice = api.login("alice")
    assert alice.get("/api/me").status_code == 200
    token = _admin(api).post("/api/tenant/users/alice/reset-link").json()["token"]
    assert _complete(_anonymous(api), token).status_code == 204

    old = alice.get("/api/me")
    assert old.status_code == 401 and old.json()["error"]["code"] == "unauthenticated"
    assert alice.get("/api/session").json()["user"] is None
    assert alice.get("/api/matters").status_code == 401
    fresh = api.login("alice", NEW_PASSWORD)
    assert fresh.get("/api/me").status_code == 200


def test_an_admin_cannot_reach_another_firms_user(api):
    tenancy.create_tenant("firm-b", "Firm B")
    bea = _admin(api, "bea", "firm-b")
    foreign = bea.post("/api/tenant/users/alice/reset-link")
    unknown = bea.post("/api/tenant/users/nobody/reset-link")
    assert foreign.status_code == unknown.status_code == 404
    assert foreign.json() == unknown.json()


def test_only_an_admin_invites_or_resets(api):
    alice = api.login("alice")
    invite = alice.post("/api/tenant/invitations", json={"username": "dan", "display_name": "Dan"})
    reset = alice.post("/api/tenant/users/bob/reset-link")
    assert invite.status_code == reset.status_code == 403
    assert _anonymous(api).post("/api/tenant/users/bob/reset-link").status_code == 401


def test_an_invitation_never_overwrites_an_account(api):
    ada = _admin(api)
    taken = ada.post(
        "/api/tenant/invitations", json={"username": "alice", "display_name": "Imposter"}
    )
    assert taken.status_code == 409 and taken.json()["error"]["code"] == "user_exists"
    api.login("alice")  # the old password still works
    bad = ada.post("/api/tenant/invitations", json={"username": "Bad Name", "display_name": "x"})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "invalid_invitation"


@pytest.mark.parametrize(
    ("password", "words"), [("short pass", "at least 12"), ("é" * 37, "at most 72 bytes")]
)
def test_password_bounds_leave_the_link_usable(api, password, words):
    link = _invite(_admin(api))
    response = _complete(_anonymous(api), link["token"], password)
    assert response.status_code == 400 and words in response.json()["error"]["message"]
    assert _complete(_anonymous(api), link["token"]).status_code == 204


def test_the_password_cannot_be_the_username():
    with pytest.raises(links.WeakPassword, match="username"):
        links.check_password("carolcarolcarol", "CarolCarolCarol")
    links.check_password("carolcarolcarol", NEW_PASSWORD)


# Guards added after the F4 security review (docs/43, "Found in review").


def test_a_second_membership_does_not_open_another_firms_account(api):
    """bob's own firm is default. A later row placing him in firm-a too (what
    `manage_tenants add-user` does) must not let firm-a's admin reset him."""
    tenancy.create_tenant("firm-a", "Firm A")
    tenancy.add_user_to_tenant("bob", "firm-a", "lawyer")
    ada = _admin(api, "ada", "firm-a")
    response = ada.post("/api/tenant/users/bob/reset-link")
    assert response.status_code == 404 and response.json()["error"]["code"] == "user_not_found"
    api.login("bob")  # untouched


def test_a_link_dies_when_the_user_leaves_the_firm(api):
    tenancy.create_tenant("firm-b", "Firm B")
    token = _admin(api).post("/api/tenant/users/bob/reset-link").json()["token"]
    with connect() as conn:  # an operator moves bob to firm-b
        conn.execute("DELETE FROM tenant_users WHERE username = 'bob'")
    tenancy.add_user_to_tenant("bob", "firm-b", "lawyer")
    anonymous = _anonymous(api)
    assert anonymous.post("/api/auth/one-time-link", json={"token": token}).status_code == 410
    assert _complete(anonymous, token).status_code == 410
    fresh = _admin(api, "bea", "firm-b").post("/api/tenant/users/bob/reset-link")
    assert _complete(anonymous, fresh.json()["token"]).status_code == 204  # his new firm's
    api.login("bob", NEW_PASSWORD)


def test_an_overlong_password_at_login_says_nothing_about_the_account(api):
    _invite(_admin(api))  # carol exists with no password yet
    anonymous = _anonymous(api)
    answers = [
        anonymous.post("/api/auth/login", json={"username": name, "password": "x" * 80})
        for name in ("alice", "nobody", "carol")
    ]
    assert [a.status_code for a in answers] == [401, 401, 401]
    assert len({a.text for a in answers}) == 1


def test_two_links_issued_at_once_leave_one_open(api):
    ada = _admin(api)
    statuses: list[int] = []

    def issue():
        statuses.append(ada.post("/api/tenant/users/alice/reset-link").status_code)

    threads = [threading.Thread(target=issue) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert statuses == [201] * 4
    with connect() as conn:
        open_links = conn.execute(
            "SELECT count(*) AS n FROM one_time_links WHERE username = 'alice' AND used_at IS NULL"
        ).fetchone()["n"]
    assert open_links == 1


def test_the_record_says_which_link_set_the_password(api):
    ada = _admin(api)
    first = ada.post("/api/tenant/users/alice/reset-link").json()["token"]
    second = ada.post("/api/tenant/users/alice/reset-link").json()["token"]
    third = ada.post("/api/tenant/users/alice/reset-link").json()["token"]
    assert _complete(_anonymous(api), second).status_code == 410  # voided by the third
    assert _complete(_anonymous(api), third).status_code == 204
    with connect() as conn:
        rows = conn.execute("SELECT token_hash, outcome FROM one_time_links").fetchall()
    outcome = {r["token_hash"]: r["outcome"] for r in rows}
    assert outcome == {
        links.token_hash(first): "voided",
        links.token_hash(second): "voided",
        links.token_hash(third): "completed",
    }


@pytest.mark.parametrize("password", [" " * 12, "aaaaaaaaaaaa", "abababababab"])
def test_a_password_needs_some_variety(password):
    with pytest.raises(links.WeakPassword, match="different characters"):
        links.check_password("carol", password)


def test_nul_bytes_are_refused_not_crashed(api):
    ada = _admin(api)
    anonymous = _anonymous(api)
    answers = [
        ada.post("/api/tenant/invitations", json={"username": "dan", "display_name": "D\x00n"}),
        anonymous.post("/api/auth/login", json={"username": "ali\x00ce", "password": "x" * 12}),
        anonymous.post("/api/auth/one-time-link", json={"token": "t" * 30 + "\x00"}),
    ]
    assert [a.status_code for a in answers] == [422, 422, 422]
    assert ada.post("/api/tenant/users/al%00ice/reset-link").status_code == 404


def test_the_cut_off_uses_the_application_clock(api, monkeypatch):
    """Session issue times come from this process (sessions.py), so the
    password-change time must too; the database clock may differ."""
    from datetime import UTC, datetime

    fixed = datetime(2031, 1, 2, 3, 4, 5, tzinfo=UTC)

    class _Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed

    token = _admin(api).post("/api/tenant/users/alice/reset-link").json()["token"]
    monkeypatch.setattr(links, "datetime", _Clock)
    assert _complete(_anonymous(api), token).status_code == 204
    with connect() as conn:
        stamped = conn.execute(
            "SELECT password_changed_at FROM users WHERE username = 'alice'"
        ).fetchone()["password_changed_at"]
    assert stamped == fixed


@pytest.mark.parametrize("hours", [0, -1, 169])
def test_link_lifetime_is_bounded(hours):
    from pydantic import ValidationError

    from policy_advisor.config import Settings

    with pytest.raises(ValidationError):
        Settings(one_time_link_hours=hours)


# Decision 1 (docs/43): admins are reset by the operator; resets are shown.


def test_an_admin_cannot_reset_another_admin_or_themselves(api):
    ada = _admin(api)
    _admin(api, "abe")  # a second admin in the same firm
    for target in ("abe", "ada"):
        refused = ada.post(f"/api/tenant/users/{target}/reset-link")
        assert refused.status_code == 403
        assert refused.json()["error"]["code"] == "admin_reset_by_operator"
    assert ada.get("/api/me").status_code == 200  # refused before anything was cut off
    api.login("abe", "abe-pass-12345")
    with connect() as conn:
        assert conn.execute("SELECT count(*) AS n FROM one_time_links").fetchone()["n"] == 0


def test_the_operator_resets_an_admin(api, capsys):
    from scripts import manage_tenants

    _admin(api)
    assert manage_tenants.main(["reset-link", "ada"]) == 0
    printed = capsys.readouterr().out
    token = printed.split("/#/set-password/")[1].split()[0]
    assert _complete(_anonymous(api), token).status_code == 204
    me = api.login("ada", NEW_PASSWORD).get("/api/me").json()
    assert me["role"] == "admin"
    assert [n["issued_by"] for n in me["recent_password_resets"]] == [links.OPERATOR]


def test_the_user_sees_who_reset_their_password(api):
    before = api.login("alice").get("/api/me").json()
    assert before["recent_password_resets"] == []
    token = _admin(api).post("/api/tenant/users/alice/reset-link").json()["token"]
    assert _complete(_anonymous(api), token).status_code == 204

    anonymous = _anonymous(api)
    login = anonymous.post("/api/auth/login", json={"username": "alice", "password": NEW_PASSWORD})
    notices = login.json()["recent_password_resets"]
    assert [n["issued_by"] for n in notices] == ["ada"] and notices[0]["completed_at"]
    assert anonymous.get("/api/me").json()["recent_password_resets"] == notices
    assert anonymous.get("/api/session").json()["user"]["recent_password_resets"] == notices


def test_old_resets_drop_out_of_the_notice(api):
    token = _admin(api).post("/api/tenant/users/alice/reset-link").json()["token"]
    assert _complete(_anonymous(api), token).status_code == 204
    with connect() as conn:
        conn.execute("UPDATE one_time_links SET used_at = now() - interval '91 days'")
    assert api.login("alice", NEW_PASSWORD).get("/api/me").json()["recent_password_resets"] == []
