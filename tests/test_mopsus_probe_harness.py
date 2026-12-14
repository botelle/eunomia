"""A review stop's reset probe reaches a Codex, Gemini or Muse model through
that model's own subscription harness and the stopped ordinal's account
(plan 0248, ADR-0016 §3).

Before this plan `run_probe` always called `dispatch-review.py --probe-limit
--model <model>` with no harness — fine for a Claude bucket (`probe_limit()`
is the Claude path end to end), but for `gpt-6-astra` and every other
`local_cli` vendor model it ran under the REVIEWER's own Claude credential
and was refused outright once talos stopped accepting an unpinned id
(`FATAL: --model 'gpt-6-astra' is not a pinned model id`). Either way the
exit was never 0 or 75, so the probe always recorded `error` and a Codex
review that stopped on a usage limit was never retried.
"""
import importlib.machinery
import importlib.util
import json
import sqlite3
from pathlib import Path

import pytest

from test_mopsus_review_retry import (
    _seed_attempt,
    _wire,  # noqa: F401  (autouse fixture — EUNOMIA_FLEET_DIR, notify, tokens)
    BIN,
)


def _load(name, path):
    ldr = importlib.machinery.SourceFileLoader(name, str(path))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, ldr))
    ldr.exec_module(mod)
    return mod


@pytest.fixture
def mp():
    return _load("mopsus_probe_harness", BIN / "mopsus")


def _dbpath(tmp_path):
    p = tmp_path / ".fleet" / "fleet.db"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


class _Completed:
    def __init__(self, returncode):
        self.returncode = returncode
        self.stdout = self.stderr = ""


def _capture(mp, monkeypatch, returncode):
    """Patches `subprocess.run` to record the argv it was called with and
    answer with `returncode`. Returns the list argv is appended to."""
    calls = []

    def fake_run(argv, **kw):
        calls.append(argv)
        return _Completed(returncode)

    monkeypatch.setattr(mp.subprocess, "run", fake_run)
    monkeypatch.setattr(mp.orch, "review_command", lambda: ["dispatch-review.py"])
    return calls


# --------------------------------------------------------------- _probe_harness


def test_a_codex_model_resolves_its_harness(mp):
    assert mp._probe_harness("gpt-6-astra") == "codex"


def test_an_antigravity_model_resolves_its_harness(mp):
    assert mp._probe_harness("gemini-4-neon-high") == "antigravity"


def test_a_muse_model_resolves_its_harness(mp):
    assert mp._probe_harness("muse-wonder-1.0") == "muse"


def test_a_hosted_only_declarer_resolves_no_harness(mp):
    """`hosted-muse-spark-open` declares this model but spends an OpenRouter
    API key, never a subscription (`needs` is not `local_cli`)."""
    assert mp._probe_harness("meta/muse-spark-open-20261015") is None


def test_an_undeclared_model_resolves_no_harness(mp):
    assert mp._probe_harness("not-a-real-model") is None


def test_a_claude_bucket_model_resolves_no_harness(mp):
    assert mp._probe_harness("claude-fable-5-1") is None


def test_two_declarers_that_disagree_resolve_no_harness(mp, monkeypatch):
    """A model string two runners both declare, under different harnesses,
    must never pick either one by luck of iteration order."""
    codex_like = mp.orch.RUNNERS["sub-codex"]._replace(
        name="sub-fake-codex", model="shared-model-id")
    antigravity_like = mp.orch.RUNNERS["sub-antigravity"]._replace(
        name="sub-fake-antigravity", model="shared-model-id")
    fake = dict(mp.orch.RUNNERS)
    fake["sub-fake-codex"] = codex_like
    fake["sub-fake-antigravity"] = antigravity_like
    monkeypatch.setattr(mp.orch, "RUNNERS", fake)
    assert mp._probe_harness("shared-model-id") is None


# -------------------------------------------------------------------- run_probe


def test_run_probe_appends_the_harness_and_ordinal_for_a_subscription_model(
        mp, tmp_path, monkeypatch):
    db = _dbpath(tmp_path)
    calls = _capture(mp, monkeypatch, 0)
    assert mp.run_probe("gpt-6-astra", db=db, ordinal=1) == "reset"
    assert calls[-1] == ["dispatch-review.py", "--probe-limit", "--model",
                         "gpt-6-astra", "--probe-harness", "codex",
                         "--ordinal", "1"]


def test_run_probe_defaults_a_null_ordinal_to_1_for_a_subscription_model(
        mp, tmp_path, monkeypatch):
    """A `review_attempt` row with no recorded ordinal (`None`) still probes
    a named seat — the same "NULL reads as the first/`reviewer` seat"
    convention this file applies to the column elsewhere — rather than
    omitting `--ordinal` and leaning on talos's own default to agree."""
    db = _dbpath(tmp_path)
    calls = _capture(mp, monkeypatch, 0)
    assert mp.run_probe("gpt-6-astra", db=db, ordinal=None) == "reset"
    assert calls[-1] == ["dispatch-review.py", "--probe-limit", "--model",
                         "gpt-6-astra", "--probe-harness", "codex",
                         "--ordinal", "1"]


@pytest.mark.parametrize("returncode,outcome", [(0, "reset"), (75, "held"), (2, "error")])
def test_run_probe_records_the_outcome_for_a_subscription_model(
        mp, tmp_path, monkeypatch, returncode, outcome):
    db = _dbpath(tmp_path)
    _capture(mp, monkeypatch, returncode)
    assert mp.run_probe("gpt-6-astra", db=db, ordinal=1) == outcome
    con = sqlite3.connect(str(db))
    row = con.execute("SELECT model, outcome FROM review_probe").fetchone()
    con.close()
    assert row == ("gpt-6-astra", outcome)


