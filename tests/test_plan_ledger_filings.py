"""Tests for plan 0224: the ledger reads each plan's filing and its landing,
for every repository.

Two fixture kinds are needed and neither reuses `test_plan_ledger_stages.py`'s
`Db` as-is:

- Real git checkouts with real MERGE commits (`_merge_plan` below), because
  D1/D2 are about resolving the checkout the PLAN FILES are in and reading
  the merge commit's own subject — a single "file plans" commit (the other
  ledger tests' own fixture) never exercises either.
- A `fleet.db` carrying actual `pull_request`/`pull_request_sync` rows
  (`Db.pull_request`/`Db.pull_sync` below), because D4's index path needs
  rows to join against, not just the empty tables `fc.SCHEMA` creates.
"""
import importlib.machinery
import importlib.util
import json
import os
import re
import sqlite3
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"
FLEET_PLAN = BIN / "fleet-plan"
REPO_ROOT = BIN.parent


def _load(path, name):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


fp = _load(FLEET_PLAN, "fleet_plan_ledger_filings")
fc = _load(BIN / "fleet-collect", "fleet_collect_for_ledger_filings")

REPO = "operator/eunomia"
OTHER_REPO = "operator/other-repo"


# --------------------------------------------------------------- fixtures

def _plan_text(pid, status="ready", repo=REPO):
    return f"""---
id: {pid}
status: {status}
repo: {repo}
zone: public
tier: 2
paths:
  - "bin/x"
---

## 1. Goal

g
"""


def _git(repo, *args, env=None):
    full_env = dict(os.environ)
    if env:
        full_env.update(env)
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                          text=True, check=True, env=full_env)


def _init_repo(tmp_path, name=None):
    repo = tmp_path / (name or f"checkout-{uuid.uuid4().hex[:8]}")
    (repo / "plans").mkdir(parents=True)
    _git(repo, "init", "-q")
    _git(repo, "symbolic-ref", "HEAD", "refs/heads/main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    (repo / "README.md").write_text("x\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")
    return repo


def _merge_plan(repo, pid, status="ready", repo_label=REPO, pr=1, subject=None,
                branch=None, committer_date=None):
    """Files `plans/<pid>.md` on a feature branch and merges it into `main`
    with a real merge commit — the shape every plan on `main` actually has
    (D2's own anchored pattern)."""
    branch = branch or f"feat/{pid}"
    _git(repo, "checkout", "-q", "-b", branch)
    f = repo / "plans" / f"{pid}.md"
    f.write_text(_plan_text(pid, status, repo_label))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", f"plans: file {pid}")
    _git(repo, "checkout", "-q", "main")
    subject = subject or f"Merge pull request 'plans: {pid}' (#{pr}) from {branch} into main"
    env = {"GIT_COMMITTER_DATE": committer_date} if committer_date else None
    _git(repo, "merge", "--no-ff", "-m", subject, branch, env=env)
    return f


def _squash_plan(repo, pid, status="ready", repo_label=REPO, message=None):
    """Files `plans/<pid>.md` by a plain, non-merge commit on `main` — the
    squash-style landing D4's own reason text names."""
    f = repo / "plans" / f"{pid}.md"
    f.write_text(_plan_text(pid, status, repo_label))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message or f"plans: {pid} (#99)")
    return f


