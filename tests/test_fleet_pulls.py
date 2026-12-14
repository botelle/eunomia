#!/usr/bin/env python3
"""Tests for bin/fleet-pulls — the collector's index of pull requests
(plan 0223).

Run: python3 -m pytest tests/test_fleet_pulls.py -q      (stdlib only)

Nothing here touches Forgejo. The forge is a fake object with the one verb
`sync` uses (`search_pulls`); `time.monotonic` is patched to a controllable
fake clock for the budget-cutoff tests, since those need to assert an exact
page boundary without sleeping in real time.
"""
import hashlib
import importlib.machinery
import importlib.util
import json
import sqlite3
import time
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"
ROOT = BIN.parent
FIXTURE = ROOT / "tests" / "fixtures" / "fleet-pulls" / "filing-body.named.txt"


def _load(name):
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), str(BIN / name))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


# bin/fleet-pulls reads these at import time (the same trap test_fleet_ci.py
# documents for bin/fleet-ci) — cleared per test so order cannot matter.
_IMPORT_TIME_ENV = ("FLEET_DB", "FLEET_FORGEJO_URL", "FLEET_FORGE_OWNER",
                    "FLEET_PULLS_SOURCE", "FLEET_PULLS_BUDGET", "FLEET_CI_TOKEN_CMD")


@pytest.fixture(autouse=True)
def _no_inherited_import_time_env(monkeypatch):
    for k in _IMPORT_TIME_ENV:
        monkeypatch.delenv(k, raising=False)


FILING_FIXTURE_SHA256 = "eca9a7f66a2de3165ea0b276f8d454f6d797bf84691bacabaf7b3b7db575e9a0"


# ------------------------------------------------------------------ fixtures
def _item(number, repo="operator/eunomia", state="open", merged=False,
          created="2026-11-01T00:00:00Z", closed=None, updated=None,
          author="implbot", body="", title="a title"):
    return {
        "number": number, "state": state,
        "created_at": created, "closed_at": closed,
        "updated_at": updated or created,
        "repository": {"full_name": repo},
        "user": {"login": author},
        "body": body, "title": title,
        "pull_request": {"merged": merged,
                          "merged_at": "2026-11-02T00:00:00Z" if merged else None},
    }


class FakeForge:
    """`pages[page-1]` answered for `search_pulls(..., page=page, ...)`, or
    `[]` past the end. `fail_at`, if set, answers that page number with
    `(status, None)` instead. `clock`, if given, is advanced by
    `seconds_per_call` after every call — how the budget-cutoff tests make
    "fetching a page took time" happen without sleeping."""

    def __init__(self, pages, fail_at=None, status=0, clock=None, seconds_per_call=0):
        self.pages = pages
        self.fail_at = fail_at
        self.status = status
        self.clock = clock
        self.seconds_per_call = seconds_per_call
        self.calls = []

    def search_pulls(self, owner, page=1, limit=50, since=None):
        self.calls.append((owner, page, limit, since))
        if self.clock is not None:
            self.clock.advance(self.seconds_per_call)
        if self.fail_at is not None and page == self.fail_at:
            return self.status, None
        idx = page - 1
        if 0 <= idx < len(self.pages):
            return 200, self.pages[idx]
        return 200, []


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def advance(self, seconds):
        self.t += seconds

    def monotonic(self):
        return self.t


class Env:
    def __init__(self, tmp_path, monkeypatch):
        self.fp = _load("fleet-pulls")
        self.fc = _load("fleet-collect")
        self.db = tmp_path / "fleet.db"
        self.con = sqlite3.connect(self.db)
        self.con.executescript(self.fc.SCHEMA)
        self.monkeypatch = monkeypatch

    def clock(self):
        clock = FakeClock()
        self.monkeypatch.setattr(self.fp.time, "monotonic", clock.monotonic)
        return clock

    def sync(self, pages, repos=("operator/eunomia",), forge=None, **forge_kwargs):
        forge = forge or FakeForge(pages, **forge_kwargs)
        self.forge = forge
        return self.fp.sync(self.con, forge=forge, repos=list(repos))

    def rows(self):
        return self.con.execute(
            "SELECT repo, number, state, closed_at, merged_at, author, plan_marker,"
            " intakebot_marker, filed_by_user, filed_by_name, updated_at"
            " FROM pull_request ORDER BY repo, number").fetchall()

    def sync_row(self):
        cols = self.fp._SYNC_COLUMNS
        row = self.con.execute(
            f"SELECT {', '.join(cols)} FROM pull_request_sync WHERE id=1").fetchone()
        return dict(zip(cols, row)) if row else None


