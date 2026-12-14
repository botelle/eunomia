"""Tests for plan 0283 — a page has a class, and only the `page` class pushes.

`bin/pagepolicy.py` classifies a title (and body) from `config/pages.conf`; the
four send functions (bin/orchestrator `notify`, bin/fleet-watch `notify`,
bin/fleet-leak-watch `_notify`, bin/fleet-orphans `_notify`) consult it before
they send. Every send here is a stubbed `urllib.request.urlopen`, so nothing
touches a network.
"""
import ast
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"


def _load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(mod)
    return mod


@pytest.fixture
def policy():
    return _load("pagepolicy_under_test", BIN / "pagepolicy.py")


# --- the class table, on titles taken from the 2026-12-05..06 window ----------

PAGE_TITLES = [
    ("Watcher blind", ""), ("Watcher cannot scan", ""),
    ("fleet-leak-watch: secret-guard failed open", ""),
    ("fleet-leak-watch: secret shape", ""), ("Ready for your merge", ""),
    ("Deploy waiting", ""), ("Plan question unanswered", ""), ("Main is red", ""),
    ("Pin stale", ""), ("Orchestrator dead", ""),
    ("mopsus: operator/eunomia 0271-secret-boundaries-hold", "reviewer returned"),
    ("mopsus: review retry limit operator/eunomia", ""),
    ("fleet digest", "findings: 3 unreviewed"),
]
DIGEST_TITLES = [
    ("fleet-stalled: unreviewed", ""), ("fleet-stalled: failed-plan", ""),
    ("fleet quota", ""), ("test lane: 0029-a-technical-plan-is-file", ""),
    ("follow-ups", ""), ("fleet-orphans: orphan", ""), ("meeting triage", ""),
    ("eunomia/meeting absent", ""), ("eunomia/plan-lint pending", ""),
    ("eunomia/deps pending", ""), ("fleet-deps refused", ""),
    ("fleet-merge cannot decide", ""), ("fleet-merge refused", ""),
    ("Pin unfetchable", ""), ("Plan blocked", ""),
    ("mopsus: operator/eunomia 0271-x", "stopped, held: vendor: fable quota"),
    ("Orchestrator stopped", "0271 held: vendor: fable quota"),
]
LOG_TITLES = [
    ("Pin advanced", ""), ("Installed files match their pin again", ""),
    ("Main is green", ""), ("fleet-families: fable moved", ""),
    ("Orchestrator stopped", "0271 exited 1"),
]


@pytest.mark.parametrize("title,body", PAGE_TITLES)
def test_page_rules(policy, title, body):
    assert policy.classify(title, body) == "page"


@pytest.mark.parametrize("title,body", DIGEST_TITLES)
def test_digest_rules(policy, title, body):
    assert policy.classify(title, body) == "digest"


@pytest.mark.parametrize("title,body", LOG_TITLES)
def test_log_rules(policy, title, body):
    assert policy.classify(title, body) == "log"


def test_an_unknown_title_is_a_page(policy):
    assert policy.classify("A pager added next month", "x") == "page"


def test_a_missing_conf_is_a_page_and_says_so(policy, tmp_path, capsys):
    policy.CONF = tmp_path / "nope.conf"
    assert policy.classify("Pin advanced", "") == "page"
    assert "pagepolicy" in capsys.readouterr().err


@pytest.mark.parametrize("line", ["class: loud title: \"x\"", "nonsense",
                                  "class: log title: x", "class: log title: \"\""])
def test_a_malformed_line_is_a_page_and_says_so(policy, tmp_path, capsys, line):
    conf = tmp_path / "pages.conf"
    conf.write_text(f'class: log title: "Pin advanced"\n{line}\n')
    policy.CONF = conf
    assert policy.classify("Pin advanced", "") == "page"
    assert capsys.readouterr().err.count("\n") == 1


def test_a_body_rule_wins_over_a_later_title_only_rule(policy, tmp_path):
    conf = tmp_path / "pages.conf"
    conf.write_text('class: digest title: "mopsus:" body: "held: vendor:"\n'
                    'class: page title: "mopsus:"\n')
    policy.CONF = conf
    assert policy.classify("mopsus: x", "held: vendor: q") == "digest"
    assert policy.classify("mopsus: x", "other") == "page"


def test_the_conf_is_read_on_every_call(policy, tmp_path):
    conf = tmp_path / "pages.conf"
    policy.CONF = conf
    conf.write_text('class: log title: "T"\n')
    assert policy.classify("T", "") == "log"
    conf.write_text('class: digest title: "T"\n')
    assert policy.classify("T", "") == "digest"


# --- the four send functions --------------------------------------------------