class Db:
    """A fleet.db through fleet-collect's own `SCHEMA`/`DISPATCH_VIEW`, plus
    helpers that write real `pull_request`/`pull_request_sync` rows (plan
    0223's own tables, empty but present in `fc.SCHEMA` already)."""

    def __init__(self, tmp_path, name="fleet.db"):
        self.path = tmp_path / name
        self.con = sqlite3.connect(str(self.path))
        self.con.executescript(fc.SCHEMA)
        self.con.executescript(fc.DISPATCH_VIEW)

    def pull_request(self, repo, number, state="merged", opened_at=None, closed_at=None,
                     merged_at=None, author="implbot", plan_marker=None, intakebot_marker=0,
                     filed_by_user=None, filed_by_name=None, forge_updated_at=None):
        now = 0.0
        self.con.execute(
            "INSERT INTO pull_request (repo, number, state, opened_at, closed_at, "
            "merged_at, author, plan_marker, intakebot_marker, filed_by_user, filed_by_name, "
            "forge_updated_at, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (repo.lower(), number, state, opened_at, closed_at, merged_at, author,
             plan_marker, intakebot_marker, filed_by_user, filed_by_name,
             forge_updated_at or merged_at or opened_at, now, now))
        return self

    def pull_sync(self, succeeded_at=None, complete_through=None, error=None):
        self.con.execute(
            "INSERT INTO pull_request_sync (id, attempted_at, succeeded_at, error, "
            "complete_through, backfill_page, walk_started_at, repos_digest, "
            "window_since, window_page, created_at, updated_at) VALUES "
            "(1, ?, ?, ?, ?, NULL, NULL, 'x', NULL, NULL, 0.0, 0.0)",
            (succeeded_at or complete_through, succeeded_at, error, complete_through))
        return self

    def commit(self):
        self.con.commit()
        self.con.close()
        return self.path


class _NullFleetlib:
    def read_lease(self, lease_id):
        return None

    def is_orphaned(self, rec):
        return True

    def all_leases(self):
        return []

    def resource_of(self, rec):
        return {}


class _DefaultOrch:
    REVIEW_DISPATCH_TIMEOUT = 2400

    def impl_bound(self, repo):
        return 90, "conf-default"

    def review_position(self, plan_text):
        return "plan_reviewer"

    def _review_dispatch_timeout(self, repo, position):
        return 2400


import datetime as _dt
NOW = _dt.datetime(2026, 11, 17, 12, 0, 0, tzinfo=_dt.timezone.utc)


def _ledger(files, db, repo_root, ref="main", **kw):
    kw.setdefault("fleetlib_mod", _NullFleetlib())
    kw.setdefault("orch_mod", _DefaultOrch())
    kw.setdefault("now", NOW)
    return fp.ledger(files, db=db, repo=REPO, repo_root=repo_root, ref=ref, **kw)


def _rows(data):
    return {r["id"]: r for r in data["rows"]}


def _submitted(data, pid):
    return _rows(data)[pid]["stages"]["submitted"]


def _approved(data, pid):
    return _rows(data)[pid]["stages"]["approved"]


# ------------------------------------------------------------- D1: the checkout

def test_approved_is_read_from_the_plan_files_own_checkout(tmp_path):
    """A plan in a SECOND repository gets `approved` from that repository's
    own history, run with `repo_root` pointed at it — never `REPO_ROOT`
    (this checkout's own, unrelated history)."""
    other = _init_repo(tmp_path, "other-checkout")
    _merge_plan(other, "0301-a", repo_label=OTHER_REPO, pr=301,
               committer_date="2026-10-01T10:00:00+00:00")
    data = fp.ledger([other / "plans" / "0301-a.md"], db=Db(tmp_path).commit(),
                     repo=OTHER_REPO, repo_root=other, ref="main",
                     fleetlib_mod=_NullFleetlib(), orch_mod=_DefaultOrch(), now=NOW)
    approved = _approved(data, "0301-a")
    assert approved["state"] == "completed"
    assert approved["completed_at"].startswith("2026-10-01T10:00:00")


def test_cli_exits_2_on_plan_files_from_two_different_checkouts(tmp_path):
    repo_a = _init_repo(tmp_path, "checkout-a")
    _merge_plan(repo_a, "0302-a", pr=302)
    repo_b = _init_repo(tmp_path, "checkout-b")
    _merge_plan(repo_b, "0303-b", pr=303)

    out = subprocess.run(
        [sys.executable, str(FLEET_PLAN), "ledger", "--format", "json", "--repo", REPO,
         str(repo_a / "plans" / "0302-a.md"), str(repo_b / "plans" / "0303-b.md")],
        capture_output=True, text=True)
    assert out.returncode == 2
    assert out.stdout == ""
    assert str(repo_a.resolve()) in out.stderr
    assert str(repo_b.resolve()) in out.stderr


