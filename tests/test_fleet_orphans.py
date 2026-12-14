"""fleet-orphans — a branch with work and no pull request is named daily (plan 0020).

The fake forge is keyed on `Fake.__call__(method, path, token=None)`, the
same shape `fleet-watch`'s and `fleet-repo`'s tests use. Since plan 0057
migrated this tool onto `fleetforge.Forge`, that dispatcher is wrapped by
`_ForgeDouble` — the same seam plan 0051 introduced for `fleet-watch`
(`tests/test_fleet_watch._ForgeDouble`) — which reconstructs the exact
(method, path) each `Forge` verb would put on the wire and forwards it to the
Fake, so the Fake's own routing table needed no changes; only the injection
point (`_wire`, below) moved from `om._api` to `om._forge`.
"""
import base64
import importlib.machinery
import importlib.util
import json
import os
import re
import stat
import time
import urllib.parse
from pathlib import Path

import pytest

from test_fleet_watch import _broker_double

BIN = Path(__file__).resolve().parent.parent / "bin"


def _load(name, path):
    ldr = importlib.machinery.SourceFileLoader(name, str(path))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, ldr))
    ldr.exec_module(mod)
    return mod


@pytest.fixture(autouse=True)
def _pages_conf(monkeypatch, tmp_path_factory):
    """Plan 0283 classes `fleet-orphans` pages as digests, which are recorded
    and not printed. These tests read the pager's own output to check its
    dedupe, so they run under a table that pages."""
    conf = tmp_path_factory.mktemp("pagesconf") / "pages.conf"
    conf.write_text('class: page title: "fleet-orphans"\n')
    monkeypatch.setenv("EUNOMIA_PAGES_CONF", str(conf))


@pytest.fixture
def om():
    return _load("fleet_orphans", BIN / "fleet-orphans")


# --- a small, self-consistent fake Forgejo -----------------------------------


def _blank_repo(default_branch):
    return {
        "default_branch": default_branch,
        "default_status": 200,
        "branches": [],                 # list of PAGES (each a list of branch dicts)
        "pulls": [],                    # list of PAGES of pull requests (see _pr)
        "pulls_fail": False,            # the pull-request index answers 500
        "pull_get_fail": {},            # number -> the status its own GET answers
        "branches_fail": False,
        "commits": {},                  # branch name or sha -> list of PAGES
        "commits_fail_sha": set(),      # names or shas whose commit list 500s
        "files_not_sent": set(),        # shas whose one-commit read omits `files`
        "commits_path": {},             # (path, sha) -> list of PAGES
        "commits_path_fail": set(),     # (path, sha) that 500 instead of paging
        "commits_path_404_page": {},    # (path, sha) -> the page that answers 404
        "contents": {},                 # (path, ref) -> blob sha string, or absent
        "contents_fail": set(),         # (path, ref) that 500 instead of 200/404
        "contents_fail_once": set(),    # (path, ref) that 500 the first time only
        "gone_after": None,             # request count after which every read is 404
        "requests": 0,
    }


class Fake:
    """A small Forgejo, answering the way the real one was measured to
    (2026-11-18, eunomia issue 1618) where the tool depends on it:

      * `/commits?path=` for a path no commit on that ref touches is **404**,
        not an empty 200 page;
      * `/commits` lists the commit it was asked from first, whether asked by
        branch name or by sha, and every commit carries `parents`;
      * `files=false` sends `files: null`; otherwise `files` is a list, empty
        for a commit that changed nothing;
      * `/issues?type=pulls` lists pull requests with `state`, `closed_at` and
        `pull_request.merged` but no `head`; `/pulls/{n}` carries the head;
      * `/pulls` (the listing) does not answer in time. It took 37-44 s a
        page on a 57-pull-request repository against a 20 s limit, which is
        why the tool stopped reading it; `fleetforge` reports that as status 0.
    """

    def __init__(self):
        self.calls = []
        self.repos = {}
        self.search_pages = None        # list of PAGES of repo-search entries

    def repo(self, full_name, default_branch="main"):
        self.repos[full_name] = _blank_repo(default_branch)
        return self.repos[full_name]

    def __call__(self, method, path, token=None):
        self.calls.append((method, path))
        assert method == "GET", "fleet-orphans must issue GET only"
        assert token == "tok"
        url = urllib.parse.urlsplit(path)
        qs = urllib.parse.parse_qs(url.query)
        page = int(qs.get("page", ["1"])[0])

        if url.path == "/repos/search":
            if self.search_pages is None:
                return 200, {"data": []}
            return 200, {"data": self._page(self.search_pages, page)}

        m = re.match(r"^/repos/([^/]+)/([^/]+)(/.*)?$", url.path)
        if not m:
            return 404, None
        repo = f"{m.group(1)}/{m.group(2)}"
        rest = m.group(3) or ""
        fx = self.repos.get(repo)
        if fx is None:
            return 404, None

        fx["requests"] += 1
        if fx["gone_after"] is not None and fx["requests"] > fx["gone_after"]:
            return 404, None            # the token can no longer read this repository

        if rest == "":
            return fx["default_status"], (
                {"default_branch": fx["default_branch"]}
                if fx["default_status"] == 200 else None)

        if rest == "/branches":
            if fx["branches_fail"]:
                return 500, None
            return 200, self._page(fx["branches"], page)

        if rest == "/pulls":
            return 0, None              # the slow listing: no answer within the limit

        if rest == "/issues":
            assert qs.get("type") == ["pulls"], "the index must be asked for pull requests"
            if fx["pulls_fail"]:
                return 500, None
            numbers = self._pull_numbers(fx)
            return 200, [self._index_item(pr, numbers[id(pr)])
                         for pr in self._page(fx["pulls"], page)]

        m_pull = re.match(r"^/pulls/(\d+)$", rest)
        if m_pull:
            n = int(m_pull.group(1))
            if n in fx["pull_get_fail"]:
                return fx["pull_get_fail"][n], None
            numbers = self._pull_numbers(fx)
            for pr in (pr for pg in fx["pulls"] for pr in pg):
                if numbers[id(pr)] == n:
                    return 200, {**{k: v for k, v in pr.items() if k != "index"},
                                 "number": n}
            return 404, None

        if rest == "/commits":
            sha = qs.get("sha", [None])[0]
            path_param = qs.get("path", [None])[0]
            limit = int(qs.get("limit", ["50"])[0])
            with_files = qs.get("files", ["true"])[0] != "false"
            if path_param:
                p = urllib.parse.unquote(path_param)
                if (p, sha) in fx["commits_path_fail"]:
                    return 500, None
                if fx["commits_path_404_page"].get((p, sha)) == page:
                    return 404, None
                pages = fx["commits_path"].get((p, sha))
                if not pages or not any(pages):
                    return 404, None    # FileCommitsCount == 0: no commit touches it
                return 200, self._sent(self._page(pages, page), with_files, fx)
            if sha in fx["commits_fail_sha"]:
                return 500, None
            pages = self._history(fx, sha)
            if pages is None:
                return 404, None
            if limit == 1:
                first = [c for pg in pages for c in pg][:1]
                return 200, self._sent(first if page == 1 else [], with_files, fx,
                                       one=True)
            return 200, self._sent(self._page(pages, page), with_files, fx)

        if rest.startswith("/contents/"):
            filepath = urllib.parse.unquote(rest[len("/contents/"):])
            ref = qs.get("ref", [None])[0]
            if (filepath, ref) in fx["contents_fail"]:
                return 500, None
            if (filepath, ref) in fx["contents_fail_once"]:
                fx["contents_fail_once"].discard((filepath, ref))
                return 500, None
            blob = fx["contents"].get((filepath, ref))
            if blob is None:
                return 404, None
            return 200, {"sha": blob}

        return 404, None

    @staticmethod
    def _page(pages, page):
        return pages[page - 1] if 0 < page <= len(pages) else []

    @staticmethod
    def _pull_numbers(fx):
        """{id(pull): number}: its own `number`, else its place in the fixture."""
        flat = [pr for pg in fx["pulls"] for pr in pg]
        return {id(pr): pr.get("number", i) for i, pr in enumerate(flat, 1)}

    @staticmethod
    def _index_item(pr, number):
        """One pull request as the issues index lists it: no `head`. A
        fixture that needs an odd item says so under `index`."""
        if "index" in pr:
            return pr["index"]
        return {"number": number, "state": pr.get("state"),
                "closed_at": pr.get("closed_at"),
                "pull_request": {"merged": pr.get("merged"), "merged_at": None}}

    @staticmethod
    def _linked(pages):
        """The PAGES of one listing with every commit given `parents`: its
        own where the fixture names them, else the commit listed after it —
        a straight line, which is what a two-commit fixture means — and none
        for the last."""
        flat = [c for pg in pages for c in pg]
        after = {id(c): flat[i + 1]["sha"] if i + 1 < len(flat) else None
                 for i, c in enumerate(flat)}
        return [[c if "parents" in c else
                 {**c, "parents": ([{"sha": after[id(c)]}] if after[id(c)] else [])}
                 for c in pg] for pg in pages]

    def _history(self, fx, sha):
        """The PAGES of history reachable from `sha`: a listing the fixture
        keyed by that name, the listing of the branch whose tip it is, or the
        rest of any listing from that commit on. None when nothing has it."""
        if sha in fx["commits"]:
            return self._linked(fx["commits"][sha])
        for pg in fx["branches"]:
            for br in pg:
                if (br.get("commit") or {}).get("id") == sha and br.get("name") in fx["commits"]:
                    return self._linked(fx["commits"][br["name"]])
        for pages in fx["commits"].values():
            flat = [c for pg in self._linked(pages) for c in pg]
            for i, c in enumerate(flat):
                if c.get("sha") == sha:
                    return [flat[i:]]
        return None

    @staticmethod
    def _sent(commits, with_files, fx, one=False):
        out = []
        for c in commits:
            c = dict(c)
            if not with_files or (one and c.get("sha") in fx["files_not_sent"]):
                c["files"] = None
            out.append(c)
        return out


_READ_VERBS = {"search_repos", "get_repo", "list_branches", "list_pull_issues",
              "get_pull", "list_commits", "get_contents"}


class _ForgeDouble:
    """`fleetforge.Forge`-shaped double over a `Fake`'s existing
    `(method, path, token=None)` dispatcher — the same seam plan 0051
    introduced for `fleet-watch` (`tests/test_fleet_watch._ForgeDouble`).
    Each verb below reconstructs the exact (method, path) the real
    `fleetforge.Forge` verb would put on the wire, so `Fake` routes on what a
    real request looks like; the injection point is `om._forge` (`_wire`).

    `verbs_used` records which of the seven verbs fleet-orphans actually
    calls (plan 0057 D1, and eunomia issue 1618 for the two pull-request
    reads) — `_ForgeDouble` implements only those, so a stray call to a write
    verb (`post_status`, `create_issue_comment`, `edit_pull_body`), or to the
    `list_pulls` listing the tool stopped reading, raises `AttributeError`
    here rather than silently reaching a real forge."""

    def __init__(self, dispatch, token=None):
        self._dispatch = dispatch
        self.token = token
        self.verbs_used = []

    def _call(self, verb, path):
        self.verbs_used.append(verb)
        return self._dispatch("GET", path, token=self.token)

    def search_repos(self, page=1, limit=50):
        return self._call("search_repos", f"/repos/search?limit={limit}&page={page}")

    def get_repo(self, repo):
        return self._call("get_repo", f"/repos/{repo}")

    def list_branches(self, repo, page=1, limit=50):
        return self._call("list_branches",
                          f"/repos/{repo}/branches?limit={limit}&page={page}")

    def list_pull_issues(self, repo, state="all", page=1, limit=50):
        return self._call(
            "list_pull_issues",
            f"/repos/{repo}/issues?type=pulls&state={state}&page={page}&limit={limit}")

    def get_pull(self, repo, n):
        return self._call("get_pull", f"/repos/{repo}/pulls/{n}")

    def list_commits(self, repo, sha=None, path=None, page=1, limit=50,
                     stat=None, verification=None, files=None):
        q = [f"limit={limit}"]
        if sha:
            q.append(f"sha={urllib.parse.quote(sha, safe='')}")
        if path:
            q.append(f"path={urllib.parse.quote(path)}")
        q.append(f"page={page}")
        for key, value in (("stat", stat), ("verification", verification),
                           ("files", files)):
            if value is not None:
                q.append(f"{key}={'true' if value else 'false'}")
        return self._call("list_commits", f"/repos/{repo}/commits?{'&'.join(q)}")

    def get_contents(self, repo, path, ref=None):
        q = f"?ref={urllib.parse.quote(ref, safe='')}" if ref else ""
        return self._call("get_contents",
                          f"/repos/{repo}/contents/{urllib.parse.quote(path)}{q}")