ENV = ("FLEET_ANGELIA_URL", "FLEET_ANGELIA_APP", "FLEET_ANGELIA_USER",
       "FLEET_ANGELIA_TOKEN_CMD", "FLEET_NTFY_URL", "FLEET_WATCH_REPOS",
       "FLEET_WATCH_CAP", "FLEET_ORCHESTRATOR")


class _Resp:
    status = 200

    def read(self):
        return b'{"sent": 1}'

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture
def wire(monkeypatch, tmp_path):
    for k in ENV:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(tmp_path / "fleet"))
    monkeypatch.setenv("EUNOMIA_SESSION", "page-policy-test")
    monkeypatch.setenv("FLEET_SPAWN", "popen")
    monkeypatch.setenv("FLEET_ANGELIA_URL", "http://angelia.invalid")
    monkeypatch.setenv("FLEET_ANGELIA_APP", "eunomia")
    monkeypatch.setenv("FLEET_ANGELIA_TOKEN_CMD", "echo tok")
    monkeypatch.setenv("FLEET_NTFY_URL", "http://ntfy.invalid/t")
    calls = []

    def urlopen(req, *a, **kw):
        calls.append(getattr(req, "full_url", str(req)))
        return _Resp()
    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    return calls


def _rows(tmp_path):
    p = tmp_path / "fleet" / "pages.jsonl"
    return [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []


def _orchestrator_send(tmp_path):
    return _load("orch_pp", BIN / "orchestrator").notify


def _watch_send(tmp_path):
    return _load("watch_pp", BIN / "fleet-watch").notify


def _leak_send(tmp_path):
    mod = _load("leak_pp", BIN / "fleet-leak-watch")
    mod.NTFY_URL = os.environ["FLEET_NTFY_URL"]
    return lambda title, body: mod._notify(title, body, body)


def _orphans_send(tmp_path):
    return _load("orphans_pp", BIN / "fleet-orphans")._notify


SENDERS = [_orchestrator_send, _watch_send, _leak_send, _orphans_send]


@pytest.mark.parametrize("make", SENDERS, ids=lambda f: f.__name__)
@pytest.mark.parametrize("title,cls", [("fleet quota", "digest"),
                                       ("Pin advanced", "log")])
def test_a_digest_or_log_page_is_recorded_not_sent(wire, tmp_path, make, title, cls):
    send = make(tmp_path)
    assert send(title, "body") is True
    assert wire == [], "no HTTP call for a digest or log page"
    (row,) = _rows(tmp_path)
    assert row["class"] == cls and row["delivered"] is False
    assert row["detail"] == cls and row["title"] == title


@pytest.mark.parametrize("make", SENDERS, ids=lambda f: f.__name__)
def test_a_page_class_page_still_sends(wire, tmp_path, make):
    send = make(tmp_path)
    assert send("Orchestrator dead", "operator/x 0001") is True
    assert wire, "a `page` is sent"
    (row,) = _rows(tmp_path)
    assert row["class"] == "page" and row["delivered"] is True


# --- no fifth sender ------------------------------------------------------------

# The functions allowed to send. `_send_angelia` is fleet-leak-watch's lazy
# loader of orchestrator.send_angelia, called only from `_notify`.
ALLOWED = {("orchestrator", "notify"), ("orchestrator", "send_angelia"),
           ("fleet-watch", "notify"), ("fleet-leak-watch", "_notify"),
           ("fleet-leak-watch", "_send_angelia"), ("fleet-orphans", "_notify")}


def _python_sources():
    for p in sorted(BIN.iterdir()):
        if not p.is_file():
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if p.suffix == ".py" or text.startswith("#!/usr/bin/env python"):
            yield p, text


def test_no_file_under_bin_sends_outside_the_four_functions():
    offenders = []
    for p, text in _python_sources():
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        mentions_ntfy = any(isinstance(n, ast.Constant) and n.value == "FLEET_NTFY_URL"
                            for n in ast.walk(tree))
        parents = {}
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node):
                parents[child] = node

        def owner(node):
            while node in parents:
                node = parents[node]
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    return node.name
            return None

        for node in ast.walk(tree):
            sends = (isinstance(node, ast.Call)
                     and ((isinstance(node.func, ast.Attribute) and node.func.attr == "send_angelia")
                          or (isinstance(node.func, ast.Name) and node.func.id == "send_angelia")))
            # A file that names FLEET_NTFY_URL and opens a URL outside the
            # allowed functions is a push channel the table does not cover.
            posts = (mentions_ntfy and isinstance(node, ast.Call)
                     and "urlopen" in ast.dump(node.func))
            if (sends or posts) and (p.name, owner(node)) not in ALLOWED:
                offenders.append(f"{p.name}:{node.lineno} in {owner(node)}")
    assert not offenders, (
        "a push that does not go through config/pages.conf: " + ", ".join(offenders))