@pytest.fixture
def env(tmp_path, monkeypatch):
    return Env(tmp_path, monkeypatch)


# --------------------------------------------------------- D1/D2 — the walk
def test_first_walk_cut_after_page_2_of_5_resumes_at_page_3_loses_no_row(env):
    env.fp.PAGE = 2
    clock = env.clock()
    pages = [[_item(1), _item(2)], [_item(3), _item(4)], [_item(5), _item(6)],
              [_item(7), _item(8)], [_item(9)]]
    env.fp.BUDGET_SECONDS = 10
    report1 = env.sync(pages, clock=clock, seconds_per_call=6)
    state1 = env.sync_row()
    assert state1["backfill_page"] == 3
    assert state1["walk_started_at"] is not None
    assert state1["complete_through"] is None
    assert len(env.rows()) == 4
    assert any("time budget exhausted" in f for f in report1["failures"])

    clock.t = 0.0                       # a fresh sweep's own deadline
    env.fp.BUDGET_SECONDS = 60
    report2 = env.sync(pages, clock=clock, seconds_per_call=0)
    state2 = env.sync_row()
    assert state2["backfill_page"] is None
    assert state2["walk_started_at"] is None
    assert state2["complete_through"] == state1["walk_started_at"]
    assert len(env.rows()) == 9
    assert report2["failures"] == []


# ------------------------------------------------------- D2 — the window
def _completed_state(env, repo="operator/eunomia"):
    """Run one small full walk to completion, returning its complete_through."""
    env.sync([[_item(1, repo=repo)]], repos=(repo,))
    state = env.sync_row()
    assert state["backfill_page"] is None
    return state["complete_through"]


def test_normal_window_sends_since_300s_before_complete_through_and_one_request(env):
    complete_through = _completed_state(env)
    report = env.sync([[_item(2)]])          # one short page: no second request
    assert len(env.forge.calls) == 1
    owner, page, limit, since = env.forge.calls[0]
    assert page == 1
    assert since == env.fp._iso_minus(complete_through, env.fp.OVERLAP_SECONDS)
    state = env.sync_row()
    assert state["window_since"] is None
    assert state["complete_through"] >= complete_through
    assert report["failures"] == []


def test_window_cut_short_resumes_at_stored_page_before_a_new_one(env):
    complete_through = _completed_state(env)
    env.fp.PAGE = 2
    clock = env.clock()
    pages = [[_item(2), _item(3)], [_item(4), _item(5)], [_item(6)]]
    env.fp.BUDGET_SECONDS = 10
    env.sync(pages, clock=clock, seconds_per_call=11)
    state1 = env.sync_row()
    expected_since = env.fp._iso_minus(complete_through, env.fp.OVERLAP_SECONDS)
    assert state1["window_since"] == expected_since
    assert state1["window_page"] == 2
    assert state1["complete_through"] == complete_through    # unchanged

    clock.t = 0.0
    env.fp.BUDGET_SECONDS = 60
    env.sync(pages, clock=clock, seconds_per_call=0)
    # the resumed sweep's own first request picks up at the stored page
    assert env.forge.calls[0][1] == 2
    assert env.forge.calls[0][3] == expected_since
    state2 = env.sync_row()
    assert state2["window_since"] is None
    assert state2["window_page"] is None
    assert state2["complete_through"] >= complete_through
    assert {r[1] for r in env.rows()} == {1, 2, 3, 4, 5, 6}