def _c(sha, created, files=None, parents=None):
    c = {"sha": sha, "created": created, "files": files or []}
    if parents is not None:
        c["parents"] = [{"sha": p} for p in parents]
    return c


def _br(name, sha):
    return {"name": name, "commit": {"id": sha}}


def _pr(state, head_repo, head_ref, merged=False, closed_at=None):
    return {"state": state, "merged": merged, "closed_at": closed_at,
           "head": {"ref": head_ref, "repo": {"full_name": head_repo}}}


OLD = "2020-01-01T00:00:00Z"
OLD2 = "2020-01-02T00:00:00Z"


def _wire(om, monkeypatch, fake, tmp_path, double=None):
    """Wires the fake forge/token/state dir, and points the DEFAULT config
    path (fleet-repo's own `CONF` global, which `read_conf(None)` falls back
    to) at a file listing exactly the fake's repos — the real
    config/repos.conf must never leak into a test that calls `om.main([])`
    with no `--conf`.

    `om._forge` is the builder `bin/fleet-orphans`'s `run()` calls with the
    fetched token (plan 0057 D4, mirroring `fleet-watch`'s `_forge`/`_wire`
    seam) — one `_ForgeDouble` instance is reused across a run, its bound
    `token` refreshed on every `_forge(token)` call. `fake.forge_double` is
    exposed so a test can read `.verbs_used` afterward."""
    forge = (double or _ForgeDouble)(fake)
    fake.forge_double = forge

    def _forge_builder(token):
        forge.token = token
        return forge

    monkeypatch.setattr(om, "_forge", _forge_builder)
    monkeypatch.setattr(om, "_token", lambda: ("tok", ""))
    monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(tmp_path / ".fleet"))
    monkeypatch.delenv("FLEET_NTFY_URL", raising=False)
    conf = tmp_path / "_auto_repos.conf"
    conf.write_text("".join(f"repo: {r} dispatch\n" for r in fake.repos))
    monkeypatch.setattr(om.repo_mod, "CONF", conf)
    return conf


def _fork(fx, branch_sha, base_sha, base_created, branch_files=None):
    """Wire the common shape: branch forked from base_sha, one extra commit."""
    fx["commits"][branch_sha] = [[
        _c(branch_sha, OLD2, files=branch_files), _c(base_sha, OLD, files=[]),
    ]]


# --- classification ----------------------------------------------------------


def test_orphan_differing_blob_and_old_tip(om, monkeypatch, tmp_path, capsys):
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1"), _br("feat/thing", "c1")]]
    fx["commits"]["feat/thing"] = [[
        _c("c1", OLD2, files=[{"filename": "plans/0001-foo.md", "status": "modified"}]),
        _c("m1", OLD, files=[]),
    ]]
    fx["commits"]["main"] = [[_c("m1", OLD)]]
    fx["commits_path"][("plans/0001-foo.md", "main")] = [[_c("m1", OLD)]]
    fx["contents"][("plans/0001-foo.md", "c1")] = "blobB"
    fx["contents"][("plans/0001-foo.md", "m1")] = "blobM"
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    out = capsys.readouterr().out
    assert rc == om.EXIT_ORPHANS
    assert "operator/x feat/thing orphan c1" in out
    assert "documents=plans/0001-foo.md" in out


def test_stale_when_every_blob_equal(om, monkeypatch, tmp_path, capsys):
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1"), _br("feat/thing", "c1")]]
    fx["commits"]["feat/thing"] = [[
        _c("c1", OLD2, files=[{"filename": "plans/0001-foo.md", "status": "modified"}]),
        _c("m1", OLD, files=[]),
    ]]
    fx["commits"]["main"] = [[_c("m1", OLD)]]
    fx["commits_path"][("plans/0001-foo.md", "main")] = [[_c("m1", OLD)]]
    fx["contents"][("plans/0001-foo.md", "c1")] = "blobSame"
    fx["contents"][("plans/0001-foo.md", "m1")] = "blobSame"
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    out = capsys.readouterr().out
    assert rc == om.EXIT_OK
    assert "operator/x feat/thing stale c1" in out

    # printed on a SECOND run too -- stale is never deduped/suppressed
    rc2 = om.main([])
    out2 = capsys.readouterr().out
    assert rc2 == om.EXIT_OK
    assert "operator/x feat/thing stale c1" in out2


def test_offset_timestamp_is_parsed_so_a_true_orphan_is_reported(
        om, monkeypatch, tmp_path, capsys):
    """Forgejo serialises timestamps in the SERVER's offset, not always a
    trailing Z (fleet-watch's `_ts_utc` docstring). A Z-only strptime parses
    every commit date as None, which reads every tip as ageless and
    silently downgrades every real orphan to quiet (r2 finding)."""
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1"), _br("feat/thing", "c1")]]
    fx["commits"]["feat/thing"] = [[
        _c("c1", "2020-01-02T00:00:00-04:00",
           files=[{"filename": "plans/0001-foo.md", "status": "modified"}]),
        _c("m1", OLD, files=[]),
    ]]
    fx["commits"]["main"] = [[_c("m1", OLD)]]
    fx["commits_path"][("plans/0001-foo.md", "main")] = [[_c("m1", OLD)]]
    fx["contents"][("plans/0001-foo.md", "c1")] = "blobB"
    fx["contents"][("plans/0001-foo.md", "m1")] = "blobM"
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    out = capsys.readouterr().out
    assert rc == om.EXIT_ORPHANS
    assert "operator/x feat/thing orphan c1" in out


def test_young_tip_not_listed(om, monkeypatch, tmp_path, capsys):
    import datetime
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1"), _br("feat/thing", "c1")]]
    fx["commits"]["feat/thing"] = [[
        _c("c1", now, files=[{"filename": "plans/0001-foo.md", "status": "modified"}]),
        _c("m1", OLD, files=[]),
    ]]
    fx["commits"]["main"] = [[_c("m1", OLD)]]
    fx["commits_path"][("plans/0001-foo.md", "main")] = [[_c("m1", OLD)]]
    fx["contents"][("plans/0001-foo.md", "c1")] = "blobB"
    fx["contents"][("plans/0001-foo.md", "m1")] = "blobM"
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    out = capsys.readouterr().out
    assert rc == om.EXIT_OK
    assert "feat/thing" not in out


def test_open_pr_covers_the_branch(om, monkeypatch, tmp_path, capsys):
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1"), _br("feat/thing", "c1")]]
    fx["commits"]["feat/thing"] = [[
        _c("c1", OLD2, files=[{"filename": "x.py", "status": "modified"}]),
        _c("m1", OLD, files=[]),
    ]]
    fx["commits"]["main"] = [[_c("m1", OLD)]]
    fx["commits_path"][("x.py", "main")] = [[_c("m1", OLD)]]
    fx["contents"][("x.py", "c1")] = "blobB"
    fx["contents"][("x.py", "m1")] = "blobM"
    fx["pulls"] = [[_pr("open", "operator/x", "feat/thing")]]
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    out = capsys.readouterr().out
    assert rc == om.EXIT_OK
    assert "feat/thing" not in out


def test_closed_unmerged_pr_with_no_later_push_covers(om, monkeypatch, tmp_path):
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1"), _br("feat/thing", "c1")]]
    fx["commits"]["feat/thing"] = [[
        _c("c1", OLD2, files=[{"filename": "x.py", "status": "modified"}]),
        _c("m1", OLD, files=[]),
    ]]
    fx["commits"]["main"] = [[_c("m1", OLD)]]
    fx["commits_path"][("x.py", "main")] = [[_c("m1", OLD)]]
    fx["contents"][("x.py", "c1")] = "blobB"
    fx["contents"][("x.py", "m1")] = "blobM"
    fx["pulls"] = [[_pr("closed", "operator/x", "feat/thing", merged=False,
                        closed_at="2021-01-01T00:00:00Z")]]
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    assert rc == om.EXIT_OK


def test_closed_unmerged_pr_with_later_push_does_not_cover(om, monkeypatch, tmp_path, capsys):
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1"), _br("feat/thing", "c1")]]
    # c1 is AFTER the PR's closed_at
    fx["commits"]["feat/thing"] = [[
        _c("c1", "2022-01-01T00:00:00Z", files=[{"filename": "x.py", "status": "modified"}]),
        _c("m1", OLD, files=[]),
    ]]
    fx["commits"]["main"] = [[_c("m1", OLD)]]
    fx["commits_path"][("x.py", "main")] = [[_c("m1", OLD)]]
    fx["contents"][("x.py", "c1")] = "blobB"
    fx["contents"][("x.py", "m1")] = "blobM"
    fx["pulls"] = [[_pr("closed", "operator/x", "feat/thing", merged=False,
                        closed_at="2021-01-01T00:00:00Z")]]
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    out = capsys.readouterr().out
    assert rc == om.EXIT_ORPHANS
    assert "feat/thing orphan" in out


def test_merged_pr_never_deleted_is_stale_not_silent(om, monkeypatch, tmp_path, capsys):
    """The shape this fleet produces most: a PR merged, branch left behind."""
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1"), _br("feat/thing", "c1")]]
    fx["commits"]["feat/thing"] = [[
        _c("c1", OLD2, files=[{"filename": "x.py", "status": "modified"}]),
        _c("m1", OLD, files=[]),
    ]]
    fx["commits"]["main"] = [[_c("m1", OLD)]]
    fx["commits_path"][("x.py", "main")] = [[_c("m1", OLD)]]
    fx["contents"][("x.py", "c1")] = "blobSame"
    fx["contents"][("x.py", "m1")] = "blobSame"
    fx["pulls"] = [[_pr("closed", "operator/x", "feat/thing", merged=True,
                        closed_at="2020-06-01T00:00:00Z")]]
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    out = capsys.readouterr().out
    assert rc == om.EXIT_OK
    assert "feat/thing stale" in out


def test_commits_after_merge_is_orphan_once_old(om, monkeypatch, tmp_path, capsys):
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1"), _br("feat/thing", "c2")]]
    # c2 is a NEW commit after the merged PR's tip c1
    fx["commits"]["feat/thing"] = [[
        _c("c2", OLD2, files=[{"filename": "y.py", "status": "added"}]),
        _c("c1", OLD, files=[{"filename": "x.py", "status": "modified"}]),
        _c("m1", OLD, files=[]),
    ]]
    fx["commits"]["main"] = [[_c("m1", OLD)]]
    fx["commits_path"][("y.py", "main")] = [[_c("m1", OLD)]]
    fx["contents"][("y.py", "c2")] = "blobY"
    fx["contents"][("y.py", "m1")] = None
    fx["pulls"] = [[_pr("closed", "operator/x", "feat/thing", merged=True,
                        closed_at="2019-06-01T00:00:00Z")]]
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    out = capsys.readouterr().out
    assert rc == om.EXIT_ORPHANS
    assert "feat/thing orphan" in out


