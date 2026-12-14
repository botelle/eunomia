"""Plan 0275 Part A: a plan whose `feat/<slug>` is already on origin is never
dispatched onto fresh (eunomia#719). It is reported `branch-on-origin`, paged
once per episode, and cleared only when the branch is gone."""
import json

import test_fleet_watch as tw
from test_plan_dependencies import _api_factory_multi

REPO = "operator/sniff"
P = "0200-p"
Q = "0100-q"
BRANCH = f"feat/{P}"


def _plan(pid, paths=(), status="ready", depends_on=()):
    lines = "\n".join(f'  - "{p}"' for p in paths) or "  []"
    paths_yaml = f"paths:\n{lines}\n" if paths else "paths: []\n"
    dep = "".join(f'  - "{d}"\n' for d in depends_on)
    deps_yaml = f"depends_on:\n{dep}" if dep else "depends_on: []\n"
    return (f"---\nid: {pid}\nstatus: {status}\nrepo: {REPO}\nzone: public\n"
            f"tier: 2\n{paths_yaml}{deps_yaml}---\n# {pid}\n")


def _pr(n, pid, state="open"):
    return {"number": n, "state": state, "merged": state == "merged",
            "user": {"id": 0, "login": "implbot"},
            "body": f"body\n\nPlan: {pid}\n"}


class World:
    """One watcher over one repository. `plans`, `pulls`, `branches` and
    `branch_status` are read live by the forge double, so a test changes the
    world between cycles by assigning to them."""

    def __init__(self, tmp_path, plans, pulls=(), branches=(), comments=()):
        self.plans = dict(plans)
        self.pulls = list(pulls)
        self.branches = set(branches)
        self.comments = list(comments)
        self.branch_status = None     # a non-None status answers every branch read
        self.asked = []
        self.notes = []
        self.fd = tmp_path / "fleet"
        orch, self.log = tw._stub_orchestrator(tmp_path)
        self.mod = tw._load(self.fd, FLEET_WATCH_REPOS=REPO, FLEET_WATCH_CAP="5",
                            FLEET_OPERATOR_UID="3")
        texts = _Texts(self)
        base = _api_factory_multi(plan_texts=texts, pulls=self.pulls,
                                  comments=self.comments)

        def api(method, path, body=None, token=None):
            if "/branches/" in path and "/branch_protections" not in path:
                name = path.split("/branches/", 1)[1]
                self.asked.append(name)
                if self.branch_status is not None:
                    return self.branch_status, None
                return (200, {"name": name}) if name in self.branches else (404, None)
            return base(method, path, body, token)
        tw._wire(self.mod, api, orch)
        self.mod.notify = lambda t, b, *a, **k: (self.notes.append((t, b)), True)[1]

    def cycle(self):
        return self.mod.cycle()

    def events(self):
        return [e["detail"] for e in tw._events(self.fd, "plan-blocked")
                if e["detail"]["plan"] == P]

    def pages(self):
        return [b for t, b in self.notes if t == "Plan blocked" and P in b]

    def entry(self):
        data = json.loads((self.fd / "blocked.json").read_text())
        (e,) = [b for b in data["blocked"] if b["plan"] == P]
        return e

    def spawns(self):
        return tw._spawns(self.log)


class _Texts(dict):
    """`plan_texts` for `_api_factory_multi`, rebuilt from `world.plans` on each
    read so a status change between cycles is seen."""

    def __init__(self, world):
        super().__init__()
        self.world = world

    def _build(self):
        return {f"{pid}.md": _plan(pid, **kw) for pid, kw in self.world.plans.items()}

    def __bool__(self):
        return True

    def keys(self):
        return self._build().keys()

    def __contains__(self, k):
        return k in self._build()

    def __getitem__(self, k):
        return self._build()[k]


def test_branch_on_origin_is_reported_and_paged_once_and_not_spawned(tmp_path):
    w = World(tmp_path, {P: {}}, branches={BRANCH})
    assert w.cycle() == 0
    assert w.cycle() == 0
    assert w.spawns() == []
    (ev,) = w.events()
    assert ev["dependency"] == BRANCH and ev["reason"] == "branch-on-origin"
    # the lease-less routes, and `respawn` named only as not working
    assert "another name" in ev["detail"] and "abandoned" in ev["detail"]
    assert "`respawn` does not work" in ev["detail"]
    (page,) = w.pages()
    assert "another name" in page
    assert w.entry()["reason"] == "branch-on-origin"