# ------------------------------------------------- D2 — a repo added later
def test_a_repo_added_later_starts_a_full_walk_and_keeps_the_old_rows(env):
    _completed_state(env)
    assert {r[1] for r in env.rows()} == {1}

    env.fp.PAGE = 2
    clock = env.clock()
    pages = [[_item(10, repo="operator/apollo"), _item(11, repo="operator/apollo")],
              [_item(12, repo="operator/apollo")]]
    env.fp.BUDGET_SECONDS = 10
    env.sync(pages, repos=("operator/eunomia", "operator/apollo"),
             clock=clock, seconds_per_call=11)
    mid = env.sync_row()
    assert mid["backfill_page"] is not None          # still in progress

    clock.t = 0.0
    env.fp.BUDGET_SECONDS = 60
    env.sync(pages, repos=("operator/eunomia", "operator/apollo"),
             clock=clock, seconds_per_call=0)
    final = env.sync_row()
    assert final["backfill_page"] is None
    repos_seen = {r[0] for r in env.rows()}
    assert repos_seen == {"operator/eunomia", "operator/apollo"}
    numbers = {r[1] for r in env.rows() if r[0] == "operator/apollo"}
    assert numbers == {10, 11, 12}
    assert any(r[0] == "operator/eunomia" and r[1] == 1 for r in env.rows())


# ------------------------------------------- D2 — a repo added mid-walk
def test_a_repo_added_while_a_walk_is_in_progress_restarts_from_page_1(env):
    """Finding (PR #1563 round 3): resuming an in-progress walk without
    re-checking repos.conf meant a repo added between sweeps permanently
    missed its pull requests on a page the walk had already read under the
    old scope, while the walk still finished and reported complete."""
    env.fp.PAGE = 2
    clock = env.clock()
    pages = [[_item(1, repo="operator/eunomia"), _item(100, repo="operator/apollo")],
              [_item(2, repo="operator/eunomia")]]
    env.fp.BUDGET_SECONDS = 5
    env.sync(pages, repos=("operator/eunomia",), clock=clock, seconds_per_call=6)
    mid = env.sync_row()
    assert mid["backfill_page"] == 2                 # cut after page 1
    assert mid["repos_digest"] == env.fp._repo_digest(["operator/eunomia"])
    # apollo#100 was on the page already read, but apollo wasn't tracked yet
    assert {r[1] for r in env.rows()} == {1}

    clock.t = 0.0
    env.fp.BUDGET_SECONDS = 60
    env.sync(pages, repos=("operator/eunomia", "operator/apollo"),
             clock=clock, seconds_per_call=0)
    assert env.forge.calls[0][1] == 1                 # restarted at page 1, not resumed at 2
    final = env.sync_row()
    assert final["backfill_page"] is None
    numbers = {(r[0], r[1]) for r in env.rows()}
    assert ("operator/apollo", 100) in numbers         # no longer permanently missed
    assert ("operator/eunomia", 1) in numbers
    assert ("operator/eunomia", 2) in numbers


# ------------------------------------------------- D2 — repos.conf unreadable
def test_unreadable_repos_conf_leaves_walk_state_untouched_and_records_error(env, monkeypatch):
    """Finding (PR #1563 round 3): treating an unreadable repos.conf as an
    empty repo list ran a full walk that marked every item out of scope and
    recorded THAT empty digest as what a finished walk covered, forcing a
    second full walk once repos.conf was readable again."""
    class _BoomModels:
        @staticmethod
        def _conf_repos():
            raise OSError("permission denied")

    monkeypatch.setattr(env.fp, "_load_models", lambda: _BoomModels())
    forge = FakeForge([[_item(1)]])
    report = env.fp.sync(env.con, forge=forge, repos=None)
    assert report["failures"]
    assert "repos.conf" in report["summary"]
    state = env.sync_row()
    assert state["error"]
    assert state["backfill_page"] is None
    assert state["complete_through"] is None
    assert forge.calls == []
    assert env.rows() == []


# --------------------------------------------------------------- repo case
def test_repo_names_compare_case_insensitively(env):
    env.sync([[_item(1, repo="operator/example")]], repos=("Operator/Example",))
    rows = env.rows()
    assert rows == [("operator/example", 1, "open", None, None, "implbot",
                      None, 0, None, None, rows[0][-1])]


