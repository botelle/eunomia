#!/usr/bin/env python3
"""Plan 0311: an undelivered secret-shape page is sent again on later runs, and
re-sends never delay a run's fresh scan by more than 15 s."""
import importlib.machinery
import importlib.util
import json
import random
import string
from pathlib import Path

BIN = Path(__file__).resolve().parent.parent / "bin"


def _tok(seed):
    r = random.Random(seed)
    return "ghp_" + "".join(r.choice(string.ascii_letters + string.digits) for _ in range(30))


def _rec(text):
    return json.dumps({"type": "user", "message": {"content": [
        {"type": "tool_result", "content": text}]}})


class Env:
    def __init__(self, tmp_path, monkeypatch):
        loader = importlib.machinery.SourceFileLoader("lw311", str(BIN / "fleet-leak-watch"))
        self.mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("lw311", loader))
        loader.exec_module(self.mod)
        self.projects = tmp_path / "projects" / "-Users-x"
        self.projects.mkdir(parents=True)
        self.fleet = tmp_path / "fleet"
        self.fleet.mkdir()
        self.guard = tmp_path / "guard.log"
        monkeypatch.setattr(self.mod, "PROJECTS", tmp_path / "projects")
        monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(self.fleet))
        monkeypatch.setenv("FLEET_REVIEWER_TRANSCRIPTS", str(tmp_path / "none"))
        monkeypatch.setenv("FLEET_REVIEWER_GUARD_LOG", str(self.guard))
        monkeypatch.setenv("FLEET_ANGELIA_URL", "http://angelia.invalid")
        self.now = 0.0
        self.sent = []          # (title, msg, record_body, fake time at send start)
        self.rows = []
        self.ok = True
        self.step = 5.0
        monkeypatch.setattr(self.mod, "_clock", lambda: self.now)
        monkeypatch.setattr(self.mod, "_notify", self._notify)
        monkeypatch.setattr(self.mod, "_record_page", lambda *a, **k: self.rows.append(a))

    def _notify(self, title, msg, body):
        self.sent.append((title, msg, body, self.now))
        self.now += self.step
        return self.ok

    def secret_pages(self):
        return [s for s in self.sent if s[0] == self.mod.TITLE]

    def write(self, name, *texts, mode="w"):
        with (self.projects / name).open(mode) as fh:
            fh.write("".join(_rec(t) + "\n" for t in texts))

    def state_text(self):
        return (self.fleet / "leak-watch.state.json").read_text()

    def run(self, *args):
        return self.mod.main(list(args))


def test_retry_with_no_new_bytes(tmp_path, monkeypatch):
    e = Env(tmp_path, monkeypatch)
    tok = _tok(1)
    e.write("a.jsonl", f"x {tok}")
    e.ok = False
    e.run()
    first = e.secret_pages()
    assert len(first) == 1
    e.sent.clear()
    e.ok = True
    e.run()
    again = e.secret_pages()
    assert len(again) == 1 and again[0][1:3] == first[0][1:3]
    e.sent.clear()
    e.run()
    assert e.sent == []
    assert tok not in e.state_text()


def test_bounded_delay(tmp_path, monkeypatch):
    e = Env(tmp_path, monkeypatch)
    e.write("a.jsonl", *[f"x {_tok(i)}" for i in range(1000)])
    e.ok = False
    e.run()
    e.sent.clear()
    e.write("b.jsonl", f"new {_tok(5000)}")
    e.guard.write_text("line\n")
    e.now = 1000.0
    joins = []
    real_thread = e.mod.threading.Thread

    class Spy(real_thread):
        def join(self, timeout=None):
            joins.append(timeout)
            return super().join(timeout)

    monkeypatch.setattr(e.mod.threading, "Thread", Spy)
    e.run()
    # every wait the re-send loop makes is finite and within 15 s (stubbed
    # sends finish at once, so the end-of-run join is covered separately by
    # test_abandoned_waits_are_capped)
    assert joins and all(j is not None and j <= 15.0 for j in joins)
    kinds = [(s[0], s[3]) for s in e.sent]
    fresh = [k for k in kinds if "b.jsonl" in next(s[1] for s in e.sent if s[3] == k[1])]
    assert fresh and fresh[0][1] - 1000.0 <= 15.0
    guard = [k for k in kinds if k[0] == e.mod.GUARD_TITLE]
    assert guard and guard[0][1] - 1000.0 <= 20.0   # the fresh send itself costs 5 s