def test_branch_that_merged_main_back_in_is_not_falsely_stale(
        om, monkeypatch, tmp_path, capsys):
    """A branch that merges the default branch back into itself pulls the
    default branch's own commits into its ancestry. `branch_commits` is
    date-ordered, not topological, and the default branch keeps moving
    while the branch's own commits sit still -- so the merge-base (main's
    own commit) can sort ahead of the branch's own, earlier commit in that
    list. Stopping at the merge-base's first LIST POSITION then breaks
    right after the (typically fileless) merge commit itself, before ever
    reaching the branch's real commit: an empty touched-path set, so the
    branch was reported `stale` while its content never reached main (r2
    finding). Walking each commit's own `parents` from the tip fixes it."""
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1"), _br("feat/thing", "x1")]]
    fx["commits"]["feat/thing"] = [[
        _c("x1", "2020-01-04T00:00:00Z", files=[], parents=["b1", "m1"]),
        _c("m1", "2020-01-03T00:00:00Z", files=[], parents=["a1"]),
        _c("b1", "2020-01-02T00:00:00Z",
           files=[{"filename": "plans/orphan.md", "status": "added"}],
           parents=["a1"]),
        _c("a1", OLD, files=[], parents=[]),
    ]]
    fx["commits"]["main"] = [[
        _c("m1", "2020-01-03T00:00:00Z", files=[]),
        _c("a1", OLD, files=[]),
    ]]
    fx["contents"][("plans/orphan.md", "x1")] = "blobP"
    # main never touched plans/orphan.md -- no commits_path entry for it
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    out = capsys.readouterr().out
    assert rc == om.EXIT_ORPHANS
    assert "operator/x feat/thing orphan x1" in out
    assert "documents=plans/orphan.md" in out


def test_deleted_path_lands_when_absent_on_both_sides(om, monkeypatch, tmp_path, capsys):
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1"), _br("feat/thing", "c1")]]
    fx["commits"]["feat/thing"] = [[
        _c("c1", OLD2, files=[{"filename": "gone.py", "status": "removed"}]),
        _c("m1", OLD, files=[]),
    ]]
    fx["commits"]["main"] = [[_c("m1", OLD)]]
    # absent at branch tip (deleted) AND absent on main -> landed
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    out = capsys.readouterr().out
    assert rc == om.EXIT_OK
    assert "feat/thing stale" in out


def test_unrelated_histories_is_exit2_compare(om, monkeypatch, tmp_path, capsys):
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1"), _br("feat/thing", "c1")]]
    fx["commits"]["feat/thing"] = [[_c("c1", OLD2), _c("z9", OLD)]]
    fx["commits"]["main"] = [[_c("m1", OLD)]]
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    err = capsys.readouterr().err
    assert rc == om.EXIT_UNKNOWN
    assert "compare" in err


# --- pagination ----------------------------------------------------------------


def test_pagination_reads_to_a_confirmed_empty_page(om, monkeypatch, tmp_path, capsys):
    """A fixture on two pages; a tool that reads one page misses page two."""
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [
        [_br("main", "m1"), _br("feat/a", "ca")],
        [_br("feat/b", "cb")],
    ]
    for branch, sha in (("feat/a", "ca"), ("feat/b", "cb")):
        fx["commits"][branch] = [[_c(sha, OLD2), _c("m1", OLD)]]
    fx["commits"]["main"] = [[_c("m1", OLD)]]
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    out = capsys.readouterr().out
    assert "feat/a" in out and "feat/b" in out


def test_paginate_does_not_stop_on_a_short_page(om):
    """The property plan 0020 §3's boundary protects, stated directly: a
    stubbed forge returning a SHORT page (fewer than `PAGE_SIZE` items)
    followed by a NON-EMPTY page must not end the scan. `fleetforge.paged()`
    would stop right there (its `EXHAUSTED` rule is "a page shorter than
    page_size ends the scan") — which is exactly why `_paginate` is a local
    loop rather than a call to `paged()` (plan 0057 D3, docs/forge.md). This
    must fail if `_paginate` is ever rewritten to use `paged()` or to infer
    "the end" from page length instead of an empty page."""
    pages = {1: [{"n": 1}], 2: [{"n": 2}, {"n": 3}], 3: []}

    def page_fn(n):
        return 200, pages.get(n, [])

    assert om._paginate(page_fn) == [{"n": 1}, {"n": 2}, {"n": 3}]


def test_commit_pages_does_not_stop_on_a_short_page(om):
    """Same property as test_paginate_does_not_stop_on_a_short_page, for the
    other local pagination loop `_commit_pages` (commits, not branches/pulls)
    — a stubbed forge returning a short page followed by a non-empty one
    must still reach the second page."""
    pages = {1: [{"sha": "a"}], 2: [{"sha": "b"}, {"sha": "c"}], 3: []}

    class _StubForge:
        def list_commits(self, repo, sha=None, path=None, page=1, limit=50, **switches):
            return 200, pages.get(page, [])

    out = list(om._commit_pages("owner/repo", _StubForge(), sha="deadbeef"))
    assert out == [[{"sha": "a"}], [{"sha": "b"}, {"sha": "c"}]]


def test_a_short_page_still_costs_a_confirming_request(om, monkeypatch, tmp_path):
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1")]]     # one short page; no other branches
    _wire(om, monkeypatch, fake, tmp_path)
    om.main([])
    branch_calls = [c for c in fake.calls if "/branches" in c[1]]
    assert len(branch_calls) == 2, "must fetch the confirming empty page too"


def test_three_pages_where_the_second_is_a_full_page(om, monkeypatch, tmp_path):
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1")], [_br(f"feat/{i}", f"c{i}") for i in range(2)], []]
    for i in range(2):
        fx["commits"][f"feat/{i}"] = [[_c(f"c{i}", OLD2), _c("m1", OLD)]]
    fx["commits"]["main"] = [[_c("m1", OLD)]]
    _wire(om, monkeypatch, fake, tmp_path)
    om.main([])
    branch_calls = [c for c in fake.calls if "/branches" in c[1]]
    assert len(branch_calls) == 3


def test_a_pulls_page_that_fails_to_parse_is_exit2_and_prints_nothing(
        om, monkeypatch, tmp_path, capsys):
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1"), _br("feat/thing", "c1")]]
    fx["pulls_fail"] = True
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    out = capsys.readouterr().out
    assert rc == om.EXIT_UNKNOWN
    assert "feat/thing" not in out


def test_a_branches_page_that_fails_prints_no_classification(om, monkeypatch, tmp_path, capsys):
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches_fail"] = True
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    out = capsys.readouterr().out
    assert rc == om.EXIT_UNKNOWN
    assert "operator/x " not in out.replace("scanning 1 repositor", "")


def test_default_branch_unreadable_is_exit2(om, monkeypatch, tmp_path):
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["default_status"] = 500
    _wire(om, monkeypatch, fake, tmp_path)
    assert om.main([]) == om.EXIT_UNKNOWN


# --- unprintable names ---------------------------------------------------------


def test_unprintable_branch_name_is_reported_and_not_classified(
        om, monkeypatch, tmp_path, capsys):
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1"), _br("../etc/passwd", "cbad")]]
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    out = capsys.readouterr().out
    assert rc == om.EXIT_UNKNOWN
    assert om.UNPRINTABLE in out
    assert not any("/commits" in c[1] and "cbad" in c[1] for c in fake.calls)
    assert not any("../etc/passwd" in c[1] for c in fake.calls)


def test_a_shell_metachar_branch_name_is_unprintable(om, monkeypatch, tmp_path, capsys):
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1"), _br("feat/`rm -rf`", "cbad")]]
    _wire(om, monkeypatch, fake, tmp_path)

    om.main([])
    out = capsys.readouterr().out
    assert om.UNPRINTABLE in out


def test_a_repo_name_that_fails_validation_is_skipped_under_all(om, monkeypatch, tmp_path, capsys):
    fake = Fake()
    fake.search_pages = [[{"full_name": "operator/ok"}, {"full_name": "Operator/Bad"}]]
    fx = fake.repo("operator/ok")
    fx["branches"] = [[_br("main", "m1")]]
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main(["--all"])
    err = capsys.readouterr().err
    assert rc == om.EXIT_UNKNOWN
    assert "search" in err
    assert not any("Operator/Bad" in c[1] for c in fake.calls)


# --- config ----------------------------------------------------------------


def test_conf_row_rejected_is_exit2_reason_conf(om, monkeypatch, tmp_path, capsys):
    conf = tmp_path / "repos.conf"
    conf.write_text("repo: operator/ok dispatch\nnonsense line\n")
    fake = Fake()
    fx = fake.repo("operator/ok")
    fx["branches"] = [[_br("main", "m1")]]
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main(["--conf", str(conf)])
    err = capsys.readouterr().err
    assert rc == om.EXIT_UNKNOWN
    assert "conf" in err


def test_empty_conf_reports_zero_not_clean(om, monkeypatch, tmp_path, capsys):
    fake = Fake()
    _wire(om, monkeypatch, fake, tmp_path)
    rc = om.main(["--conf", str(tmp_path / "nope.conf")])
    out = capsys.readouterr().out
    assert rc == om.EXIT_OK
    assert "scanning 0 repositor" in out


# --- --all / visibility -------------------------------------------------------


def test_visibility_loss_under_all_is_exit2(om, monkeypatch, tmp_path, capsys):
    fake = Fake()
    fake.search_pages = [[{"full_name": "operator/x"}, {"full_name": "operator/y"}]]
    fake.repo("operator/x")["branches"] = [[_br("main", "m1")]]
    fake.repo("operator/y")["branches"] = [[_br("main", "m1")]]
    _wire(om, monkeypatch, fake, tmp_path)
    assert om.main(["--all"]) == om.EXIT_OK

    fake2 = Fake()
    fake2.search_pages = [[{"full_name": "operator/x"}]]     # operator/y vanished
    fake2.repo("operator/x")["branches"] = [[_br("main", "m1")]]
    _wire(om, monkeypatch, fake2, tmp_path)
    rc = om.main(["--all"])
    err = capsys.readouterr().err
    assert rc == om.EXIT_UNKNOWN
    assert "visibility" in err and "operator/y" in err


# --- dedupe / paging -----------------------------------------------------------


def test_paging_dedupes_on_repo_and_sha_then_pages_on_a_new_tip(
        om, monkeypatch, tmp_path, capsys):
    def make_fake(tip_sha):
        fake = Fake()
        fx = fake.repo("operator/x")
        fx["branches"] = [[_br("main", "m1"), _br("feat/thing", tip_sha)]]
        fx["commits"]["feat/thing"] = [[
            _c(tip_sha, OLD2, files=[{"filename": "x.py", "status": "modified"}]),
            _c("m1", OLD, files=[]),
        ]]
        fx["commits"]["main"] = [[_c("m1", OLD)]]
        fx["commits_path"][("x.py", "main")] = [[_c("m1", OLD)]]
        fx["contents"][("x.py", tip_sha)] = "blobB"
        fx["contents"][("x.py", "m1")] = "blobM"
        return fake

    fake1 = make_fake("c1")
    _wire(om, monkeypatch, fake1, tmp_path)
    om.main([])
    first = capsys.readouterr().err
    assert "NOTIFY" in first and "c1" in first

    fake1b = make_fake("c1")
    _wire(om, monkeypatch, fake1b, tmp_path)
    om.main([])
    second = capsys.readouterr().err
    assert "NOTIFY" not in second, "a rescan of a known tip must be silent"

    fake2 = make_fake("c2")
    _wire(om, monkeypatch, fake2, tmp_path)
    om.main([])
    third = capsys.readouterr().err
    assert "NOTIFY" in third and "c2" in third, "a new tip is a new finding"


def test_exit2_reason_pages_once_while_its_troubles_are_the_same(om, monkeypatch, tmp_path, capsys):
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["default_status"] = 500
    _wire(om, monkeypatch, fake, tmp_path)

    om.main([])
    first = capsys.readouterr().err
    assert "NOTIFY" in first

    fake2 = Fake()
    fx2 = fake2.repo("operator/x")
    fx2["default_status"] = 500
    _wire(om, monkeypatch, fake2, tmp_path)
    om.main([])
    second = capsys.readouterr().err
    assert "NOTIFY" not in second, "same reason, same troubles: silent"


# --- exit-2 paging: the count, and only when the set changes ----------------------
#
# `fleet-orphans: compare` named the same branch on 56 mornings while the other
# 107 troubles behind it changed in the log only. A reason now pages when its
# SET of troubles is not the one it last paged for, and the page says how many.


def _walk_failures(om, monkeypatch, tmp_path, n, default_status=200):
    """operator/x with `n` branches whose commit walk fails: `n` compare troubles."""
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["default_status"] = default_status
    fx["branches"] = [[_br("main", "m1")] + [_br(f"feat/{i}", f"c{i}") for i in range(n)]]
    fx["commits"]["main"] = [[_c("m1", OLD)]]
    fx["commits_fail_sha"] = {f"c{i}" for i in range(n)}
    _wire(om, monkeypatch, fake, tmp_path)
    return fake