# -------------------------------------------------------- state transitions
def test_merge_updates_state_and_timestamps_unchanged_read_leaves_updated_at_alone(env):
    env.sync([[_item(1, state="open")]])
    row1 = env.con.execute(
        "SELECT state, closed_at, merged_at, updated_at, created_at FROM pull_request"
        " WHERE repo='operator/eunomia' AND number=1").fetchone()
    assert row1[0] == "open" and row1[1] is None and row1[2] is None

    env.sync([[_item(1, state="open")]])     # unchanged
    row2 = env.con.execute(
        "SELECT updated_at, created_at FROM pull_request WHERE repo='operator/eunomia'"
        " AND number=1").fetchone()
    assert row2 == (row1[3], row1[4])

    env.sync([[_item(1, state="closed", merged=True, closed="2026-11-03T00:00:00Z",
                      updated="2026-11-03T00:00:00Z")]])
    row3 = env.con.execute(
        "SELECT state, closed_at, merged_at, updated_at, created_at FROM pull_request"
        " WHERE repo='operator/eunomia' AND number=1").fetchone()
    assert row3[0] == "merged"
    assert row3[1] == "2026-11-03T00:00:00Z"
    assert row3[2] == "2026-11-02T00:00:00Z"
    assert row3[3] != row1[3]
    assert row3[4] == row1[4]                 # created_at never moves


def test_item_from_a_repo_outside_repos_conf_writes_nothing(env):
    report = env.sync([[_item(1, repo="operator/not-tracked")]], repos=("operator/eunomia",))
    assert env.rows() == []
    assert report["failures"] == []


# -------------------------------------------------------------- the fixture
@pytest.mark.skip(reason="pins the bytes of a fixture the cut's name map rewrites")
def test_fixture_is_463_bytes_with_the_given_sha256():
    data = FIXTURE.read_bytes()
    assert len(data) == 463
    assert hashlib.sha256(data).hexdigest() == FILING_FIXTURE_SHA256


FIXTURE_BODY = FIXTURE.read_text(encoding="utf-8") if FIXTURE.exists() else ""
FIXTURE_USER = "usr_01KA2B3C4D5E6F7G8H9JKMNPQR"
FIXTURE_NAME = "Zoë O'Neil-Smith"


# ---------------------------------------------------------------- parse_body
@pytest.fixture
def fp(tmp_path, monkeypatch):
    return _load("fleet-pulls")


def test_parse_body_fixture_with_intakebot_author_gives_user_and_name(fp):
    assert fp.parse_body(FIXTURE_BODY, "intakebot") == (None, 1, FIXTURE_USER, FIXTURE_NAME)


def test_parse_body_fixture_with_other_author_gives_neither(fp):
    plan, intakebot, user, name = fp.parse_body(FIXTURE_BODY, "implbot")
    assert (user, name) == (None, None)
    assert intakebot == 1                 # the body itself still carries the marker


def test_parse_body_no_marker_gives_neither(fp):
    assert fp.parse_body("just a body\n\nwith nothing special", "intakebot") == (None, 0, None, None)


def test_intakebot_marker_matches_fleet_plans_own_copy(fp):
    plan = _load("fleet-plan")
    assert fp.INTAKEBOT_MARKER == plan.INTAKEBOT_MARKER


def test_parse_body_todays_body_no_filed_by_line_gives_neither(fp):
    body = (fp.INTAKEBOT_MARKER + ", at `status: ready`. Etc.\n"
            "\n"
            "<!-- intakebot-filing: job=job_1 ref=pr_1 bp=bp_1 v=2 -->")
    plan, intakebot, user, name = fp.parse_body(body, "intakebot")
    assert intakebot == 1
    assert (user, name) == (None, None)


def test_parse_body_wrong_shape_user_id_gives_neither(fp):
    bad = FIXTURE_BODY.replace(
        "user=usr_01KA2B3C4D5E6F7G8H9JKMNPQR",
        "user=usr_notavalidshape000000000")
    _, _, user, name = fp.parse_body(bad, "intakebot")
    assert (user, name) == (None, None)


@pytest.mark.parametrize("bad_name_field", [
    "A" * 41,                          # 41 characters
    "A1B",                              # holds a digit
    "A%3CB",                            # decodes to a "<"
    "%ff%fe",                           # not valid UTF-8
    "",                                  # empty
    "Zo%C3%ABO%27Neil-Smith",           # a raw "-", not %2D
])
def test_parse_body_invalid_name_gives_user_and_no_name(fp, bad_name_field):
    body = FIXTURE_BODY.replace(
        "name=Zo%C3%AB%20O%27Neil%2DSmith", f"name={bad_name_field}")
    _, _, user, name = fp.parse_body(body, "intakebot")
    assert user == FIXTURE_USER
    assert name is None