def test_run_probe_keeps_todays_argv_for_a_claude_model_with_no_ordinal(
        mp, tmp_path, monkeypatch):
    db = _dbpath(tmp_path)
    calls = _capture(mp, monkeypatch, 0)
    mp.run_probe("claude-sonnet-5", db=db)
    assert calls[-1] == ["dispatch-review.py", "--probe-limit", "--model",
                         "claude-sonnet-5"]


def test_run_probe_keeps_todays_argv_for_a_claude_model_even_with_an_ordinal(
        mp, tmp_path, monkeypatch):
    """The ordinal is never defaulted away, but it is also never added where
    there is no harness to carry it (D2): a Claude probe stays exactly as it
    was before this plan."""
    db = _dbpath(tmp_path)
    calls = _capture(mp, monkeypatch, 0)
    mp.run_probe("claude-fable-5-1", db=db, ordinal=2)
    assert calls[-1] == ["dispatch-review.py", "--probe-limit", "--model",
                         "claude-fable-5-1"]


def test_run_probe_appends_no_harness_for_an_undeclared_model(mp, tmp_path, monkeypatch):
    db = _dbpath(tmp_path)
    calls = _capture(mp, monkeypatch, 1)
    mp.run_probe("not-a-real-model", db=db, ordinal=1)
    assert calls[-1] == ["dispatch-review.py", "--probe-limit", "--model",
                         "not-a-real-model"]


def test_run_probe_appends_no_harness_for_a_hosted_only_model(mp, tmp_path, monkeypatch):
    db = _dbpath(tmp_path)
    calls = _capture(mp, monkeypatch, 1)
    mp.run_probe("meta/muse-spark-open-20261015", db=db)
    assert calls[-1] == ["dispatch-review.py", "--probe-limit", "--model",
                         "meta/muse-spark-open-20261015"]


def test_run_probe_appends_no_harness_when_two_declarers_disagree(
        mp, tmp_path, monkeypatch):
    db = _dbpath(tmp_path)
    codex_like = mp.orch.RUNNERS["sub-codex"]._replace(
        name="sub-fake-codex", model="shared-model-id")
    antigravity_like = mp.orch.RUNNERS["sub-antigravity"]._replace(
        name="sub-fake-antigravity", model="shared-model-id")
    fake = dict(mp.orch.RUNNERS)
    fake["sub-fake-codex"] = codex_like
    fake["sub-fake-antigravity"] = antigravity_like
    monkeypatch.setattr(mp.orch, "RUNNERS", fake)
    calls = _capture(mp, monkeypatch, 1)
    mp.run_probe("shared-model-id", db=db)
    assert calls[-1] == ["dispatch-review.py", "--probe-limit", "--model",
                         "shared-model-id"]


# ------------------------------------------------------- _cmd_review_lock_run


def test_review_lock_run_threads_the_payloads_ordinal_into_run_probe(
        mp, tmp_path, monkeypatch):
    db = _dbpath(tmp_path)
    seen = {}

    def fake_run_probe(model, db=None, ordinal=None):
        seen["model"], seen["ordinal"] = model, ordinal
        return "held"

    monkeypatch.setattr(mp, "run_probe", fake_run_probe)
    payload = {"model": "gpt-6-astra", "ordinal": 2}
    fd = mp.os.open(str(tmp_path / "lockfd"), mp.os.O_CREAT | mp.os.O_RDWR)
    assert mp._cmd_review_lock_run([str(fd), json.dumps(payload), str(db)]) == 0
    assert seen == {"model": "gpt-6-astra", "ordinal": 2}


def test_a_codex_review_reset_retries_and_leaves_vendor_codex_closed(
        mp, tmp_path, monkeypatch):
    """D3 Boundary: a review-stop probe for a subscription model opens no
    `vendor:<account>` gate even on reset, because `gpt-6-astra` carries no
    Claude bucket (`fquota.model_scope`) and the payload names no `gate` —
    that gate stays the meter's alone (plan 0184)."""
    db = _dbpath(tmp_path)
    assert mp.fquota.close("vendor:codex", None, "stop", "lease-codex", db=str(db))
    monkeypatch.setattr(mp, "run_probe", lambda model, db=None, ordinal=None: "reset")
    retried = []
    monkeypatch.setattr(mp, "_attempt_retry", lambda payload, db=None: retried.append(payload))
    payload = {"model": "gpt-6-astra", "ordinal": 2, "repo": "operator/sniff", "pr": 7,
              "head": "deadbeef", "kind": "session", "plan_id": None, "lease": None,
              "limit": 2, "reason": None}
    fd = mp.os.open(str(tmp_path / "lockfd"), mp.os.O_CREAT | mp.os.O_RDWR)
    mp._cmd_review_lock_run([str(fd), json.dumps(payload), str(db)])
    assert retried == [payload]
    assert mp.fquota.gate("vendor:codex", str(db))["state"] == "closed"


# ------------------------------------------------------------- _retry_payload


def test_retry_payload_carries_the_rows_ordinal(mp, tmp_path):
    db = _dbpath(tmp_path)
    _seed_attempt(db, model="gpt-6-astra", outcome="quota", ordinal=2)
    row = mp._not_superseded_review_attempts(db, ("quota",))[0]
    payload = json.loads(mp._retry_payload(row, 2, None))
    assert payload["ordinal"] == 2
    assert payload["model"] == "gpt-6-astra"