def test_no_starvation(tmp_path, monkeypatch):
    e = Env(tmp_path, monkeypatch)
    e.write("a.jsonl", *[f"x {_tok(i)}" for i in range(10)])
    e.ok = False
    e.run()
    e.ok = True
    e.sent.clear()
    for _ in range(4):
        e.run()
    msgs = [s[1] for s in e.secret_pages()]
    assert len(msgs) == 10 and len(set(msgs)) == 10


def test_waiting_value_seen_again_adds_nothing(tmp_path, monkeypatch):
    e = Env(tmp_path, monkeypatch)
    tok = _tok(7)
    e.write("a.jsonl", f"x {tok}")
    e.ok = False
    e.run()
    e.write("b.jsonl", f"again {tok}")
    e.sent.clear()
    e.run()
    assert len(e.secret_pages()) == 1          # the re-send only
    assert len(json.loads(e.state_text())["pending"]) == 1
    e.ok = True
    e.run()
    e.sent.clear()
    e.write("c.jsonl", f"third {tok}")
    e.run()
    assert e.sent == []


def test_nothing_secret_kept(tmp_path, monkeypatch):
    e = Env(tmp_path, monkeypatch)
    tok = _tok(9)
    e.write("a.jsonl", f"x {tok}")
    e.ok = False
    e.run()
    state = json.loads(e.state_text())
    assert tok not in e.state_text()
    assert list(state["pending"].values())[0].keys() == {"rel", "line", "rule"}
    blob = json.dumps([list(r) for r in e.rows] + [list(s) for s in e.sent])
    assert tok not in blob
    for key in state["pending"]:
        assert key.split(":")[-1] not in blob


def test_dry_run_leaves_waiting_pages_alone(tmp_path, monkeypatch):
    e = Env(tmp_path, monkeypatch)
    e.write("a.jsonl", f"x {_tok(3)}")
    e.ok = False
    e.run()
    before = e.state_text()
    e.sent.clear()
    e.ok = True
    e.run("--dry-run")
    assert e.sent == []
    assert e.state_text() == before


def test_slow_send_returns_at_the_budget_and_is_settled_later(tmp_path, monkeypatch):
    import threading
    import time as _time
    e = Env(tmp_path, monkeypatch)
    monkeypatch.setattr(e.mod, "_clock", _time.monotonic)
    monkeypatch.setattr(e.mod, "RETRY_BUDGET", 0.3)
    release = threading.Event()
    monkeypatch.setattr(e.mod, "_notify", lambda *a: release.wait(30) and True)
    pending, alerted = {"k": {"rel": "a", "line": 1, "rule": "r"}}, set()
    t0 = _time.monotonic()
    flight = e.mod._resend_pending(pending, alerted)
    assert _time.monotonic() - t0 < 2.0         # the scan is not held up
    assert flight is not None and "k" in pending and not alerted
    release.set()                               # the send finishes; it was not killed
    flight[2].join(5)
    e.mod._settle(pending, alerted, flight)
    assert "k" not in pending and alerted == {"k"}


def test_no_channel_means_no_resend(tmp_path, monkeypatch, capsys):
    e = Env(tmp_path, monkeypatch)
    e.write("a.jsonl", f"x {_tok(1)}")
    e.ok = False
    e.run()
    capsys.readouterr()
    monkeypatch.delenv("FLEET_ANGELIA_URL")
    monkeypatch.setattr(e.mod, "NTFY_URL", "")
    e.sent.clear()
    e.run()
    e.run()
    assert e.sent == []                         # no row appended per run
    assert len(json.loads(e.state_text())["pending"]) == 1