def _pages(err):
    return [l for l in err.splitlines() if "NOTIFY" in l]


def test_an_exit2_page_says_how_many_troubles_and_names_the_first(
        om, monkeypatch, tmp_path, capsys):
    _walk_failures(om, monkeypatch, tmp_path, 3)
    om.main([])
    pages = _pages(capsys.readouterr().err)
    assert pages == ["fleet-orphans: NOTIFY fleet-orphans: compare — 3 troubles, "
                     "first: operator/x/feat/0: commit walk failed"]


def test_one_trouble_is_not_called_troubles(om, monkeypatch, tmp_path, capsys):
    _walk_failures(om, monkeypatch, tmp_path, 1)
    om.main([])
    assert "compare — 1 trouble, first: operator/x/feat/0" in capsys.readouterr().err


def test_an_unchanged_set_of_troubles_is_silent_on_a_later_day(
        om, monkeypatch, tmp_path, capsys):
    """The same troubles the next morning are not news. It used to page once
    per calendar day, so an unchanged page was the only signal there was."""
    import datetime
    _walk_failures(om, monkeypatch, tmp_path, 2)
    om.main([])
    assert len(_pages(capsys.readouterr().err)) == 1

    later = om.lib.now_utc() + datetime.timedelta(days=3)
    monkeypatch.setattr(om.lib, "now_utc", lambda: later)
    _walk_failures(om, monkeypatch, tmp_path, 2)
    om.main([])
    assert _pages(capsys.readouterr().err) == []


def test_a_changed_set_of_troubles_pages_again_the_same_day(
        om, monkeypatch, tmp_path, capsys):
    """A third branch joined the two: same reason, same first line, new page."""
    _walk_failures(om, monkeypatch, tmp_path, 2)
    om.main([])
    capsys.readouterr()

    _walk_failures(om, monkeypatch, tmp_path, 3)
    om.main([])
    pages = _pages(capsys.readouterr().err)
    assert len(pages) == 1 and "3 troubles, first: operator/x/feat/0" in pages[0]


def test_a_trouble_that_went_away_and_came_back_pages_again(
        om, monkeypatch, tmp_path, capsys):
    _walk_failures(om, monkeypatch, tmp_path, 1)
    om.main([])
    _walk_failures(om, monkeypatch, tmp_path, 0)
    assert om.main([]) == om.EXIT_OK
    capsys.readouterr()

    _walk_failures(om, monkeypatch, tmp_path, 1)
    om.main([])
    assert len(_pages(capsys.readouterr().err)) == 1


def test_a_run_that_could_not_look_does_not_forget_what_was_paged(
        om, monkeypatch, tmp_path, capsys):
    """A morning with no token sees no compare trouble because it sees
    nothing. That is not the troubles going away: when the token is back and
    they are the same, they are not paged a second time."""
    _walk_failures(om, monkeypatch, tmp_path, 2)
    om.main([])
    capsys.readouterr()

    _walk_failures(om, monkeypatch, tmp_path, 2)
    monkeypatch.setattr(om, "_token", lambda: (None, "token helper produced no token"))
    om.main([])
    pages = _pages(capsys.readouterr().err)
    assert len(pages) == 1 and "fleet-orphans: token" in pages[0]

    _walk_failures(om, monkeypatch, tmp_path, 2)
    om.main([])
    assert _pages(capsys.readouterr().err) == []


def test_an_entry_from_the_per_day_ledger_pages_once_more_then_is_quiet(
        om, monkeypatch, tmp_path, capsys):
    """The state file the installed unit has today holds `{reason, day}`."""
    _walk_failures(om, monkeypatch, tmp_path, 2)
    state_path = tmp_path / ".fleet" / "orphans.state.json"
    state_path.parent.mkdir(parents=True)
    today = om.lib.now_utc().strftime("%Y-%m-%d")
    state_path.write_text(json.dumps(
        {"findings": [], "visible": [], "exit2": [{"reason": "compare", "day": today}]}))
    om.main([])
    assert len(_pages(capsys.readouterr().err)) == 1

    _walk_failures(om, monkeypatch, tmp_path, 2)
    om.main([])
    assert _pages(capsys.readouterr().err) == []


def test_a_repeated_trouble_line_counts_each_time(om):
    """Two conf rows rejected for the same reason print the same line twice
    and the page says 2. One of them fixed is a change, so it must be a
    different set."""
    assert om._trouble_set(["a", "a"]) != om._trouble_set(["a"])
    assert om._trouble_set(["a", "b"]) == om._trouble_set(["b", "a"])


def test_the_exit2_ledger_holds_a_reason_and_a_digest_and_no_trouble_text(
        om, monkeypatch, tmp_path):
    _walk_failures(om, monkeypatch, tmp_path, 2)
    om.main([])
    raw = (tmp_path / ".fleet" / "orphans.state.json").read_text()
    state = json.loads(raw)
    assert [sorted(e) for e in state["exit2"]] == [["reason", "set"]]
    assert state["exit2"][0]["reason"] in om.REASONS
    assert re.fullmatch(r"[0-9a-f]{16}", state["exit2"][0]["set"])
    assert "feat/" not in raw and "commit walk" not in raw


# --- a repository left out by its row ------------------------------------------------


def _two_repos(om, monkeypatch, tmp_path, search=False):
    fake = Fake()
    for name in ("operator/x", "operator/legacy"):
        fx = fake.repo(name)
        fx["branches"] = [[_br("main", "m1"), _br("cells/a", "z1")]]
        fx["commits"]["main"] = [[_c("m1", OLD)]]
        fx["commits"]["cells/a"] = [[_c("z1", OLD2)]]       # no shared history
    if search:
        fake.search_pages = [[{"full_name": "operator/legacy"}, {"full_name": "operator/x"}]]
    conf = _wire(om, monkeypatch, fake, tmp_path)
    conf.write_text("repo: operator/x dispatch\n"
                    "repo: operator/legacy dispatch no-orphan-scan\n")
    return fake


@pytest.mark.parametrize("argv", [[], ["--all"]])
def test_a_repository_marked_no_orphan_scan_is_left_out_and_named(
        om, monkeypatch, tmp_path, capsys, argv):
    """bakeoff-dlife-legacy: 85 of the 85 troubles left after issue 1618. Its
    default branch is one cell among 86 that share no history, so none of its
    branches is work waiting for a pull request. Left out is said, never
    folded into the scanned count."""
    fake = _two_repos(om, monkeypatch, tmp_path, search=bool(argv))
    rc = om.main(argv)
    cap = capsys.readouterr()
    assert rc == om.EXIT_UNKNOWN            # operator/x's own unrelated branch still counts
    assert "fleet-orphans: scanning 1 repository: operator/x\n" in cap.out
    assert "fleet-orphans: not scanned (no-orphan-scan): operator/legacy\n" in cap.out
    assert [l for l in cap.err.splitlines() if "EXIT2" in l] == [
        "fleet-orphans: EXIT2 compare: operator/x/cells/a: no shared history with main"]
    assert not [u for _, u in fake.calls if "/repos/operator/legacy" in u]


def test_a_repository_left_out_is_still_visible(om, monkeypatch, tmp_path, capsys):
    """Left out of the scan is not gone from the forge: the next `--all` run
    must not report it as a repository that disappeared."""
    _two_repos(om, monkeypatch, tmp_path, search=True)
    om.main(["--all"])
    state = json.loads((tmp_path / ".fleet" / "orphans.state.json").read_text())
    assert "operator/legacy" in state["visible"]
    capsys.readouterr()

    _two_repos(om, monkeypatch, tmp_path, search=True)
    om.main(["--all"])
    assert "visibility" not in capsys.readouterr().err


def test_a_misspelt_flag_under_all_is_said_and_the_repository_is_scanned(
        om, monkeypatch, tmp_path, capsys):
    """`--all` takes its repositories from the forge and reads repos.conf only
    for this flag. A row it cannot read must not pass in silence: the
    repository is scanned, and the row is a `conf` trouble."""
    fake = _two_repos(om, monkeypatch, tmp_path, search=True)
    om.repo_mod.CONF.write_text("repo: operator/x dispatch\n"
                                "repo: operator/legacy dispatch no-orphan-scn\n")
    rc = om.main(["--all"])
    cap = capsys.readouterr()
    assert rc == om.EXIT_UNKNOWN
    assert "scanning 2 repositories: operator/legacy, operator/x" in cap.out
    assert "not scanned" not in cap.out
    assert [l for l in cap.err.splitlines() if "EXIT2 conf:" in l and "unknown flag" in l]
    assert [u for _, u in fake.calls if "/repos/operator/legacy" in u]


def test_a_run_with_no_repository_list_does_not_forget_what_was_paged(
        om, monkeypatch, tmp_path, capsys):
    """A missing repos.conf scans nothing and so sees no trouble. That is
    not the troubles going away."""
    _walk_failures(om, monkeypatch, tmp_path, 2)
    om.main([])
    capsys.readouterr()

    _walk_failures(om, monkeypatch, tmp_path, 2)
    om.repo_mod.CONF.unlink()
    assert om.main([]) == om.EXIT_OK
    capsys.readouterr()

    _walk_failures(om, monkeypatch, tmp_path, 2)
    om.main([])
    assert _pages(capsys.readouterr().err) == []


def test_no_line_about_leaving_out_when_nothing_is_left_out(om, monkeypatch, tmp_path, capsys):
    fake = Fake()
    fake.repo("operator/x")["branches"] = [[_br("main", "m1")]]
    _wire(om, monkeypatch, fake, tmp_path)
    om.main([])
    assert "not scanned" not in capsys.readouterr().out


def test_unprintable_branch_finding_dedupes_and_stores_the_marker(
        om, monkeypatch, tmp_path, capsys):
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1"), _br("../bad", "cbad")]]
    _wire(om, monkeypatch, fake, tmp_path)
    om.main([])
    state = json.loads((tmp_path / ".fleet" / "orphans.state.json").read_text())
    assert any(f["branch"] == om.UNPRINTABLE and f["sha"] == "cbad"
              for f in state["findings"])


# --- --dry-run -----------------------------------------------------------------


def test_dry_run_sends_and_writes_nothing_but_reports_the_real_exit_code(
        om, monkeypatch, tmp_path, capsys):
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1"), _br("feat/thing", "c1")]]
    fx["commits"]["feat/thing"] = [[
        _c("c1", OLD2, files=[{"filename": "x.py", "status": "modified"}]),
        _c("m1", OLD, files=[]),
    ]]
    fx["commits"]["main"] = [[_c("m1", OLD)]]
    fx["commits_path"][("x.py", "main")] = [[_c("m1", OLD)]]
    fx["contents"][("x.py", "c1")] = "blobB"
    fx["contents"][("x.py", "m1")] = "blobM"
    _wire(om, monkeypatch, fake, tmp_path)

    state_path = tmp_path / ".fleet" / "orphans.state.json"
    assert not state_path.exists()
    rc = om.main(["--dry-run"])
    out = capsys.readouterr().out
    assert rc == om.EXIT_ORPHANS
    assert "feat/thing orphan" in out
    assert not state_path.exists(), "a dry run must write no state"

    # and a REAL run afterwards still pages -- the dry run consumed nothing
    fake2 = Fake()
    fx2 = fake2.repo("operator/x")
    fx2["branches"] = fx["branches"]
    fx2["commits"] = fx["commits"]
    fx2["commits_path"] = fx["commits_path"]
    fx2["contents"] = fx["contents"]
    _wire(om, monkeypatch, fake2, tmp_path)
    om.main([])
    err = capsys.readouterr().err
    assert "NOTIFY" in err


def test_dry_run_state_byte_identical_when_state_preexists(om, monkeypatch, tmp_path):
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1")]]
    _wire(om, monkeypatch, fake, tmp_path)
    om.main([])                                     # create real state
    state_path = tmp_path / ".fleet" / "orphans.state.json"
    before = state_path.read_bytes()

    om.main(["--dry-run"])
    assert state_path.read_bytes() == before


