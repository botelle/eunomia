"""Plan 0268 — the human-merge proof does not expire as main grows.

Drives the REAL `plan_merged_by_human()` against a forge double that holds a
real commit graph (so `compare_commits` is computed, not scripted)."""
import importlib.machinery
import importlib.util
import sqlite3
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"
REPO, PATH = "operator/x", "plans/0001-a.md"
FILLER = 2100          # commits on main; the merge under test sits 2,000 back


def _h(i):
    return f"{i:040x}"


@pytest.fixture
def mod(monkeypatch, tmp_path):
    monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(tmp_path))
    loader = importlib.machinery.SourceFileLoader("fleet_watch", str(BIN / "fleet-watch"))
    spec = importlib.util.spec_from_loader("fleet_watch", loader)
    m = importlib.util.module_from_spec(spec)
    loader.exec_module(m)
    return m


class Forge:
    """main is a first-parent line of FILLER commits. M (at `merge_at`) merges
    branch commit X; M2 (near the tip) merges Y, another human merge."""

    def __init__(self, merge_at=2000, x_on_main=False, merged_by="operator",
                 base="main", compare_status=200):
        self.line = [_h(i + 1) for i in range(FILLER)]
        self.X, self.Y = _h(900001), _h(900002)
        self.M, self.M2 = _h(900003), _h(900004)
        self.parents, self.listing = {}, []
        self.line[10] = self.M2
        if x_on_main:
            self.X = self.line[merge_at]
        else:
            self.line[merge_at] = self.M
        for i, c in enumerate(self.line):
            self.parents[c] = [self.line[i + 1]] if i + 1 < FILLER else []
        # a merge's branch commit forks from the commit below the merge
        self.parents[self.M2] = [self.line[11], self.Y]
        self.parents[self.Y] = [self.line[11]]
        if not x_on_main:
            self.parents[self.M] = [self.line[merge_at + 1], self.X]
            self.parents[self.X] = [self.line[merge_at + 1]]
        for i, c in enumerate(self.line):
            self.listing.append(c)
            if c == self.M2:
                self.listing.append(self.Y)
            if c == self.M:
                self.listing.append(self.X)
        self.pulls = {
            self.M: self._pr(self.M, 5, merged_by, base),
            self.M2: self._pr(self.M2, 6, "operator", "main"),
        }
        self.compare_status = compare_status
        self.walk_pages = 0
        self.walks = 0

    @staticmethod
    def _pr(merge, n, by, base):
        return {"number": n, "merged_by": {"login": by},
                "merge_commit_sha": merge, "base": {"ref": base}}

    def _anc(self, c):
        seen, stack = set(), [c]
        while stack:
            n = stack.pop()
            if n not in seen and n in self.parents:
                seen.add(n)
                stack.extend(self.parents[n])
        return seen

    def list_commits(self, repo, sha=None, path=None, page=1, limit=50):
        if path:
            return 200, [{"sha": self.X}]
        if sha == "main":
            if page == 1:
                self.walks += 1
            self.walk_pages += 1
            chunk = self.listing[(page - 1) * limit:page * limit]
            return 200, [{"sha": c, "parents": [{"sha": p} for p in self.parents[c]]}
                         for c in chunk]
        if sha in self.parents:
            return 200, [{"sha": sha,
                          "parents": [{"sha": p} for p in self.parents[sha]]}]
        return 404, None

    def compare_commits(self, repo, base, head):
        if self.compare_status != 200:
            return self.compare_status, None
        return 200, {"total_commits": len(self._anc(head) - self._anc(base))}

    def get_commit_pull(self, repo, sha):
        return (200, self.pulls[sha]) if sha in self.pulls else (404, None)


def _gate(mod, monkeypatch, forge):
    monkeypatch.setattr(mod, "_forge", lambda token: forge)
    return mod.plan_merged_by_human(REPO, PATH, "tok")


def _row(mod):
    return mod._merge_proof_db("get", REPO, PATH)


def test_a_merge_two_thousand_commits_back_is_found_and_passes(mod, monkeypatch):
    f = Forge()
    ok, why = _gate(mod, monkeypatch, f)
    assert ok, why
    assert _row(mod)["merge_sha"] == f.M and _row(mod)["outcome"] == "found"