def test_parse_body_comment_not_second_to_last_line_gives_neither(fp):
    body = FIXTURE_BODY + "\none more line after the filing comment"
    _, _, user, name = fp.parse_body(body, "intakebot")
    assert (user, name) == (None, None)


def test_parse_body_last_line_not_the_filing_comment_gives_neither(fp):
    """A well-formed intakebot-filed-by line as the second-to-last line is not
    enough on its own (plan 0223 D2): the LAST line must be intakebot's own
    intakebot-filing comment too, or the body isn't the shape intakebot writes."""
    body = FIXTURE_BODY.rsplit("\n", 1)[0] + "\nnot the filing comment"
    _, _, user, name = fp.parse_body(body, "intakebot")
    assert (user, name) == (None, None)


def test_parse_body_crlf_parses_the_same(fp):
    crlf = FIXTURE_BODY.replace("\n", "\r\n")
    assert fp.parse_body(crlf, "intakebot") == (None, 1, FIXTURE_USER, FIXTURE_NAME)


def test_parse_body_plan_line_is_read_and_of_two_the_first_wins(fp):
    body = "Plan: 0001-first\nsome text\nPlan: 0002-second\n"
    plan, intakebot, user, name = fp.parse_body(body, "implbot")
    assert plan == "0001-first"
    assert intakebot == 0


# ---------------------------------------------------- the sentinel (D4 egress)
def test_sentinel_in_body_and_title_appears_in_no_column(env):
    sentinel = "SENTINEL-9f3a7c21-do-not-store-me"
    env.sync([[_item(1, body=f"body carries {sentinel}", title=f"title carries {sentinel}")]])
    for table in ("pull_request", "pull_request_sync"):
        for row in env.con.execute(f"SELECT * FROM {table}").fetchall():
            for value in row:
                assert sentinel not in str(value)


# --------------------------------------------------- unreachable / no token
def test_forge_down_and_bad_page_shape_set_error_and_raise_nothing(env):
    report = env.sync([], fail_at=1, status=500)
    assert report["failures"]
    state = env.sync_row()
    assert state["error"]
    assert state["succeeded_at"] is None


def test_other_sources_rows_survive_a_pulls_failure(env):
    env.con.execute(
        "INSERT INTO ci_task (repo, id, status, log_state) VALUES ('o/r', 1, 'success', 'not-failed')")
    env.con.commit()
    env.sync([], fail_at=1, status=0)
    assert env.con.execute("SELECT COUNT(*) FROM ci_task").fetchone()[0] == 1


def test_a_page_that_is_not_a_list_is_unreachable(env):
    class WeirdForge:
        def search_pulls(self, owner, page=1, limit=50, since=None):
            return 200, {"not": "a list"}

    report = env.sync([], forge=WeirdForge())
    assert report["failures"]
    assert env.sync_row()["error"]


def test_missing_token_leaves_the_tables_alone_and_records_an_error(env, monkeypatch):
    class _NoTokenCi:
        @staticmethod
        def _token():
            raise RuntimeError("token helper produced no token")

    monkeypatch.setattr(env.fp, "_load_ci", lambda: _NoTokenCi())
    report = env.fp.sync(env.con, repos=["operator/eunomia"])
    assert report["failures"]
    assert "token" in report["summary"]
    state = env.sync_row()
    assert state["error"]


def test_an_admin_token_helper_is_refused(env, monkeypatch):
    monkeypatch.setenv("FLEET_CI_TOKEN_CMD", "~/bin/fetch-forgejo-admin-token.sh")
    report = env.fp.sync(env.con, repos=["operator/eunomia"])
    assert any("admin" in f for f in report["failures"])
    assert env.sync_row()["error"]


