"""Tests for `bin/fleet-depsd serve`'s D5 routes (plan 0241): GET
`/api/v1/followups`, GET `/api/v1/followups/agreement` and POST
`/api/v1/followup-decisions` — reusing `tests/test_fleet_depsd_serve.py`'s own
server/request helpers, since these three share that file's attest-token and
same-host peer machinery."""
import importlib.machinery
import importlib.util
import io
import json
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"
REPO = "operator/thing"


def _load_depsd():
    loader = importlib.machinery.SourceFileLoader("fleet_depsd_followups", str(BIN / "fleet-depsd"))
    spec = importlib.util.spec_from_loader("fleet_depsd_followups", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


@pytest.fixture(autouse=True)
def _isolated_fleet_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(tmp_path / "fleet-dir"))
    monkeypatch.setenv("FLEET_DB", str(tmp_path / "fleet.db"))


@pytest.fixture
def DEPSD(_isolated_fleet_dir):
    return _load_depsd()


def _db(tmp_path, DEPSD):
    path = Path(os.environ.get("FLEET_DB") or (tmp_path / "fleet.db"))
    con = DEPSD.followups.connect_db(str(path))
    con.close()
    return path


def _triage(DEPSD, db, repo, issue, reviewed_pr, items, decided=None):
    """Seed `followup_item`/`followup_issue` (and, optionally, a current
    decision) directly — the DB-level fixture these route tests need, since
    they are not exercising `fleet-followups triage` itself."""
    con = sqlite3.connect(db)
    now = time.time()
    DEPSD.followups.stamp_items(con, repo, issue, "a" * 40, "sub-sonnet", items, now)
    DEPSD.followups.record_followup_issue(con, repo, issue, reviewed_pr, now, now)
    if decided:
        verb, source, source_ref, principal, decided_at = decided
        counts = DEPSD.followups.current_item_counts(con, repo, issue)
        DEPSD.followups.record_decision(con, repo, issue, verb, source, source_ref,
                                        principal, decided_at, counts)
    con.close()


def _server(DEPSD, tmp_path, db=None, attest_token=None, bind_host="127.0.0.1"):
    db = db or _db(tmp_path, DEPSD)
    ctx = DEPSD._Ctx(str(db), bind_host)
    ctx.attest_token = attest_token
    ctx.lease_id = "lease-test"
    srv = ThreadingHTTPServer((bind_host, 0), DEPSD.make_handler_class(ctx))
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    host, port = srv.server_address
    base = f"http://{host}:{port}"
    return srv, ctx, base, db