def test_the_second_call_walks_nothing_and_still_passes(mod, monkeypatch):
    f = Forge()
    assert _gate(mod, monkeypatch, f)[0]
    walks = f.walks
    ok, why = _gate(mod, monkeypatch, f)
    assert ok, why
    assert f.walks == walks


def test_a_row_naming_another_human_merge_is_rejected_and_replaced(mod, monkeypatch):
    f = Forge()
    assert mod._merge_proof_db("put", REPO, PATH, f.X, "found", f.M2, 6)
    ok, why = _gate(mod, monkeypatch, f)
    assert ok, why
    assert f.walks == 1
    assert _row(mod)["merge_sha"] == f.M


def test_a_row_naming_a_merge_by_an_agent_refuses(mod, monkeypatch):
    f = Forge(merged_by="mergebot")
    assert mod._merge_proof_db("put", REPO, PATH, f.X, "found", f.M, 5)
    ok, why = _gate(mod, monkeypatch, f)
    assert not ok and "mergebot" in why
    assert _row(mod) is None


def test_a_merge_by_an_agent_found_by_the_walk_is_not_remembered(mod, monkeypatch):
    ok, why = _gate(mod, monkeypatch, Forge(merged_by="mergebot"))
    assert not ok and "mergebot" in why
    assert _row(mod) is None


def test_a_pull_merged_by_the_owner_into_another_branch_refuses(mod, monkeypatch):
    ok, why = _gate(mod, monkeypatch, Forge(base="staging"))
    assert not ok and "into main" in why
    assert _row(mod) is None


def test_a_merge_made_outside_the_forge_is_refused_and_remembered(mod, monkeypatch):
    f = Forge(x_on_main=True)
    ok, why = _gate(mod, monkeypatch, f)
    assert not ok and "outside the forge" in why
    assert _row(mod)["outcome"] == "none"
    walks = f.walks
    ok, _ = _gate(mod, monkeypatch, f)
    assert not ok and f.walks == walks


def test_a_walk_that_hits_the_cap_refuses_and_writes_nothing(mod, monkeypatch):
    monkeypatch.setattr(mod, "_MERGE_SCAN_PAGES", 3)
    ok, why = _gate(mod, monkeypatch, Forge())
    assert not ok and "stopped short after 150 commits" in why
    assert _row(mod) is None


def test_the_walk_stops_at_the_plans_commit_not_at_the_root(mod, monkeypatch):
    f = Forge()
    assert _gate(mod, monkeypatch, f)[0]
    assert f.walk_pages == 2001 // 50 + 1      # X is listed at 2,001; 41 pages
    assert f.walk_pages < FILLER // 50


def test_a_main_longer_than_the_cap_still_proves_a_recent_merge(mod, monkeypatch):
    monkeypatch.setattr(mod, "_MERGE_SCAN_PAGES", 45)
    f = Forge(merge_at=500)
    assert _gate(mod, monkeypatch, f)[0]       # main is 2,100 > 45 pages


@pytest.mark.parametrize("status", [404, 500, 0])
def test_a_failed_compare_read_refuses(mod, monkeypatch, status):
    ok, _ = _gate(mod, monkeypatch, Forge(compare_status=status))
    assert not ok
    assert _row(mod) is None


def test_an_unwritable_database_gives_the_same_verdicts(mod, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(mod, "_resume_request_db_path",
                        lambda: tmp_path / "nodir" / "fleet.db")
    assert _gate(mod, monkeypatch, Forge())[0]
    assert not _gate(mod, monkeypatch, Forge(merged_by="mergebot"))[0]
    assert not _gate(mod, monkeypatch, Forge(x_on_main=True))[0]
    assert capsys.readouterr().err.count("plan_merge_proof unavailable") == 1


def test_a_newer_commit_replaces_a_stale_row(mod, monkeypatch):
    f = Forge()
    assert mod._merge_proof_db("put", REPO, PATH, _h(5), "none")
    assert _gate(mod, monkeypatch, f)[0]
    assert _row(mod)["commit_sha"] == f.X


def test_the_table_has_not_null_timestamps(mod):
    assert mod._merge_proof_db("put", REPO, PATH, _h(1), "none")
    con = sqlite3.connect(str(mod._resume_request_db_path()))
    cols = {r[1]: r for r in con.execute("PRAGMA table_info(plan_merge_proof)")}
    con.close()
    for c in ("created_at", "updated_at"):
        assert c in cols and cols[c][3] == 1, c
        assert cols[c][2] == "REAL"