# --- state file shape -----------------------------------------------------------


def test_state_file_holds_only_the_three_collections(om, monkeypatch, tmp_path):
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1")]]
    _wire(om, monkeypatch, fake, tmp_path)
    om.main([])
    state = json.loads((tmp_path / ".fleet" / "orphans.state.json").read_text())
    assert set(state) == {"findings", "visible", "exit2"}


# --- PR-map correctness --------------------------------------------------------


def test_fork_pr_with_same_head_ref_does_not_mask(om, monkeypatch, tmp_path, capsys):
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1"), _br("feat/thing", "c1")]]
    fx["commits"]["feat/thing"] = [[
        _c("c1", OLD2, files=[{"filename": "x.py", "status": "modified"}]),
        _c("m1", OLD, files=[]),
    ]]
    fx["commits"]["main"] = [[_c("m1", OLD)]]
    fx["commits_path"][("x.py", "main")] = [[_c("m1", OLD)]]
    fx["contents"][("x.py", "c1")] = "blobB"
    fx["contents"][("x.py", "m1")] = "blobM"
    fx["pulls"] = [[_pr("open", "someone-else/x", "feat/thing")]]   # a FORK's PR
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    out = capsys.readouterr().out
    assert rc == om.EXIT_ORPHANS
    assert "feat/thing orphan" in out


def test_null_head_repo_masks_nothing(om, monkeypatch, tmp_path, capsys):
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1"), _br("feat/thing", "c1")]]
    fx["commits"]["feat/thing"] = [[
        _c("c1", OLD2, files=[{"filename": "x.py", "status": "modified"}]),
        _c("m1", OLD, files=[]),
    ]]
    fx["commits"]["main"] = [[_c("m1", OLD)]]
    fx["commits_path"][("x.py", "main")] = [[_c("m1", OLD)]]
    fx["contents"][("x.py", "c1")] = "blobB"
    fx["contents"][("x.py", "m1")] = "blobM"
    fx["pulls"] = [[{"state": "open", "merged": False, "closed_at": None,
                     "head": {"ref": "feat/thing", "repo": None}}]]
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    out = capsys.readouterr().out
    assert rc == om.EXIT_ORPHANS
    assert "feat/thing orphan" in out


def test_historical_but_not_tip_blob_match_is_stale(om, monkeypatch, tmp_path, capsys):
    """A branch whose blob equals an OLDER main blob of the path, not the tip's."""
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m2"), _br("feat/thing", "c1")]]
    fx["commits"]["feat/thing"] = [[
        _c("c1", OLD2, files=[{"filename": "x.py", "status": "modified"}]),
        _c("m1", OLD, files=[]),
    ]]
    # main advanced past the merge-base: m2 (tip, different blob) -> m1 (merge-base)
    fx["commits"]["main"] = [[_c("m2", "2020-02-01T00:00:00Z"), _c("m1", OLD)]]
    fx["commits_path"][("x.py", "main")] = [[
        _c("m2", "2020-02-01T00:00:00Z"), _c("m1", OLD)]]
    fx["contents"][("x.py", "c1")] = "blobM"          # matches the OLDER commit
    fx["contents"][("x.py", "m2")] = "blobOther"
    fx["contents"][("x.py", "m1")] = "blobM"
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    out = capsys.readouterr().out
    assert rc == om.EXIT_OK
    assert "feat/thing stale" in out


# --- eunomia issue 1618 ----------------------------------------------------------
#
# Four things the daily scan gave up on, each of them measured against the
# forge on 2026-11-18 before the tool was changed (the `Fake` above answers
# the way the forge did): fifteen repositories skipped because the pull-request
# listing did not answer in time; a branch that adds a file reported as a
# failed read; a branch that touches a dot path never classified; and, behind
# the first, history reads too slow to finish.


def _one_branch(fake, path="x.py", tip_blob="blobB", main_blob="blobM",
                branch="feat/thing"):
    """operator/x: `branch`, one old commit (c1) ahead of main's only commit
    (m1), changing `path`. `main_blob=None` is a path main has never had."""
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1"), _br(branch, "c1")]]
    fx["commits"][branch] = [[
        _c("c1", OLD2, files=[{"filename": path, "status": "modified"}]),
        _c("m1", OLD, files=[]),
    ]]
    fx["commits"]["main"] = [[_c("m1", OLD)]]
    fx["contents"][(path, "c1")] = tip_blob
    if main_blob is not None:
        fx["commits_path"][(path, "main")] = [[_c("m1", OLD)]]
        fx["contents"][(path, "m1")] = main_blob
    return fx


def _commit_reads(fake):
    return [u for _, u in fake.calls if "/commits?" in u]


# --- pull requests: the index, then the head -------------------------------------


class _WithTheSlowListing(_ForgeDouble):
    """A double that still has the `/pulls` listing. `Fake` answers it the
    way the forge answered this tool for fifteen repositories: not in time."""

    def list_pulls(self, repo, state="all", page=1, limit=50, sort=None):
        return self._call("list_pulls",
                          f"/repos/{repo}/pulls?state={state}&page={page}&limit={limit}")


def test_a_repository_whose_pull_listing_does_not_answer_is_still_scanned(
        om, monkeypatch, tmp_path, capsys):
    """What 15 of 54 repositories looked like every morning: `/pulls?state=all`
    took longer than the client waits, and the repository was dropped before
    a single branch was looked at. The pull requests are read another way now,
    so the branch gets its line."""
    fake = Fake()
    fx = _one_branch(fake)
    fx["pulls"] = [[_pr("closed", "operator/x", "feat/earlier", merged=True,
                        closed_at="2020-06-01T00:00:00Z")]]
    _wire(om, monkeypatch, fake, tmp_path, double=_WithTheSlowListing)

    rc = om.main([])
    cap = capsys.readouterr()
    assert rc == om.EXIT_ORPHANS
    assert "operator/x feat/thing orphan c1" in cap.out
    assert "EXIT2" not in cap.err
    assert "list_pulls" not in fake.forge_double.verbs_used


def test_a_merged_pull_request_is_listed_but_never_fetched(om, monkeypatch, tmp_path, capsys):
    """A merged pull request covers nothing — the landed test decides — so its
    head is not worth a request. eunomia had 782 of them on 2026-11-18."""
    fake = Fake()
    fx = _one_branch(fake)
    fx["pulls"] = [[_pr("closed", "operator/x", "feat/thing", merged=True,
                        closed_at="2020-06-01T00:00:00Z")],
                   [_pr("closed", "operator/x", "feat/older", merged=True,
                        closed_at="2020-05-01T00:00:00Z")]]
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    out = capsys.readouterr().out
    assert rc == om.EXIT_ORPHANS
    assert "feat/thing orphan" in out
    assert not [u for _, u in fake.calls if re.search(r"/pulls/\d+$", u)]


def test_an_open_pull_request_on_the_second_index_page_covers_its_branch(
        om, monkeypatch, tmp_path, capsys):
    """The 2026-09-07 defect, for the read that replaced `/pulls`: one page
    taken for the set reads an open pull request as no pull request."""
    fake = Fake()
    fx = _one_branch(fake)
    fx["pulls"] = [[_pr("closed", "operator/x", "feat/earlier", merged=True,
                        closed_at="2020-06-01T00:00:00Z")],
                   [_pr("open", "operator/x", "feat/thing")]]
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    out = capsys.readouterr().out
    assert rc == om.EXIT_OK
    assert "feat/thing" not in out
    index_reads = [u for _, u in fake.calls if "/issues?" in u]
    assert len(index_reads) == 3, "two pages and the confirming empty one"


def test_a_pull_request_listed_on_two_pages_is_fetched_once(om, monkeypatch, tmp_path):
    """The index is newest first: a pull request opened during the walk
    pushes every older one a place later, so one can end a page and start
    the next."""
    fake = Fake()
    fx = _one_branch(fake)
    pr = _pr("open", "operator/x", "feat/thing")
    pr["number"] = 7
    fx["pulls"] = [[pr], [pr]]
    _wire(om, monkeypatch, fake, tmp_path)

    assert om.main([]) == om.EXIT_OK
    assert len([u for _, u in fake.calls if u.endswith("/pulls/7")]) == 1


@pytest.mark.parametrize("status,words", [(500, "HTTP 500"), (404, "HTTP 404"),
                                          (0, "no answer")])
def test_a_pull_request_that_cannot_be_read_is_exit2_and_is_named(
        om, monkeypatch, tmp_path, capsys, status, words):
    """One pull request whose head is unknown might be the open one that
    covers a branch, so the repository is not classified — and the line says
    which pull request and what the forge answered, not only that something
    was unreadable."""
    fake = Fake()
    fx = _one_branch(fake)
    fx["pulls"] = [[_pr("open", "operator/x", "feat/thing")]]
    fx["pull_get_fail"] = {1: status}
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    cap = capsys.readouterr()
    assert rc == om.EXIT_UNKNOWN
    assert f"EXIT2 pulls: operator/x: pull request 1 unreadable ({words})" in cap.err
    assert "feat/thing" not in cap.out


@pytest.mark.parametrize("index_item", [
    {"number": 1, "state": "closed", "pull_request": {"merged": None}},
    {"number": 1, "state": "closed", "pull_request": {}},
    {"number": 1, "state": None, "pull_request": {"merged": True}},
    {"number": 1, "pull_request": {"merged": True}},
])
def test_a_pull_request_the_index_does_not_place_is_read_not_assumed(
        om, monkeypatch, tmp_path, capsys, index_item):
    """Only a pull request the index reports closed AND merged is skipped.
    Here the index is unclear and the pull request itself is open: skipping
    it on the index's word would call a covered branch an orphan."""
    fake = Fake()
    fx = _one_branch(fake)
    pr = _pr("open", "operator/x", "feat/thing")
    pr["index"] = index_item
    fx["pulls"] = [[pr]]
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    out = capsys.readouterr().out
    assert rc == om.EXIT_OK
    assert "feat/thing" not in out
    assert [u for _, u in fake.calls if u.endswith("/pulls/1")]


def test_an_index_item_that_is_not_a_pull_request_covers_nothing(
        om, monkeypatch, tmp_path, capsys):
    fake = Fake()
    fx = _one_branch(fake)
    pr = _pr("open", "operator/x", "feat/thing")
    pr["index"] = {"number": 1, "state": "open"}        # no `pull_request`: an issue
    fx["pulls"] = [[pr]]
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    out = capsys.readouterr().out
    assert rc == om.EXIT_ORPHANS
    assert "feat/thing orphan" in out
    assert not [u for _, u in fake.calls if re.search(r"/pulls/\d+$", u)]


def test_a_pull_request_with_no_number_in_the_index_is_exit2(
        om, monkeypatch, tmp_path, capsys):
    fake = Fake()
    fx = _one_branch(fake)
    pr = _pr("open", "operator/x", "feat/thing")
    pr["index"] = {"state": "open", "pull_request": {"merged": False}}
    fx["pulls"] = [[pr]]
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    cap = capsys.readouterr()
    assert rc == om.EXIT_UNKNOWN
    assert "EXIT2 pulls: operator/x:" in cap.err
    assert "feat/thing" not in cap.out


# --- a file the default branch has never had ---------------------------------------


def _new_file_branch(fake):
    """requests-intake `plans/0006-read-api` as it stood on 2026-11-17: one
    commit, one new plan file, no pull request."""
    return _one_branch(fake, path="plans/0006-read-api.md", tip_blob="blobP",
                       main_blob=None, branch="plans/0006-read-api")


def test_a_branch_that_adds_a_file_is_an_orphan_not_a_failed_read(
        om, monkeypatch, tmp_path, capsys):
    """The forge answers 404 for the history of a path no commit on `main`
    has touched. That was read as an unreadable page, so 20 branches were
    reported `path history walk failed` every day — new work that never
    landed, the thing this tool exists to name."""
    fake = Fake()
    _new_file_branch(fake)
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    cap = capsys.readouterr()
    assert rc == om.EXIT_ORPHANS
    assert ("operator/x plans/0006-read-api orphan c1 "
            "documents=plans/0006-read-api.md") in cap.out
    assert "EXIT2" not in cap.err