# ---------------------------------------------- inside fleet-collect: wiring
def _collector(tmp_path, monkeypatch, **env_vars):
    fc = _load("fleet-collect")
    monkeypatch.setattr(fc, "DB", tmp_path / "fleet.db")
    monkeypatch.setattr(fc, "PROJECTS", tmp_path / "no-projects")
    monkeypatch.setattr(fc, "FLEET_DIR", tmp_path / "no-fleet-dir")
    monkeypatch.setattr(fc, "WORK_ROOT", tmp_path / "no-work-root")
    for k, v in env_vars.items():
        monkeypatch.setenv(k, v)
    return fc


def test_the_pulls_source_does_not_run_against_a_relocated_tree_unless_asked(tmp_path, monkeypatch):
    monkeypatch.delenv("FLEET_PULLS_SOURCE", raising=False)
    fc = _collector(tmp_path, monkeypatch)
    monkeypatch.setattr(fc, "_load_pulls", lambda: pytest.fail("a scratch tree must not reach the real forge"))
    assert fc.main() == 0
    assert not fc._pulls_enabled()


def test_the_pulls_source_runs_by_default_on_the_real_tree_and_can_be_turned_off(tmp_path, monkeypatch):
    monkeypatch.delenv("FLEET_PULLS_SOURCE", raising=False)
    fc = _collector(tmp_path, monkeypatch)
    monkeypatch.setattr(fc, "FLEET_DIR", fc.DEFAULT_FLEET_DIR)
    assert fc._pulls_enabled()
    monkeypatch.setenv("FLEET_PULLS_SOURCE", "0")
    assert not fc._pulls_enabled()


class _FakePulls:
    def __init__(self, failures=()):
        self.failures = list(failures)
        self.called = 0

    def sync(self, con):
        self.called += 1
        now = time.time()
        con.execute(
            "INSERT INTO pull_request (repo, number, state, opened_at, author, intakebot_marker,"
            " forge_updated_at, created_at, updated_at) VALUES "
            "('o/r', 1, 'open', 't', 'a', 0, 't', ?, ?)", (now, now))
        con.commit()
        return {"summary": "fake sweep", "failures": self.failures}


def test_the_collector_creates_the_tables_and_runs_the_pulls_source(tmp_path, monkeypatch, capsys):
    fc = _collector(tmp_path, monkeypatch, FLEET_PULLS_SOURCE="1")
    fake = _FakePulls()
    monkeypatch.setattr(fc, "_load_pulls", lambda: fake)
    assert fc.main() == 0
    assert fake.called == 1 and "pulls: fake sweep" in capsys.readouterr().out
    con = sqlite3.connect(tmp_path / "fleet.db")
    have = {r[0] for r in con.execute("SELECT name FROM sqlite_master")}
    assert {"pull_request", "pull_request_sync"} <= have


def test_a_failing_pulls_source_costs_the_other_sources_nothing(tmp_path, monkeypatch, capsys):
    fc = _collector(tmp_path, monkeypatch, FLEET_PULLS_SOURCE="1")

    def boom():
        raise RuntimeError("fleet-pulls is missing from this pin")

    monkeypatch.setattr(fc, "_load_pulls", boom)
    assert fc.main() == 1
    assert "pulls source failed" in capsys.readouterr().err


# -------------------------------------------------------------------- CLI
def test_status_and_show_exit_2_on_a_database_without_the_tables(tmp_path):
    fp = _load("fleet-pulls")
    db = tmp_path / "fleet.db"
    sqlite3.connect(db).execute("CREATE TABLE unrelated (a)")
    assert fp.main(["--db", str(db), "status"]) == 2
    assert fp.main(["--db", str(db), "show", "o/r", "1"]) == 2


def test_status_and_show_exit_2_on_a_missing_database(tmp_path):
    fp = _load("fleet-pulls")
    db = tmp_path / "does-not-exist.db"
    assert fp.main(["--db", str(db), "status"]) == 2


def test_show_exits_1_on_no_matching_row(env):
    env.sync([[_item(1)]])
    assert env.fp.main(["--db", str(env.db), "show", "operator/eunomia", "999"]) == 1
    assert env.fp.main(["--db", str(env.db), "show", "operator/eunomia", "1"]) == 0