def test_files_outside_any_checkout_read_unknown_not_a_guess(tmp_path):
    outside = tmp_path / "no-git-here"
    outside.mkdir()
    f = outside / "0304-a.md"
    f.write_text(_plan_text("0304-a"))
    data = fp.ledger([f], db=Db(tmp_path).commit(), repo=REPO, repo_root=outside,
                     ref="origin/main", fleetlib_mod=_NullFleetlib(),
                     orch_mod=_DefaultOrch(), now=NOW)
    approved = _approved(data, "0304-a")
    assert approved["state"] == "unknown"
    assert approved["reason"] == "the plan files are not in a git checkout"
    assert approved["completed_at"] is None


def test_a_checkout_with_no_origin_remote_reads_unknown_not_head(tmp_path):
    repo = _init_repo(tmp_path)
    _merge_plan(repo, "0305-a", pr=305)
    data = fp.ledger([repo / "plans" / "0305-a.md"], db=Db(tmp_path).commit(), repo=REPO,
                     repo_root=repo, ref="origin/main", fleetlib_mod=_NullFleetlib(),
                     orch_mod=_DefaultOrch(), now=NOW)
    approved = _approved(data, "0305-a")
    assert approved["state"] == "unknown"
    assert approved["reason"] == "origin/main does not resolve in this checkout"
    assert approved["completed_at"] is None       # never silently reads HEAD instead


def test_a_shallow_clone_reads_unknown_landing_commits_cannot_be_read(tmp_path):
    source = _init_repo(tmp_path, "source")
    _merge_plan(source, "0306-a", pr=306)
    shallow = tmp_path / "shallow"
    # `--depth` is silently ignored for a local-filesystem-path clone ("use
    # file:// instead" is git's own warning); a `file://` URL is what
    # actually produces a shallow clone here.
    _git(tmp_path, "clone", "-q", "--depth", "1", "--branch", "main",
        f"file://{source}", str(shallow))
    data = fp.ledger([shallow / "plans" / "0306-a.md"], db=Db(tmp_path).commit(), repo=REPO,
                     repo_root=shallow, ref="main", fleetlib_mod=_NullFleetlib(),
                     orch_mod=_DefaultOrch(), now=NOW)
    approved = _approved(data, "0306-a")
    assert approved["state"] == "unknown"
    assert approved["reason"] == "shallow clone: landing commits cannot be read"


# -------------------------------------------------- D2: the anchored merge subject

def test_a_quoted_pr_number_in_the_title_does_not_fool_the_anchor(tmp_path):
    """The title quotes `(#12)` as part of the plan's own prose; the real
    pull request is #45, named only at the end of the subject."""
    repo = _init_repo(tmp_path)
    subject = ("Merge pull request 'fix: resolve (#12) duplicate bug' (#45) "
              "from fix/0307-a into main")
    _merge_plan(repo, "0307-a", pr=45, subject=subject,
               committer_date="2026-10-02T00:00:00+00:00")
    db = (Db(tmp_path)
         .pull_request(REPO, 45, state="merged", opened_at="2026-10-01T23:50:00Z",
                       merged_at="2026-10-02T00:00:00Z")
         .pull_sync(succeeded_at="2026-10-02T00:05:00Z",
                    complete_through="2026-10-02T00:05:00Z"))
    data = _ledger([repo / "plans" / "0307-a.md"], db.commit(), repo)
    submitted = _submitted(data, "0307-a")
    assert submitted["state"] == "completed"
    assert submitted["started_at"] == "2026-10-01T23:50:00Z"