def test_a_404_for_a_path_history_is_not_believed_once_the_repository_stops_answering(
        om, monkeypatch, tmp_path, capsys):
    """A repository the token can no longer read answers 404 for everything,
    the history of a path included. That 404 must not read as "main never had
    this file": the branch would be paged as an orphan on the strength of a
    lost permission. The same branch read back WITHOUT the path is what tells
    the two apart (200 against 404, measured 2026-11-18)."""
    probe = Fake()
    _new_file_branch(probe)
    _wire(om, monkeypatch, probe, tmp_path)
    om.main(["--dry-run"])
    capsys.readouterr()
    before = next(i for i, (_, u) in enumerate(probe.calls) if "path=" in u)

    fake = Fake()
    fx = _new_file_branch(fake)
    fx["gone_after"] = before       # the history read is the first to get no repository
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    cap = capsys.readouterr()
    assert rc == om.EXIT_UNKNOWN
    assert "plans/0006-read-api" not in cap.out
    assert ("EXIT2 compare: operator/x/plans/0006-read-api: main did not read back "
            "after a 404 for a touched path's history") in cap.err


def test_a_failed_path_history_read_stays_not_determinable(om, monkeypatch, tmp_path, capsys):
    fake = Fake()
    fx = _one_branch(fake)
    fx["commits_path_fail"] = {("x.py", "main")}
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    cap = capsys.readouterr()
    assert rc == om.EXIT_UNKNOWN
    assert ("EXIT2 compare: operator/x/feat/thing: a touched path's history "
            "unreadable (HTTP 500)") in cap.err
    assert "feat/thing" not in cap.out


def _main_moved_on(fake):
    """feat/thing forked at m1; main has since changed x.py twice (m2, m3)."""
    fx = _one_branch(fake)
    fx["branches"] = [[_br("main", "m3"), _br("feat/thing", "c1")]]
    newer = [_c("m3", "2020-03-01T00:00:00Z"), _c("m2", "2020-02-01T00:00:00Z")]
    fx["commits"]["main"] = [newer + [_c("m1", OLD)]]
    fx["contents"][("x.py", "m3")] = "blobM3"
    fx["contents"][("x.py", "m2")] = "blobM2"
    return fx, newer


def test_a_404_past_the_first_page_of_a_path_history_is_a_failed_read(
        om, monkeypatch, tmp_path, capsys):
    """Only the FIRST page's 404 means "no history". A path that had a first
    page has history, so a later 404 is a page that went missing."""
    fake = Fake()
    fx, newer = _main_moved_on(fake)
    fx["commits_path"][("x.py", "main")] = [[newer[0]]]
    fx["commits_path_404_page"] = {("x.py", "main"): 2}
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    cap = capsys.readouterr()
    assert rc == om.EXIT_UNKNOWN
    assert "a touched path's history unreadable (HTTP 404)" in cap.err
    assert "feat/thing" not in cap.out


def test_a_path_history_is_read_past_its_first_page(om, monkeypatch, tmp_path, capsys):
    """The branch's blob is main's blob at m2, on the SECOND page of the
    path's history. A walk that takes the first page for the set calls
    landed work an orphan."""
    fake = Fake()
    fx, newer = _main_moved_on(fake)
    fx["commits_path"][("x.py", "main")] = [[newer[0]], [newer[1]]]
    fx["contents"][("x.py", "c1")] = "blobM2"
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    out = capsys.readouterr().out
    assert rc == om.EXIT_OK
    assert "feat/thing stale" in out


# --- the path rule ---------------------------------------------------------------------


@pytest.mark.parametrize("path", [
    ".gitignore", ".forgejo/workflows/ci.yml", ".guardrails/secret-guard.log",
    "docs/.hidden/note.md", "App/Assets.xcassets/scout.imageset/scout@3x.png",
    "ios/SpeakHush/Leads/APIClient+Leads.swift", "plans/0001-foo.md",
    "pkg/__init__.py", "_layouts/default.html", "-leading-dash",
])
def test_the_path_rule_admits_the_paths_the_fleet_has(om, path):
    assert om._path_ok(path)


@pytest.mark.parametrize("path", [
    "", "/abs", "a//b", "trailing/", "..", ".", "a/../b", "a/./b", "./a",
    "notes/a b.md", "a,b", "a\nb", "a\x1b[31m", "a*b", "a?b", "a[1]", ":a",
    "café.md", "a\\b", "a" * 1025, None, 7, ["a"],
])
def test_the_path_rule_refuses_what_it_would_not_send(om, path):
    assert not om._path_ok(path)


def test_the_branch_name_rule_did_not_loosen(om):
    """A dot path is a path. A branch name still cannot start with a dot, or
    carry an `@` or a `+` — `_ref_ok` is what it was."""
    assert om._ref_ok("feat/fleet-bundle")
    for name in (".gitignore", "feat/x@2x", "a+b"):
        assert not om._ref_ok(name)


def test_a_branch_touching_a_dot_path_is_classified(om, monkeypatch, tmp_path, capsys):
    """agent-guardrails `fix/r5-layered-dotenv`, paged as `path history walk
    failed` on 56 mornings: every read for it answered 200, and the branch
    rule refused `.guardrails/secret-guard.log` before any was made."""
    fake = Fake()
    _one_branch(fake, path=".guardrails/secret-guard.log")
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    cap = capsys.readouterr()
    assert rc == om.EXIT_ORPHANS
    assert "operator/x feat/thing orphan c1" in cap.out
    assert "EXIT2" not in cap.err
    assert [u for _, u in fake.calls if "/contents/.guardrails/secret-guard.log" in u]


def test_a_dot_path_that_landed_is_stale(om, monkeypatch, tmp_path, capsys):
    fake = Fake()
    _one_branch(fake, path=".gitignore", tip_blob="blobSame", main_blob="blobSame")
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    cap = capsys.readouterr()
    assert rc == om.EXIT_OK
    assert "feat/thing stale" in cap.out


def test_a_path_outside_the_rule_is_never_sent_and_the_branch_is_not_determinable(
        om, monkeypatch, tmp_path, capsys):
    """Plan 0020's boundary is kept: a path this tool will not send is not
    sent, and the branch is not guessed at. The line says that this is why."""
    fake = Fake()
    _one_branch(fake, path="notes/a b.md")
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    cap = capsys.readouterr()
    assert rc == om.EXIT_UNKNOWN
    assert ("EXIT2 compare: operator/x/feat/thing: a touched path is outside "
            "the path rule (not sent)") in cap.err
    assert "feat/thing" not in cap.out
    assert not [u for _, u in fake.calls if "notes" in u]


# --- the walk reads only what it needs ---------------------------------------------------


def test_history_is_asked_for_without_stats_signatures_or_file_lists(
        om, monkeypatch, tmp_path):
    """One 50-commit page of eunomia's `main` took 11.5 s with the forge's
    three optional parts and 0.8 s without. Every history read leaves them
    out; the one read that needs a file list asks for one commit's."""
    fake = Fake()
    _one_branch(fake)
    _wire(om, monkeypatch, fake, tmp_path)
    om.main([])

    reads = _commit_reads(fake)
    with_files = [u for u in reads if "files=true" in u]
    lean = [u for u in reads if u not in with_files]
    assert lean and all(
        "stat=false" in u and "verification=false" in u and "files=false" in u
        for u in lean)
    assert len(with_files) == 1
    assert all(part in with_files[0] for part in
               ("sha=c1", "limit=1", "stat=false", "verification=false"))


def test_the_default_branch_history_is_read_once_for_every_branch(
        om, monkeypatch, tmp_path, capsys):
    """It used to be walked again for each branch. eunomia has 233."""
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1")] + [_br(f"feat/{i}", f"c{i}") for i in range(3)]]
    fx["commits"]["main"] = [[_c("m1", OLD)]]
    for i in range(3):
        fx["commits"][f"feat/{i}"] = [[
            _c(f"c{i}", OLD2, files=[{"filename": "x.py", "status": "modified"}]),
            _c("m1", OLD, files=[]),
        ]]
        fx["contents"][("x.py", f"c{i}")] = f"blob{i}"
    fx["commits_path"][("x.py", "main")] = [[_c("m1", OLD)]]
    fx["contents"][("x.py", "m1")] = "blobM"
    _wire(om, monkeypatch, fake, tmp_path)

    assert om.main([]) == om.EXIT_ORPHANS
    out = capsys.readouterr().out
    assert all(f"feat/{i} orphan" in out for i in range(3))
    walks_of_main = [u for u in _commit_reads(fake)
                     if "sha=main" in u and "path=" not in u and "limit=50" in u]
    assert len(walks_of_main) == 2, "its one page and the confirming empty one"


def test_a_branch_whose_tip_is_on_the_default_branch_costs_no_commit_read(
        om, monkeypatch, tmp_path, capsys):
    """A merged branch nobody deleted: its tip is a commit of main, which the
    one read of main's history already shows."""
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m2"), _br("feat/merged", "m1")]]
    fx["commits"]["main"] = [[_c("m2", "2020-02-01T00:00:00Z"), _c("m1", OLD)]]
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    out = capsys.readouterr().out
    assert rc == om.EXIT_OK
    assert "operator/x feat/merged stale m1" in out
    assert not [u for u in _commit_reads(fake) if "sha=m1" in u]
    assert not [u for _, u in fake.calls if "/contents/" in u]


def test_a_branch_is_walked_from_the_tip_the_branch_list_gave(om, monkeypatch, tmp_path):
    """The line names a tip; the walk starts from that commit, not from the
    branch's name, which can point somewhere else by the time it is read."""
    fake = Fake()
    _one_branch(fake)
    _wire(om, monkeypatch, fake, tmp_path)
    om.main([])

    reads = _commit_reads(fake)
    assert [u for u in reads if "sha=c1" in u]
    assert not [u for u in reads if "feat" in u]


def test_the_walk_stops_at_every_commit_of_the_default_branch(
        om, monkeypatch, tmp_path, capsys):
    """A branch that merged main in twice. Its own commits are x2, x1 and
    b1; everything else it contains is main's. The walk used to stop only at
    the merge-base (m2), run on through m1 into main's older history, and
    test every path main's own commits had touched."""
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m2"), _br("feat/thing", "x2")]]
    m2 = _c("m2", "2020-01-05T00:00:00Z", files=[{"filename": "late.py"}], parents=["m1"])
    m1 = _c("m1", "2020-01-03T00:00:00Z", files=[{"filename": "mid.py"}], parents=["a1"])
    a1 = _c("a1", OLD, files=[{"filename": "old.py"}], parents=[])
    fx["commits"]["main"] = [[m2, m1, a1]]
    fx["commits"]["feat/thing"] = [[
        _c("x2", "2020-01-06T00:00:00Z", files=[], parents=["x1", "m2"]),
        m2,
        _c("x1", "2020-01-04T00:00:00Z", files=[], parents=["b1", "m1"]),
        m1,
        _c("b1", "2020-01-02T00:00:00Z",
           files=[{"filename": "plans/p.md", "status": "added"}], parents=["a1"]),
        a1,
    ]]
    fx["contents"][("plans/p.md", "x2")] = "blobP"
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    out = capsys.readouterr().out
    assert rc == om.EXIT_ORPHANS
    assert "operator/x feat/thing orphan x2 documents=plans/p.md" in out
    file_reads = sorted(re.search(r"sha=(\w+)", u).group(1)
                        for u in _commit_reads(fake) if "files=true" in u)
    assert file_reads == ["b1", "x1", "x2"]
    assert not [u for _, u in fake.calls
                if "old.py" in u or "mid.py" in u or "late.py" in u]


def test_a_file_list_that_was_not_sent_is_not_read_as_touching_nothing(
        om, monkeypatch, tmp_path, capsys):
    """`files: null` is a list the forge left out; `[]` is a commit that
    changed nothing. Reading the first as the second finds no touched path
    and calls the branch stale."""
    fake = Fake()
    fx = _one_branch(fake)
    fx["files_not_sent"] = {"c1"}
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    cap = capsys.readouterr()
    assert rc == om.EXIT_UNKNOWN
    assert "EXIT2 compare: operator/x/feat/thing: a commit's file list unreadable" in cap.err
    assert "feat/thing" not in cap.out