def test_summary_counts_only_delivered(tmp_path, monkeypatch, capsys):
    e = Env(tmp_path, monkeypatch)
    e.write("a.jsonl", f"x {_tok(1)}")
    e.ok = False
    e.run()
    assert "0 new alert(s)" in capsys.readouterr().out


def test_stalled_send_does_not_hold_the_run(tmp_path, monkeypatch):
    import threading
    import time as _time
    e = Env(tmp_path, monkeypatch)
    monkeypatch.setattr(e.mod, "_clock", _time.monotonic)
    monkeypatch.setattr(e.mod, "RETRY_BUDGET", 0.1)
    monkeypatch.setattr(e.mod, "SEND_WORST", 0.3)
    e.write("a.jsonl", f"x {_tok(1)}")
    e.ok = False
    e.run()
    release = threading.Event()
    monkeypatch.setattr(e.mod, "_notify", lambda *a: release.wait(30) and True)
    t0 = _time.monotonic()
    e.run()
    release.set()
    assert _time.monotonic() - t0 < 5.0
    assert len(json.loads(e.state_text())["pending"]) == 1   # still waiting


def test_failing_channel_costs_one_send_per_run_and_recovery_is_immediate(tmp_path, monkeypatch):
    e = Env(tmp_path, monkeypatch)
    e.write("a.jsonl", *[f"x {_tok(i)}" for i in range(10)])
    e.ok = False
    e.run()
    for _ in range(5):
        e.sent.clear()
        e.run()
        assert len(e.secret_pages()) == 1   # first failure ends the run's re-sends
    e.ok = True
    for _ in range(4):                      # ceil(10/3) runs, no backoff to wait out
        e.run()
    assert len(json.loads(e.state_text())["pending"]) == 0


def test_abandoned_send_is_retried_over_ntfy_alone(tmp_path, monkeypatch):
    e = Env(tmp_path, monkeypatch)
    monkeypatch.setattr(e.mod, "NTFY_URL", "http://ntfy.invalid")
    e.write("a.jsonl", f"x {_tok(7)}")
    e.ok = False
    e.run()
    key = next(iter(json.loads(e.state_text())["pending"]))
    state = json.loads(e.state_text())
    # as _settle leaves a send the process cutoff abandoned
    e.mod._settle(state["pending"], set(), (key, state["pending"][key], None, []))
    assert state["pending"][key]["stalled"] is True
    (e.fleet / "leak-watch.state.json").write_text(json.dumps(state))
    ntfy = []
    monkeypatch.setattr(e.mod, "_alert_ntfy", lambda *a: ntfy.append(a) or True)
    e.sent.clear()
    e.run()
    assert len(ntfy) == 1 and not e.secret_pages()
    assert key not in json.loads(e.state_text())["pending"]


def test_abandoned_ntfy_only_send_hands_the_page_back_to_angelia(tmp_path, monkeypatch):
    e = Env(tmp_path, monkeypatch)
    pending = {"k": {"rel": "a", "line": 1, "rule": "r"}}
    e.mod._settle(pending, set(), ("k", pending["k"], None, []))
    assert pending["k"]["stalled"] is True
    e.mod._settle(pending, set(), ("k", pending["k"], None, []))   # ntfy-only stalled too
    assert "stalled" not in pending["k"]


def test_abandoned_waits_are_capped(tmp_path, monkeypatch):
    import threading
    e = Env(tmp_path, monkeypatch)
    e.write("a.jsonl", f"x {_tok(1)}")
    e.ok = False
    e.run()
    joins = []
    release = threading.Event()
    real_thread = e.mod.threading.Thread

    class Spy(real_thread):
        def join(self, timeout=None):
            joins.append(timeout)
            return super().join(0.05)      # keep the test fast; record the ask

    monkeypatch.setattr(e.mod.threading, "Thread", Spy)
    monkeypatch.setattr(e.mod, "_notify", lambda *a: release.wait(30) and True)
    e.now = 500.0
    e.run()
    release.set()
    assert len(joins) == 2
    assert joins[0] <= e.mod.RETRY_BUDGET
    assert joins[1] is not None and joins[1] <= e.mod.SEND_WORST