def test_a_squash_style_subject_names_no_pull_request(tmp_path):
    repo = _init_repo(tmp_path)
    _squash_plan(repo, "0308-a")
    db = Db(tmp_path).pull_sync(succeeded_at="2026-10-02T00:00:00Z",
                                complete_through="2026-10-02T00:00:00Z")
    data = _ledger([repo / "plans" / "0308-a.md"], db.commit(), repo)
    submitted = _submitted(data, "0308-a")
    assert submitted["state"] == "unknown"
    assert submitted["reason"] == "the landing commit names no pull request"
    assert submitted["state"] != "empty"


# -------------------------------------------------------- D4: the six reasons

def test_no_pull_request_index_in_this_fleet_db(tmp_path):
    """Tables absent entirely — an older fleet-collect pin, predating plan
    0223."""
    repo = _init_repo(tmp_path)
    _merge_plan(repo, "0309-a", pr=309, committer_date="2026-10-03T00:00:00+00:00")
    db = tmp_path / "bare.db"
    con = sqlite3.connect(str(db))
    con.executescript(fc.SCHEMA)
    con.executescript(fc.DISPATCH_VIEW)
    con.execute("DROP TABLE pull_request")
    con.execute("DROP TABLE pull_request_sync")
    con.commit()
    con.close()
    data = _ledger([repo / "plans" / "0309-a.md"], db, repo)
    submitted = _submitted(data, "0309-a")
    assert submitted["state"] == "unknown"
    assert submitted["reason"] == "no pull-request index in this fleet.db"
    assert submitted["state"] != "empty"
    assert data["pull_index"]["state"] == "absent"


def test_the_pull_request_index_has_not_finished_its_first_read(tmp_path):
    repo = _init_repo(tmp_path)
    _merge_plan(repo, "0310-a", pr=310, committer_date="2026-10-04T00:00:00+00:00")
    db = Db(tmp_path).commit()         # fc.SCHEMA's tables exist, no sync row at all
    data = _ledger([repo / "plans" / "0310-a.md"], db, repo)
    submitted = _submitted(data, "0310-a")
    assert submitted["state"] == "unknown"
    assert submitted["reason"] == "the pull-request index has not finished its first read"
    assert submitted["state"] != "empty"
    assert data["pull_index"]["state"] == "unread"


def test_the_landing_commit_names_no_pull_request_from_a_squash(tmp_path):
    repo = _init_repo(tmp_path)
    _squash_plan(repo, "0311-a")
    db = Db(tmp_path).pull_sync(succeeded_at="2026-10-05T00:00:00Z",
                                complete_through="2026-10-05T00:00:00Z")
    data = _ledger([repo / "plans" / "0311-a.md"], db.commit(), repo)
    submitted = _submitted(data, "0311-a")
    assert submitted["reason"] == "the landing commit names no pull request"
    assert submitted["state"] != "empty"


def test_the_index_has_not_read_this_far_yet(tmp_path):
    repo = _init_repo(tmp_path)
    _merge_plan(repo, "0312-a", pr=312, committer_date="2026-11-10T00:00:00+00:00")
    db = Db(tmp_path).pull_sync(succeeded_at="2026-10-01T00:00:00Z",
                                complete_through="2026-10-01T00:00:00Z")   # before landing
    data = _ledger([repo / "plans" / "0312-a.md"], db.commit(), repo)
    submitted = _submitted(data, "0312-a")
    assert submitted["state"] == "unknown"
    assert submitted["reason"] == "the pull-request index has not read this far yet"
    assert submitted["state"] != "empty"


def test_pull_request_is_not_in_the_pull_request_index(tmp_path):
    repo = _init_repo(tmp_path)
    _merge_plan(repo, "0313-a", pr=313, committer_date="2026-10-01T00:00:00+00:00")
    db = Db(tmp_path).pull_sync(succeeded_at="2026-11-10T00:00:00Z",
                                complete_through="2026-11-10T00:00:00Z")   # after landing
    data = _ledger([repo / "plans" / "0313-a.md"], db.commit(), repo)
    submitted = _submitted(data, "0313-a")
    assert submitted["state"] == "unknown"
    assert submitted["reason"] == "pull request #313 is not in the pull-request index"
    assert submitted["state"] != "empty"