def test_a_commit_that_changed_nothing_is_stale_not_unreadable(
        om, monkeypatch, tmp_path, capsys):
    """The other half of the test above: an empty commit (a CI re-run, say)
    sends `files: []`, there is nothing to land, and that is an answer."""
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1"), _br("feat/thing", "c1")]]
    fx["commits"]["feat/thing"] = [[_c("c1", OLD2, files=[]), _c("m1", OLD)]]
    fx["commits"]["main"] = [[_c("m1", OLD)]]
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    cap = capsys.readouterr()
    assert rc == om.EXIT_OK
    assert "feat/thing stale c1" in cap.out


def test_a_branch_walk_that_fails_is_exit2_and_not_classified(
        om, monkeypatch, tmp_path, capsys):
    fake = Fake()
    fx = _one_branch(fake)
    fx["commits_fail_sha"] = {"c1"}
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    cap = capsys.readouterr()
    assert rc == om.EXIT_UNKNOWN
    assert "EXIT2 compare: operator/x/feat/thing: commit walk failed" in cap.err
    assert "feat/thing" not in cap.out


def test_an_unreadable_default_history_is_one_trouble_for_the_repository(
        om, monkeypatch, tmp_path, capsys):
    """Nothing can be classified without it, and it is one read that failed:
    one line, naming the repository, not one per branch."""
    fake = Fake()
    fx = _one_branch(fake)
    fx["branches"][0].append(_br("feat/other", "d1"))
    fx["commits"]["feat/other"] = [[_c("d1", OLD2), _c("m1", OLD)]]
    fx["commits_fail_sha"] = {"main"}
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    cap = capsys.readouterr()
    assert rc == om.EXIT_UNKNOWN
    troubles = [l for l in cap.err.splitlines() if "EXIT2" in l]
    assert troubles == ["fleet-orphans: EXIT2 compare: operator/x: history of main unreadable"]
    assert "feat/" not in cap.out


def test_a_branch_with_no_tip_in_the_branch_list_is_not_classified(
        om, monkeypatch, tmp_path, capsys):
    """With no commit to start from there is nothing to walk. It used to be
    walked by name, found no touched path, and read as stale."""
    fake = Fake()
    fx = _one_branch(fake)
    fx["branches"] = [[_br("main", "m1"), _br("feat/thing", "")]]
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    cap = capsys.readouterr()
    assert rc == om.EXIT_UNKNOWN
    assert "EXIT2 branches: operator/x/feat/thing: no usable tip in the branch list" in cap.err
    assert "feat/thing" not in cap.out


def _two_branches_on_one_file(fake):
    """feat/a and feat/b both forked at m1 and both changed x.py; main has
    changed it once since (m2). Neither landed."""
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m2"), _br("feat/a", "a9"), _br("feat/b", "b9")]]
    m2, m1 = _c("m2", "2020-02-01T00:00:00Z"), _c("m1", OLD)
    fx["commits"]["main"] = [[m2, m1]]
    for name, tip in (("feat/a", "a9"), ("feat/b", "b9")):
        fx["commits"][name] = [[
            _c(tip, OLD2, files=[{"filename": "x.py", "status": "modified"}]),
            _c("m1", OLD, files=[]),
        ]]
        fx["contents"][("x.py", tip)] = f"blob-{tip}"
    fx["commits_path"][("x.py", "main")] = [[m2, m1]]
    fx["contents"][("x.py", "m2")] = "blobM2"
    fx["contents"][("x.py", "m1")] = "blobM1"
    return fx


def test_what_a_path_held_on_the_default_branch_is_asked_once_for_every_branch(
        om, monkeypatch, tmp_path, capsys):
    """Two branches, one file: its history on main and its blob at each of
    those commits are the same question twice."""
    fake = Fake()
    _two_branches_on_one_file(fake)
    _wire(om, monkeypatch, fake, tmp_path)

    assert om.main([]) == om.EXIT_ORPHANS
    out = capsys.readouterr().out
    assert "feat/a orphan" in out and "feat/b orphan" in out
    urls = [u for _, u in fake.calls]
    assert len([u for u in urls if "/commits?" in u and "path=x.py" in u]) == 1
    for ref in ("m2", "m1"):
        assert len([u for u in urls if u.endswith(f"/contents/x.py?ref={ref}")]) == 1


def test_a_read_that_failed_is_asked_again_for_the_next_branch(
        om, monkeypatch, tmp_path, capsys):
    """Only an answer is kept. One timeout costs the branch that met it its
    classification, not every branch after it."""
    fake = Fake()
    fx = _two_branches_on_one_file(fake)
    fx["contents_fail_once"] = {("x.py", "m2")}
    _wire(om, monkeypatch, fake, tmp_path)

    rc = om.main([])
    cap = capsys.readouterr()
    assert rc == om.EXIT_UNKNOWN
    assert ("EXIT2 compare: operator/x/feat/a: a touched path's contents "
            "unreadable (HTTP 500)") in cap.err
    assert "feat/a" not in cap.out
    assert "operator/x feat/b orphan b9" in cap.out


# --- GET-only ------------------------------------------------------------------


def test_every_request_is_a_get(om, monkeypatch, tmp_path):
    """The pre-migration `_api` seam asserted this itself, on every call
    (`Fake.__call__`'s own `assert method == "GET"`) — still true here since
    `_ForgeDouble` hardcodes "GET" into every one of the seven verbs it
    forwards. See test_every_forge_call_is_a_read_verb below for the
    verb-level half of this property that the raw HTTP method can no longer
    carry once the seam moved from `om._api` to `om._forge` (plan 0057 D4)."""
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1"), _br("feat/thing", "c1")]]
    fx["commits"]["feat/thing"] = [[
        _c("c1", OLD2, files=[{"filename": "x.py", "status": "modified"}]),
        _c("m1", OLD, files=[]),
    ]]
    fx["commits"]["main"] = [[_c("m1", OLD)]]
    fx["commits_path"][("x.py", "main")] = [[_c("m1", OLD)]]
    fx["contents"][("x.py", "c1")] = "blobB"
    fx["contents"][("x.py", "m1")] = "blobM"
    _wire(om, monkeypatch, fake, tmp_path)
    om.main([])
    assert fake.calls
    assert all(m == "GET" for m, _ in fake.calls)


def test_every_forge_call_is_a_read_verb(om, monkeypatch, tmp_path):
    """fleet-orphans holds a write-capable PAT (module docstring) but never
    exercises that scope: `_ForgeDouble` implements only the seven read verbs
    it calls, so a stray write call would `AttributeError` in this fixture
    rather than silently reach a real forge in production. This is the
    verb-level half of the GET-only property `test_every_request_is_a_get`
    checks at the wire-method level — the two used to be the same assertion
    before the seam moved from `om._api` to `om._forge` (plan 0057 D4)."""
    fake = Fake()
    fx = fake.repo("operator/x")
    fx["branches"] = [[_br("main", "m1"), _br("feat/thing", "c1")]]
    fx["commits"]["feat/thing"] = [[
        _c("c1", OLD2, files=[{"filename": "x.py", "status": "modified"}]),
        _c("m1", OLD, files=[]),
    ]]
    fx["commits"]["main"] = [[_c("m1", OLD)]]
    fx["commits_path"][("x.py", "main")] = [[_c("m1", OLD)]]
    fx["contents"][("x.py", "c1")] = "blobB"
    fx["contents"][("x.py", "m1")] = "blobM"
    _wire(om, monkeypatch, fake, tmp_path)
    om.main([])
    assert fake.forge_double.verbs_used
    assert set(fake.forge_double.verbs_used) <= _READ_VERBS


# --- plan 0091: a `respawn` whose marked PR is open resumes rather than -----
# --- rebuilds the branch -----------------------------------------------------
#
# These load `bin/fleet-watch` directly rather than `bin/fleet-orphans` — the
# feature lives in `spawn()`/`orphan_sweep`, not in this file's own tool. A
# fresh, minimal double is built here rather than reusing
# `tests/test_fleet_watch._ForgeDouble`: that class predates the `get_contents`
# read `_branch_on_origin` makes at `ref=<branch>`, and it is a fixture this
# plan's `paths:` lease does not cover.

FW_BIN = Path(__file__).resolve().parent.parent / "bin"

# Every env var `bin/fleet-watch` reads at import (mirrors
# `tests/test_fleet_watch._WATCH_ENV`) — reset before each load so one test's
# environment cannot leak into the next.
_FW_ENV = ("FLEET_WATCH_REPOS", "FLEET_WATCH_CAP", "FLEET_OPERATOR_UID",
           "FLEET_PR_PAGE_CAP", "FLEET_ORCHESTRATOR", "FLEET_NTFY_URL",
           "FLEET_IMPLEMENTER_UIDS", "FLEET_IMPLEMENTER_LOGINS",
           "FLEET_AGENT_ACCOUNTS", "FLEET_PINS", "FLEET_FORGEJO_URL",
           "FLEET_DISPATCH_IMPL", "FLEET_VERDICT_SOURCE",
           "FLEET_DIRECT_TOKEN_CMD", "FLEET_PIN_ADVANCE_PLIST",
           "FLEET_PIN_PAGE_MARGIN", "FLEET_DB", "FLEET_WORK_ROOT")

FW_PLAN = """---
id: 0009-thing
status: ready
repo: operator/sniff
zone: public
tier: 2
---
# Thing
"""