def test_an_open_marked_pr_on_the_branch_does_not_clear_it_or_page_again(tmp_path):
    w = World(tmp_path, {P: {}}, branches={BRANCH})
    assert w.cycle() == 0
    w.pulls.append(_pr(9, P))
    w.comments.append({"user": {"id": 3}, "body": "respawn",
                       "created_at": "2030-01-01T00:00:00Z"})
    assert w.cycle() == 0
    assert w.cycle() == 0
    assert w.spawns() == []
    assert len(w.events()) == 1 and len(w.pages()) == 1
    assert w.entry()["reason"] == "branch-on-origin"
    # with the pull request open the replayed guidance is the one that works
    # with no lease: it names the merge, close-and-`redispatch` and abandon
    # routes, not the "no pull request" / "dispatches fresh" ones
    d = w.entry()["detail"]
    assert "is open on it" in d and "redispatch" in d and "abandoned" in d
    assert "no pull request carries" not in d and "dispatches fresh" not in d


def test_an_unreadable_branch_read_spawns_nothing_and_pages_nothing(tmp_path):
    w = World(tmp_path, {P: {}})
    w.branch_status = 500
    assert w.cycle() == 0
    assert w.spawns() == []
    assert w.events() == [] and w.pages() == []


def test_with_the_branch_absent_it_dispatches_and_the_entry_is_cleared(tmp_path):
    w = World(tmp_path, {P: {}}, branches={BRANCH})
    assert w.cycle() == 0 and len(w.events()) == 1
    w.branches.clear()
    assert w.cycle() == 1
    assert len(tw._wait_spawns(w.log, 1)) == 1
    assert not w.mod._blocked_state_file(REPO, P).exists()


def test_an_overlap_page_is_followed_by_a_branch_page_when_the_overlap_clears(tmp_path):
    w = World(tmp_path, {P: dict(paths=["bin/x"]),
                         Q: dict(paths=["bin/x"], status="done")},
              pulls=[_pr(7, Q)])
    assert w.cycle() == 0
    (ev,) = w.events()
    assert ev["reason"] == "overlap"
    assert len(w.pages()) == 1
    w.pulls.clear()                      # the overlap clears ...
    w.branches.add(BRANCH)               # ... with the branch on origin
    assert w.cycle() == 0
    assert [e["reason"] for e in w.events()] == ["overlap", "branch-on-origin"]
    pages = w.pages()
    assert len(pages) == 2 and "another name" in pages[1]


def test_a_dependency_page_is_followed_by_a_branch_page_when_the_dependency_clears(tmp_path):
    dep = "0050-dep"
    w = World(tmp_path, {P: dict(depends_on=[dep]), dep: dict(status="ready")})
    w.branches.add(BRANCH)
    assert w.cycle() in (0, 1)           # the dependency dispatches; P is held on it
    assert [e["reason"] for e in w.events()][0] != "branch-on-origin"
    w.plans[dep] = dict(status="done")
    assert w.cycle() == 0
    assert w.events()[-1]["reason"] == "branch-on-origin"
    assert "another name" in w.pages()[-1]


def test_the_state_stays_branch_on_origin_through_an_overlapping_lease_and_a_pr(tmp_path):
    w = World(tmp_path, {P: dict(paths=["bin/x"]), Q: dict(paths=["bin/x"])},
              branches={BRANCH})
    assert w.cycle() == 1                # Q dispatches and takes its lease
    assert len(tw._wait_spawns(w.log, 1)) == 1
    assert w.entry()["reason"] == "branch-on-origin"
    w.pulls.append(_pr(9, P))            # a implbot-authored marked PR opens
    for _ in range(2):
        assert w.cycle() == 0
        assert w.entry()["reason"] == "branch-on-origin"
    assert [e["reason"] for e in w.events()] == ["branch-on-origin"]