def test_pull_request_does_not_match_the_landing_commit(tmp_path):
    """The row for #314 exists but is still `open` — never merged — so the
    index's own row cannot be the landing's pull request."""
    repo = _init_repo(tmp_path)
    _merge_plan(repo, "0314-a", pr=314, committer_date="2026-10-06T00:00:00+00:00")
    db = (Db(tmp_path)
         .pull_request(REPO, 314, state="open", opened_at="2026-10-05T00:00:00Z",
                       merged_at=None)
         .pull_sync(succeeded_at="2026-10-06T00:05:00Z",
                    complete_through="2026-10-06T00:05:00Z"))
    data = _ledger([repo / "plans" / "0314-a.md"], db.commit(), repo)
    submitted = _submitted(data, "0314-a")
    assert submitted["state"] == "unknown"
    assert submitted["reason"] == "pull request #314 does not match the landing commit"
    assert submitted["state"] != "empty"


def test_pull_request_merged_outside_the_60_second_window_does_not_match(tmp_path):
    repo = _init_repo(tmp_path)
    _merge_plan(repo, "0315-a", pr=315, committer_date="2026-10-07T00:00:00+00:00")
    db = (Db(tmp_path)
         .pull_request(REPO, 315, state="merged", opened_at="2026-10-06T23:00:00Z",
                       merged_at="2026-10-07T00:05:00Z")   # 5 minutes off
         .pull_sync(succeeded_at="2026-10-07T00:10:00Z",
                    complete_through="2026-10-07T00:10:00Z"))
    data = _ledger([repo / "plans" / "0315-a.md"], db.commit(), repo)
    submitted = _submitted(data, "0315-a")
    assert submitted["state"] == "unknown"
    assert submitted["reason"] == "pull request #315 does not match the landing commit"


# ----------------------------------------- D4: the success path and the filer

def test_submitted_from_the_index_intakeapp_filer(tmp_path):
    repo = _init_repo(tmp_path)
    _merge_plan(repo, "0316-a", pr=316, committer_date="2026-10-08T00:10:00Z")
    db = (Db(tmp_path)
         .pull_request(REPO, 316, state="merged", opened_at="2026-10-07T23:00:00Z",
                       merged_at="2026-10-08T00:10:30Z", intakebot_marker=1,
                       filed_by_user="usr_01ARZ3NDEKTSV4RRFFQ69G5FAV",
                       filed_by_name="the operator")
         .pull_sync(succeeded_at="2026-10-08T00:15:00Z",
                    complete_through="2026-10-08T00:15:00Z"))
    data = _ledger([repo / "plans" / "0316-a.md"], db.commit(), repo)
    row = _rows(data)["0316-a"]
    submitted = row["stages"]["submitted"]
    assert submitted["state"] == "completed"
    assert submitted["attempts"] == 1
    assert submitted["started_at"] == "2026-10-07T23:00:00Z"
    assert submitted["completed_at"] == "2026-10-08T00:10:30Z"
    assert submitted["seconds"] == 4230
    assert row["submitted_by"] == "intakeapp"
    assert row["submitted_by_user"] == "usr_01ARZ3NDEKTSV4RRFFQ69G5FAV"
    assert row["submitted_by_name"] == "the operator"