def _load_fw(fleet_dir, **env):
    os.environ["EUNOMIA_FLEET_DIR"] = str(fleet_dir)
    os.environ["EUNOMIA_SESSION"] = "watch-resume-test"
    os.environ.pop("EUNOMIA_LEDGER_HOST", None)
    for k in _FW_ENV:
        os.environ.pop(k, None)
    os.environ["FLEET_SPAWN"] = "popen"
    os.environ["FLEET_PIN_ADVANCE_PLIST"] = str(
        Path(fleet_dir) / "no-such-pin-advance.plist")
    for k, v in env.items():
        os.environ[k] = v
    loader = importlib.machinery.SourceFileLoader(
        "fleet_watch_resume", str(FW_BIN / "fleet-watch"))
    spec = importlib.util.spec_from_loader("fleet_watch_resume", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    mod.fleetjob.JOB_DIR = Path(fleet_dir) / "jobs"
    return mod


class _FwForge:
    """The five `fleetforge.Forge` verbs `bin/fleet-watch` calls, built from a
    `(method, path, body=None, token=None) -> (status, body)` dispatcher —
    the same shape `tests/test_fleet_watch._ForgeDouble` uses, kept as its own
    small class here rather than imported from that file (out of this plan's
    lease)."""

    def __init__(self, dispatch, token=None):
        self._dispatch = dispatch
        self.token = token
        self.paths = []

    def __call__(self, method, path, body=None, token=None):
        self.paths.append(path)
        return self._dispatch(method, path, body,
                              token if token is not None else self.token)

    def get_branch_protections(self, repo):
        return self("GET", f"/repos/{repo}/branch_protections")

    def list_contents(self, repo, dir, ref=None):
        q = f"?ref={ref}" if ref else ""
        return self("GET", f"/repos/{repo}/contents/{dir}{q}")

    def get_contents(self, repo, path, ref=None):
        q = f"?ref={ref}" if ref else ""
        return self("GET", f"/repos/{repo}/contents/{path}{q}")

    def get_branch(self, repo, name):
        return self("GET", f"/repos/{repo}/branches/{urllib.parse.quote(name, safe='')}")

    def list_pulls(self, repo, state="all", page=1, limit=50, sort=None):
        q = f"state={state}&limit={limit}&page={page}"
        if sort:
            q += f"&sort={sort}"
        return self("GET", f"/repos/{repo}/pulls?{q}")

    def list_pull_issues(self, repo, state="all", page=1, limit=50):
        return self("GET", f"/repos/{repo}/issues?type=pulls&state={state}"
                           f"&limit={limit}&page={page}")

    def list_issue_comments(self, repo, n, since=None, page=1, limit=50):
        path = f"/repos/{repo}/issues/{n}/comments"
        if since:
            path += f"?since={urllib.parse.quote(str(since))}"
        return self("GET", path)


def _fw_contents_file(text):
    return {"content": base64.b64encode(text.encode()).decode()}


def _fw_contents_list(names):
    return [{"name": n, "type": "file"} for n in names]


def _fw_issue_shape(pr):
    """One `pulls=` fixture row reshaped the way the issues index carries it
    (plan 0218): `merged`/`merged_at` nested under `pull_request`, `head`
    dropped."""
    rest = {k: v for k, v in pr.items() if k not in ("merged", "merged_at", "head")}
    rest["pull_request"] = {"merged": pr.get("merged"), "merged_at": pr.get("merged_at")}
    return rest


def _fw_api(plan_text=FW_PLAN, plans=("0009-thing.md",), pulls=None,
           comments=None, branch_status=200, branches=None):
    """A minimal Forgejo double for `bin/fleet-watch`.

    `branch_status` is what a `get_branch` read of the candidate branch
    answers — 200 (branch present on origin), 404 (absent), or anything else
    to model an inconclusive/unreadable forge read. `branches`, when given,
    names the only branches that answer `branch_status`; any other is a 404
    (eunomia#619: the read is by branch name, never the plan file at a ref).
    Every name asked for is recorded in `asked_branches` on the returned
    double. A contents read at `ref=main` always succeeds, matching
    `_plan_by_id`'s own expectation."""
    asked = []

    def _api(method, path, body=None, token=None):
        if "/branches/" in path:
            name = urllib.parse.unquote(path.split("/branches/", 1)[1])
            asked.append(name)
            if branches is not None and name not in branches:
                return 404, None
            return branch_status, ({"name": name} if branch_status == 200 else None)
        if path.endswith("/contents/plans?ref=main"):
            return 200, _fw_contents_list(plans)
        if "/contents/plans/" in path:
            if "ref=main" in path:
                return 200, _fw_contents_file(plan_text)
            if branch_status == 200:
                return 200, _fw_contents_file(plan_text)
            return branch_status, None
        if "/pulls?" in path:
            return 200, ((pulls or []) if "page=1" in path else [])
        if "/issues?" in path and "type=pulls" in path:
            # `_pull_pages`'s own listing since plan 0218 — the same rows as
            # `/pulls?` above, reshaped into the issues index's item shape.
            rows = [_fw_issue_shape(p) for p in (pulls or [])]
            return 200, (rows if "page=1" in path else [])
        if "/issues/" in path and "/comments" in path:
            return 200, list(comments or [])
        return 404, None
    api = _FwForge(_api)
    api.asked_branches = asked
    return api


def _wire_fw(mod, api):
    def _forge_builder(token):
        api.token = token
        return api
    mod._forge = _forge_builder
    mod._token = lambda: ("tok", "")
    # The protection verdict is its own well-tested subsystem
    # (tests/test_fleet_watch.py); stubbed straight to PROT_OK here so these
    # tests exercise only the resume-mode decision plan 0091 adds.
    mod.verdict = lambda repo: (mod.PROT_OK, "", None)
    # Likewise the human-merge dispatch check (plan 0106 D6, ADR-0019 §2) is
    # tested in tests/test_fleet_watch.py; these tests exercise resume only.
    mod.plan_merged_by_human = lambda repo, path, token: (True, "")
    # `cycle()` still runs the broker pre-flight (`broker_reachable()`) before
    # any per-repo verdict, and `_load_fw` pops FLEET_VERDICT_SOURCE so the
    # broker source is always selected. Without the double that pre-flight
    # dials the real ~/run/forgejo-broker.sock: on a host without it `cycle()`
    # scans nothing, and on a host with it a unit test calls production.
    mod._broker_get = _broker_double(mod)


def _fw_stub_orchestrator(tmp_path):
    """Records the FULL argv (not fixed positional slots, unlike
    `tests/test_fleet_watch._stub_orchestrator`) — DoD 1 is about where
    `--resume` lands in that argv, which a fixed-slot log would hide."""
    log = tmp_path / "argv.log"
    s = tmp_path / "orch-resume-stub.sh"
    s.write_text('#!/bin/sh\n[ "$1" = "--ready" ] && exit 0\n'
                 f'echo "$@" >> {log}\n')
    s.chmod(s.stat().st_mode | stat.S_IXUSR)
    return str(s), log


def _wait_lines(log, n, timeout=5.0):
    """Spawns are DETACHED (same reason as
    `tests/test_fleet_watch._wait_spawns`) — wait for a KNOWN line count
    rather than reading the log bare."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        cur = log.read_text().splitlines() if log.exists() else []
        if len(cur) >= n:
            return cur
        time.sleep(0.05)
    return log.read_text().splitlines() if log.exists() else []


def test_spawn_without_resume_produces_todays_argv(tmp_path):
    fd = tmp_path / "fleet"
    mod = _load_fw(fd, FLEET_WATCH_REPOS="operator/sniff")
    orch, log = _fw_stub_orchestrator(tmp_path)
    os.environ["FLEET_ORCHESTRATOR"] = orch
    _wire_fw(mod, _fw_api())
    sid = mod.spawn("operator/sniff", "plans/0009-thing.md", {"id": "0009-thing"})
    assert sid
    parts = _wait_lines(log, 1)[0].split()
    assert parts[0] == "operator/sniff"
    assert parts[1] == "plans/0009-thing.md"
    assert "--resume" not in parts


def test_spawn_resume_true_puts_resume_flag_second(tmp_path):
    """DoD 1: `spawn(…, resume=True)` produces an argv whose SECOND element
    (argv[1], right after the orchestrator path itself) is `--resume`."""
    fd = tmp_path / "fleet"
    mod = _load_fw(fd, FLEET_WATCH_REPOS="operator/sniff")
    orch, log = _fw_stub_orchestrator(tmp_path)
    os.environ["FLEET_ORCHESTRATOR"] = orch
    _wire_fw(mod, _fw_api())
    sid = mod.spawn("operator/sniff", "plans/0009-thing.md",
                    {"id": "0009-thing"}, resume=True)
    assert sid
    parts = _wait_lines(log, 1)[0].split()
    assert parts[0] == "--resume"
    assert parts[1] == "operator/sniff"
    assert parts[2] == "plans/0009-thing.md"


def _dead_lease(mod, fd, orch):
    """A lease `spawn()` would leave behind, backdated past the activate
    timeout — the same shape `tests/test_fleet_watch._orphaned_lease` builds,
    reproduced here since that helper lives outside this plan's lease."""
    os.environ["FLEET_ORCHESTRATOR"] = orch
    mod.spawn("operator/sniff", "plans/0009-thing.md", {"id": "0009-thing"})
    lid = [l["id"] for l in mod.lib.all_leases()][0]
    p = fd / "leases" / f"{lid}.json"
    rec = json.loads(p.read_text())
    rec["created"] = "2020-01-01T00:00:00Z"
    p.write_text(json.dumps(rec))
    return lid


def _fresh_respawn_comments():
    return [{"user": {"id": 3}, "body": "respawn",
             "created_at": "2030-01-01T00:00:00Z"}]


def test_branch_on_origin_reads_the_branch_by_name_not_the_plan_file(tmp_path):
    """eunomia#619: a plan renumbered on `main` (its file is not on the
    branch under the same name) whose branch exists still reads True, and the
    forge is asked for exactly the branch named; any other name is a 404."""
    mod = _load_fw(tmp_path / "fleet")
    api = _fw_api(plans=("0099-renumbered.md",), branches={"feat/0009-thing"})
    _wire_fw(mod, api)
    path = "plans/0009-thing.md"          # no longer on main
    assert mod._branch_on_origin("operator/sniff", path, "feat/0009-thing", "t") is True
    assert mod._branch_on_origin("operator/sniff", path, "feat/other", "t") is False
    assert api.asked_branches == ["feat/0009-thing", "feat/other"]
    assert not any("/contents/" in p for p in api.paths)


def test_orphan_sweep_resumes_when_the_open_marked_prs_branch_is_on_origin(
        tmp_path):
    """DoD 2: a fresh owner `respawn`, a dead lease, and a marked PR stubbed
    open with its branch on origin — `orphan_sweep` calls `spawn` with
    `resume=True`."""
    fd = tmp_path / "fleet"
    mod = _load_fw(fd, FLEET_WATCH_REPOS="operator/sniff", FLEET_OPERATOR_UID="3")
    orch, _log = _fw_stub_orchestrator(tmp_path)
    pulls = [{"user": {"login": "implbot"}, "state": "open", "number": 7,
              "body": "Plan: 0009-thing"}]
    _wire_fw(mod, _fw_api(pulls=pulls, comments=_fresh_respawn_comments(),
                         branch_status=200))
    _dead_lease(mod, fd, orch)
    mod.notify = lambda t, b: None
    calls = []

    def fake_spawn(repo, path, fm, dry_run=False, resume=False):
        calls.append(resume)
        return "fake-successor"
    mod.spawn = fake_spawn
    assert mod.cycle() == 1
    assert calls == [True]


def test_orphan_sweep_does_not_resume_when_the_branch_is_absent(tmp_path):
    """DoD 3 (first half): the same case with the branch confirmed absent
    from origin calls `spawn` with `resume=False`."""
    fd = tmp_path / "fleet"
    mod = _load_fw(fd, FLEET_WATCH_REPOS="operator/sniff", FLEET_OPERATOR_UID="3")
    orch, _log = _fw_stub_orchestrator(tmp_path)
    pulls = [{"user": {"login": "implbot"}, "state": "open", "number": 7,
              "body": "Plan: 0009-thing"}]
    _wire_fw(mod, _fw_api(pulls=pulls, comments=_fresh_respawn_comments(),
                         branch_status=404))
    _dead_lease(mod, fd, orch)
    mod.notify = lambda t, b: None
    calls = []

    def fake_spawn(repo, path, fm, dry_run=False, resume=False):
        calls.append(resume)
        return "fake-successor"
    mod.spawn = fake_spawn
    assert mod.cycle() == 1
    assert calls == [False]


def test_orphan_sweep_never_spawns_when_the_branch_read_is_unreadable(
        tmp_path):
    """DoD 3 (second half): a forge read that answers neither 200 nor 404 for
    the branch check must not spawn a guess either way — `spawn` is not
    called at all, and the plan is left for a later cycle."""
    fd = tmp_path / "fleet"
    mod = _load_fw(fd, FLEET_WATCH_REPOS="operator/sniff", FLEET_OPERATOR_UID="3")
    orch, _log = _fw_stub_orchestrator(tmp_path)
    pulls = [{"user": {"login": "implbot"}, "state": "open", "number": 7,
              "body": "Plan: 0009-thing"}]
    api = _fw_api(pulls=pulls, comments=_fresh_respawn_comments(),
                  branch_status=500)
    _wire_fw(mod, api)
    _dead_lease(mod, fd, orch)
    mod.notify = lambda t, b: None
    calls = []

    def fake_spawn(repo, path, fm, dry_run=False, resume=False):
        calls.append(resume)
        return "fake-successor"
    mod.spawn = fake_spawn
    assert mod.cycle() == 0
    assert calls == []
    # "Nothing spawned" also holds when `cycle()` bails before the sweep (a
    # failed broker pre-flight, say), so prove the sweep reached the branch
    # read and got the 500 it is meant to refuse to guess on.
    assert any("/branches/" in p for p in api.paths), api.paths


def test_primary_dispatch_never_passes_resume_true(tmp_path):
    """DoD 4: the primary dispatch loop — a plan with no marked PR and no
    prior lease at all — never passes `resume=True` (it has no branch to
    adopt in the first place; D3)."""
    fd = tmp_path / "fleet"
    mod = _load_fw(fd, FLEET_WATCH_REPOS="operator/sniff")
    orch, _log = _fw_stub_orchestrator(tmp_path)
    os.environ["FLEET_ORCHESTRATOR"] = orch
    _wire_fw(mod, _fw_api(pulls=[], branch_status=404))   # no branch on origin
    calls = []

    def fake_spawn(repo, path, fm, dry_run=False, resume=False):
        calls.append(resume)
        return "fake-sid"
    mod.spawn = fake_spawn
    assert mod.cycle() == 1
    assert calls == [False]