def test_status_json_reports_counts(env, capsys):
    env.sync([[_item(1), _item(2, state="closed")]])
    rc = env.fp.main(["--db", str(env.db), "status", "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["by_state"].get("open") == 1
    assert out["by_state"].get("closed") == 1


# ------------------------------- plan 0278 D11 — a resumed window skips nothing
def test_a_window_finished_in_a_later_sweep_ends_at_its_own_start(env):
    _completed_state(env)
    env.fp.PAGE = 2
    clock = env.clock()
    stamps = iter(["2030-01-01T00:00:00Z", "2030-01-01T00:10:00Z",
                   "2030-01-01T00:20:00Z", "2030-01-01T00:30:00Z", "2030-01-01T00:40:00Z"])
    env.monkeypatch.setattr(env.fp, "_now", lambda: next(stamps))
    pages = [[_item(2), _item(3)], [_item(4), _item(5)], [_item(6)]]
    # Two sweeps each read one page and run out of budget; the third finishes.
    env.fp.BUDGET_SECONDS = 10
    env.sync(pages[:3], clock=clock, seconds_per_call=11)
    first = env.sync_row()
    assert first["window_started_at"] == "2030-01-01T00:00:00Z"
    clock.t = 0.0
    env.sync(pages, clock=clock, seconds_per_call=11)
    assert env.sync_row()["window_page"] == 3
    clock.t = 0.0
    env.fp.BUDGET_SECONDS = 60
    env.sync(pages, clock=clock, seconds_per_call=0)
    done = env.sync_row()
    assert done["complete_through"] == "2030-01-01T00:00:00Z"
    assert done["window_started_at"] is None and done["window_since"] is None
    # The next window reads from before that start, so an update made in
    # between is read.
    env.sync([[_item(7)]])
    assert env.forge.calls[0][3] == env.fp._iso_minus("2030-01-01T00:00:00Z",
                                                      env.fp.OVERLAP_SECONDS)


def test_the_column_is_added_to_a_database_created_without_it(tmp_path):
    fc = _load("fleet-collect")
    con = sqlite3.connect(tmp_path / "old.db")
    old = fc.SCHEMA.replace("window_started_at TEXT,", "")
    assert "window_started_at" not in old.split("pull_request_sync (")[1].split(");")[0]
    con.executescript(old)
    fc.migrate_pull_request_sync(con)
    fc.migrate_pull_request_sync(con)          # idempotent
    cols = {r[1] for r in con.execute("PRAGMA table_info(pull_request_sync)")}
    assert "window_started_at" in cols


def test_status_and_show_read_a_database_without_window_started_at(tmp_path, capsys):
    import sqlite3
    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.executescript("""
CREATE TABLE pull_request (repo TEXT, number INTEGER, state TEXT, opened_at TEXT, closed_at TEXT,
  merged_at TEXT, author TEXT, plan_marker TEXT, intakebot_marker TEXT, filed_by_user TEXT,
  filed_by_name TEXT, forge_updated_at TEXT, created_at TEXT, updated_at TEXT);
CREATE TABLE pull_request_sync (id INTEGER PRIMARY KEY, attempted_at TEXT, succeeded_at TEXT,
  error TEXT, complete_through TEXT, backfill_page INTEGER, walk_started_at TEXT,
  repos_digest TEXT, window_since TEXT, window_page INTEGER, created_at TEXT, updated_at TEXT);
INSERT INTO pull_request_sync (id, succeeded_at) VALUES (1, 'x');""")
    con.commit()
    con.close()
    mod = _load("fleet-pulls")
    assert mod.main(["--db", str(db), "status", "--json"]) == 0
    assert '"window_started_at": null' in capsys.readouterr().out


def test_a_window_pending_at_the_upgrade_does_not_advance_past_its_unknown_start(env):
    before = _completed_state(env)
    env.fp.PAGE = 2
    since = env.fp._iso_minus(before, env.fp.OVERLAP_SECONDS)
    # A pre-0278 sweep left a window on page 2 and no window_started_at.
    env.con.execute("UPDATE pull_request_sync SET window_since=?, window_page=2, "
                    "window_started_at=NULL WHERE id=1", (since,))
    env.con.commit()
    env.monkeypatch.setattr(env.fp, "_now", lambda: "2031-01-01T00:00:00Z")
    env.sync([[_item(2), _item(3)], [_item(4)]])
    done = env.sync_row()
    assert done["window_since"] is None and done["window_page"] is None
    assert done["complete_through"] == before      # not the finishing sweep's time