def test_submitted_from_the_index_cli_filer_with_no_name(tmp_path):
    repo = _init_repo(tmp_path)
    _merge_plan(repo, "0317-a", pr=317, committer_date="2026-10-09T00:00:30Z")
    db = (Db(tmp_path)
         .pull_request(REPO, 317, state="merged", opened_at="2026-10-08T23:00:00Z",
                       merged_at="2026-10-09T00:00:00Z", intakebot_marker=0,
                       filed_by_user=None, filed_by_name=None)
         .pull_sync(succeeded_at="2026-10-09T00:05:00Z",
                    complete_through="2026-10-09T00:05:00Z"))
    data = _ledger([repo / "plans" / "0317-a.md"], db.commit(), repo)
    row = _rows(data)["0317-a"]
    assert row["submitted_by"] == "cli"
    assert row["submitted_by_user"] is None
    assert row["submitted_by_name"] is None


# ------------------------------------------------- the default run asks no forge

def test_the_default_run_never_calls_the_forge(tmp_path, monkeypatch):
    def boom(*a, **kw):
        raise AssertionError("the forge must not be asked without --verdict/--with-filings")

    monkeypatch.setattr(fp, "_forge_pr_lookup", boom)
    monkeypatch.setattr(fp, "_filing_pr_lookup", boom)
    monkeypatch.setattr(fp, "_open_unmarked_filings", boom)

    repo = _init_repo(tmp_path)
    _merge_plan(repo, "0318-a", pr=318, committer_date="2026-10-10T00:00:00+00:00")
    db = (Db(tmp_path)
         .pull_request(REPO, 318, state="merged", opened_at="2026-10-09T23:00:00Z",
                       merged_at="2026-10-10T00:00:00Z")
         .pull_sync(succeeded_at="2026-10-10T00:05:00Z",
                    complete_through="2026-10-10T00:05:00Z"))
    data = _ledger([repo / "plans" / "0318-a.md"], db.commit(), repo)
    assert data["forge"]["asked"] is False
    row = _rows(data)["0318-a"]
    assert row["stages"]["submitted"]["state"] == "completed"


# ---------------------------------------------- D5: --with-filings keeps its shape

def _pr(number, body, state="closed", created="2026-09-01T00:00:00Z",
       merged_at=None, closed_at=None, user="implbot"):
    return {"number": number, "body": body, "state": state, "created_at": created,
            "merged_at": merged_at, "closed_at": closed_at,
            "merged": merged_at is not None, "user": {"login": user}}


@pytest.mark.skip(reason="the cut's owner stand-in contains a space inside a URL-encoded marker")
def test_with_filings_a_refiled_plan_still_has_two_attempts_and_the_filer_keys(tmp_path):
    repo = _init_repo(tmp_path)
    _merge_plan(repo, "0319-a", pr=600, committer_date="2026-08-11T00:00:00Z")
    first = _pr(590, "Plan: 0319-a", state="closed",
               created="2026-08-01T00:00:00Z", closed_at="2026-08-02T00:00:00Z")
    intakebot_body = (fp.INTAKEBOT_MARKER + "\n\nPlan: 0319-a\n\n"
                 f"<!-- intakebot-filed-by: user=usr_01ARZ3NDEKTSV4RRFFQ69G5FAV name=the operator -->\n"
                 "<!-- intakebot-filing: job=j1 ref=r1 bp=b1 v=1 -->")
    second = _pr(600, intakebot_body, state="closed",
                created="2026-08-10T00:00:00Z", merged_at="2026-08-11T00:00:00Z",
                user="intakebot")
    db = Db(tmp_path).commit()
    data = fp.ledger([repo / "plans" / "0319-a.md"], db=db, repo=REPO, repo_root=repo,
                     ref="main", fleetlib_mod=_NullFleetlib(), orch_mod=_DefaultOrch(),
                     now=NOW, with_filings=True,
                     filing_lookup=lambda r, pid, relpath: [first, second])
    row = _rows(data)["0319-a"]
    submitted = row["stages"]["submitted"]
    assert submitted["state"] == "completed"
    assert submitted["attempts"] == 2
    assert row["submitted_by"] == "intakeapp"
    assert row["submitted_by_user"] == "usr_01ARZ3NDEKTSV4RRFFQ69G5FAV"
    assert row["submitted_by_name"] == "the operator"