def _req(base, path, method="GET", body=None, headers=None, raw_body=None):
    data = raw_body if raw_body is not None else (
        json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(base + path, data=data, method=method,
                                 headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            parsed = json.loads(e.read().decode() or "{}")
        except Exception:
            parsed = {}
        return e.code, parsed


AUTH = {"Authorization": "Bearer tok"}


@pytest.fixture
def server(DEPSD, tmp_path):
    srv, ctx, base, db = _server(DEPSD, tmp_path, attest_token="tok")
    yield DEPSD, srv, ctx, base, db
    srv.shutdown()
    srv.server_close()


# -------------------------------------------------------------------- GET list


def test_get_followups_lists_open_issues_with_current_items(server):
    DEPSD, _srv, _ctx, base, db = server
    _triage(DEPSD, db, REPO, 1, 7,
           [{"text": "**HIGH** a", "verdict": "holds", "evidence": "e"}])
    status, body = _req(base, "/api/v1/followups", headers=AUTH)
    assert status == 200
    (obj,) = body["followups"]
    assert obj["repo"] == REPO and obj["issue"] == 1
    assert obj["reviewed_pr"] == 7
    assert obj["reviewed_pr_url"] == "https://minospr.app/pr/operator/thing/7"
    assert obj["items"] == [{"severity": "high", "verdict": "holds", "text": "a",
                             "evidence": "e"}]
    assert obj["decision"] is None


def test_get_followups_orders_by_severity_then_latest_triaged(server):
    DEPSD, _srv, _ctx, base, db = server
    _triage(DEPSD, db, REPO, 1, 7,
           [{"text": "low one", "verdict": "holds"}])
    time.sleep(0.01)
    _triage(DEPSD, db, REPO, 2, 8,
           [{"text": "**HIGH** urgent", "verdict": "holds"}])
    status, body = _req(base, "/api/v1/followups", headers=AUTH)
    assert status == 200
    assert [o["issue"] for o in body["followups"]] == [2, 1]


def test_get_followups_excludes_a_closed_issue_and_one_with_no_current_items(server):
    DEPSD, _srv, _ctx, base, db = server
    _triage(DEPSD, db, REPO, 1, 7, [{"text": "a", "verdict": "holds"}])
    _triage(DEPSD, db, REPO, 2, 8, [{"text": "b", "verdict": "holds"}])
    con = sqlite3.connect(db)
    con.execute("UPDATE followup_issue SET issue_state='closed' WHERE repo=? AND issue=2",
               (REPO,))
    con.execute("UPDATE followup_item SET current=0 WHERE repo=? AND issue=1", (REPO,))
    con.commit(); con.close()
    status, body = _req(base, "/api/v1/followups", headers=AUTH)
    assert status == 200 and body["followups"] == []


def test_get_followups_includes_the_current_decision(server):
    DEPSD, _srv, _ctx, base, db = server
    _triage(DEPSD, db, REPO, 1, 7, [{"text": "a", "verdict": "holds"}],
           decided=("keep", "comment", "500", "owner-comment", 100.0))
    status, body = _req(base, "/api/v1/followups", headers=AUTH)
    (obj,) = body["followups"]
    assert obj["decision"] == {"decision": "keep", "source": "comment",
                               "decided_at": 100.0, "acted_at": None, "act_attempts": 0}


# --------------------------------------------------------------- GET agreement


def test_get_agreement_matches_the_cli_shape(server):
    DEPSD, _srv, _ctx, base, db = server
    con = sqlite3.connect(db)
    DEPSD.followups.record_decision(con, REPO, 1, "close", "comment", "1",
                                    "owner-comment", 100.0,
                                    {"holds": 0, "gone": 1, "unclear": 0})
    con.close()
    status, body = _req(base, "/api/v1/followups/agreement", headers=AUTH)
    assert status == 200
    assert body == {"decisions": 1, "agreements": 1, "rate": 1.0}


def test_get_agreement_filters_by_repo_query_param(server):
    DEPSD, _srv, _ctx, base, db = server
    con = sqlite3.connect(db)
    DEPSD.followups.record_decision(con, REPO, 1, "close", "comment", "1",
                                    "owner-comment", 100.0,
                                    {"holds": 0, "gone": 1, "unclear": 0})
    con.close()
    status, body = _req(base, "/api/v1/followups/agreement?repo=other/repo", headers=AUTH)
    assert status == 200 and body == {"decisions": 0, "agreements": 0, "rate": None}


def test_get_agreement_on_a_missing_database_is_503_and_creates_nothing(DEPSD, tmp_path):
    missing = tmp_path / "nope.db"
    srv, ctx, base, _db = _server(DEPSD, tmp_path, db=missing, attest_token="tok")
    try:
        status, _body = _req(base, "/api/v1/followups/agreement", headers=AUTH)
        assert status == 503
        assert not missing.exists()
    finally:
        srv.shutdown()
        srv.server_close()


# ----------------------------------------------------------------- auth/peer


@pytest.mark.parametrize("path", ["/api/v1/followups", "/api/v1/followups/agreement"])
def test_get_routes_refuse_a_missing_token(server, path):
    DEPSD, _srv, ctx, base, _db = server
    ctx.attest_token = None
    status, _ = _req(base, path, headers=AUTH)
    assert status == 503


@pytest.mark.parametrize("path", ["/api/v1/followups", "/api/v1/followups/agreement"])
def test_get_routes_refuse_a_wrong_token(server, path):
    DEPSD, _srv, _ctx, base, _db = server
    status, _ = _req(base, path, headers={"Authorization": "Bearer wrong"})
    assert status == 401


@pytest.mark.parametrize("path", ["/api/v1/followups", "/api/v1/followups/agreement"])
def test_get_routes_refuse_a_non_local_peer(server, monkeypatch, path):
    DEPSD, _srv, _ctx, base, _db = server
    monkeypatch.setattr(DEPSD, "_peer_allowed", lambda ctx, addr: False)
    status, _ = _req(base, path, headers=AUTH)
    assert status == 403


def test_post_refuses_a_non_local_peer_before_reading_auth(server, monkeypatch):
    DEPSD, _srv, _ctx, base, _db = server
    monkeypatch.setattr(DEPSD, "_peer_allowed", lambda ctx, addr: False)
    status, _ = _req(base, "/api/v1/followup-decisions", method="POST",
                     body={"repo": REPO, "issue": 1, "decision": "close",
                           "request_id": "r1"}, headers=AUTH)
    assert status == 403


def test_post_refuses_a_missing_or_wrong_token(server):
    DEPSD, _srv, ctx, base, _db = server
    status, _ = _req(base, "/api/v1/followup-decisions", method="POST",
                     body={"repo": REPO, "issue": 1, "decision": "close",
                           "request_id": "r1"})
    assert status == 401
    ctx.attest_token = None
    status, _ = _req(base, "/api/v1/followup-decisions", method="POST",
                     body={"repo": REPO, "issue": 1, "decision": "close",
                           "request_id": "r1"}, headers=AUTH)
    assert status == 503


# ----------------------------------------------------------------------- POST


def test_post_requires_request_id_and_validates_decision(server):
    DEPSD, _srv, _ctx, base, _db = server
    status, body = _req(base, "/api/v1/followup-decisions", method="POST",
                        body={"repo": REPO, "issue": 1, "decision": "close"},
                        headers=AUTH)
    assert status == 400
    status, body = _req(base, "/api/v1/followup-decisions", method="POST",
                        body={"repo": REPO, "issue": 1, "decision": "nope",
                              "request_id": "r1"}, headers=AUTH)
    assert status == 422


def test_post_404s_an_issue_that_is_not_an_open_follow_up(server, monkeypatch):
    DEPSD, _srv, _ctx, base, _db = server
    monkeypatch.setattr(DEPSD, "_followups_repos", lambda: [REPO])
    monkeypatch.setattr(DEPSD.followups, "_token", lambda: ("tok", None))

    class StubForge:
        def get_issue(self, repo, n):
            return 404, None
    monkeypatch.setattr(DEPSD.followups, "ForgeIO", lambda tok: StubForge())
    status, body = _req(base, "/api/v1/followup-decisions", method="POST",
                        body={"repo": REPO, "issue": 99, "decision": "close",
                              "request_id": "r1"}, headers=AUTH)
    assert status == 404
    assert body["error"]


def test_post_503s_when_the_forge_is_unreadable(server, monkeypatch):
    DEPSD, _srv, _ctx, base, _db = server
    monkeypatch.setattr(DEPSD, "_followups_repos", lambda: [REPO])
    monkeypatch.setattr(DEPSD.followups, "_token", lambda: (None, "no token"))
    status, body = _req(base, "/api/v1/followup-decisions", method="POST",
                        body={"repo": REPO, "issue": 1, "decision": "close",
                              "request_id": "r1"}, headers=AUTH)
    assert status == 503


def test_post_refuses_an_untriaged_open_follow_up(server, monkeypatch, tmp_path):
    DEPSD, _srv, _ctx, base, db = server
    monkeypatch.setattr(DEPSD, "_followups_repos", lambda: [REPO])

    class StubForge:
        def get_issue(self, repo, n):
            return 200, {"state": "open", "title": "Follow-ups from review of #7",
                         "user": {"id": 5, "login": "implbot"}}
    monkeypatch.setattr(DEPSD, "_followups_forge_factory", lambda: (lambda: StubForge()))
    status, body = _req(base, "/api/v1/followup-decisions", method="POST",
                        body={"repo": REPO, "issue": 1, "decision": "close",
                              "request_id": "r1"}, headers=AUTH)
    assert status == 409 and "not triaged" in body["error"]


def test_post_a_valid_close_records_and_a_repeated_request_id_is_idempotent(
        server, monkeypatch):
    DEPSD, _srv, _ctx, base, db = server
    _triage(DEPSD, db, REPO, 1, 7, [{"text": "a", "verdict": "holds"}])
    monkeypatch.setattr(DEPSD, "_followups_repos", lambda: [REPO])

    class StubForge:
        def get_issue(self, repo, n):
            return 200, {"state": "open", "title": "Follow-ups from review of #7",
                         "user": {"id": 5, "login": "implbot"}}
    monkeypatch.setattr(DEPSD, "_followups_forge_factory", lambda: (lambda: StubForge()))

    status, body = _req(base, "/api/v1/followup-decisions", method="POST",
                        body={"repo": REPO, "issue": 1, "decision": "close",
                              "request_id": "r1"}, headers=AUTH)
    assert status == 201
    assert body["followup"]["decision"]["decision"] == "close"
    assert body["followup"]["decision"]["source"] == "api"

    status2, body2 = _req(base, "/api/v1/followup-decisions", method="POST",
                          body={"repo": REPO, "issue": 1, "decision": "close",
                                "request_id": "r1"}, headers=AUTH)
    assert status2 == 200 and body2 == body

    status3, body3 = _req(base, "/api/v1/followup-decisions", method="POST",
                          body={"repo": REPO, "issue": 1, "decision": "keep",
                                "request_id": "r1"}, headers=AUTH)
    assert status3 == 409


def test_followups_repos_excludes_a_repo_off_in_followups_conf(DEPSD, monkeypatch):
    """`_followups_repos()` is the scope the POST route checks against — it
    must match the repos `fleet-followups triage` actually visits, or a
    decision for a repo that is in `repos.conf` but OFF in
    `followups.conf` gets a 201 and is never acted on (review of #1582)."""
    monkeypatch.setattr(DEPSD.followups.repo_mod, "read_conf",
                        lambda path=None: ({REPO: {"enforce": True}, "operator/other": {}}, [], []))
    monkeypatch.setattr(DEPSD.followups, "load_intervals",
                        lambda path=None: ({REPO: 24, "operator/other": -1}, []))
    assert DEPSD._followups_repos() == [REPO]


# --------------------------------------------------------------------- body cap


class _FakeHandler:
    """As `tests/test_fleet_depsd_serve.py`'s own `_FakeHandler` — a
    duck-typed stand-in so the body-cap behaviour (413 + a closed
    connection) can be checked without a real socket read timing out."""

    def __init__(self, peer, headers, body=b""):
        self.client_address = (peer, 0)
        self.headers = headers
        self.rfile = io.BytesIO(body)
        self.wfile = io.BytesIO()
        self.status = None
        self.response_headers = {}
        self.close_connection = False

    def send_response(self, status):
        self.status = status

    def send_header(self, key, value):
        self.response_headers[key] = value

    def end_headers(self):
        pass


def test_an_oversized_post_body_is_413_and_closes_the_connection(DEPSD, tmp_path):
    db = _db(tmp_path, DEPSD)
    ctx = DEPSD._Ctx(str(db), "127.0.0.1")
    ctx.attest_token = "tok"
    body = b"x" * (DEPSD._MAX_FOLLOWUP_BODY + 1)
    handler = _FakeHandler(
        "127.0.0.1",
        {"Content-Length": str(len(body)), "Authorization": "Bearer tok"}, body)
    DEPSD._handle_followup_decision_post(handler, ctx)
    assert handler.status == 413
    assert handler.close_connection is True
    assert handler.response_headers.get("Connection") == "close"


def test_a_post_with_no_content_length_is_413_and_closes_the_connection(DEPSD, tmp_path):
    db = _db(tmp_path, DEPSD)
    ctx = DEPSD._Ctx(str(db), "127.0.0.1")
    ctx.attest_token = "tok"
    handler = _FakeHandler("127.0.0.1", {"Authorization": "Bearer tok"}, b"{}")
    DEPSD._handle_followup_decision_post(handler, ctx)
    assert handler.status == 413
    assert handler.close_connection is True
    assert handler.response_headers.get("Connection") == "close"


def test_the_bind_address_peer_also_authenticates(DEPSD, tmp_path):
    """D8-style: the host's own configured bind address, not only
    `127.0.0.1`, is accepted by `_followups_auth`'s peer check."""
    db = _db(tmp_path, DEPSD)
    ctx = DEPSD._Ctx(str(db), "192.0.2.5")
    ctx.attest_token = "tok"
    handler = _FakeHandler("192.0.2.5", {"Authorization": "Bearer tok"})
    DEPSD._handle_followups_list(handler, ctx)
    assert handler.status == 200
