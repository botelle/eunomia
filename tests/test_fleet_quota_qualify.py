"""Tests for `fleet-quota qualify` (plan 0236 D3).

A subscription qualifies for Auto work only when every window it must have
is fresh and below the owner's limit, the runner's own model bucket (when it
has one) is below ITS limit, and the existing gates are open. Read-only:
these tests feed it a cached UsageBar snapshot and gate rows, and never
route on the answer.
"""
import datetime
import importlib.machinery
import importlib.util
import json
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"


def _load(name, path):
    ldr = importlib.machinery.SourceFileLoader(name, str(path))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, ldr))
    ldr.exec_module(mod)
    return mod


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(tmp_path / ".fleet"))
    monkeypatch.delenv("FLEET_DB", raising=False)
    monkeypatch.setenv("FLEET_QUOTA_LATEST", str(tmp_path / "latest.json"))
    monkeypatch.delenv("FLEET_QUOTA_ACCOUNT", raising=False)
    monkeypatch.delenv("FLEET_NTFY_URL", raising=False)
    monkeypatch.delenv("FLEET_ANGELIA_URL", raising=False)
    return tmp_path


@pytest.fixture
def fq(env):
    mod = _load("fq_qualify_t", BIN / "fleet-quota")
    calls = []
    mod.NOTIFY = lambda title, body: (calls.append(body), True)[1]
    return mod


@pytest.fixture
def fc(fq):
    return fq._config_module()


@pytest.fixture
def orch(fq):
    return fq._orchestrator()


@pytest.fixture
def db_path(env):
    return env / ".fleet" / "fleet.db"


@pytest.fixture(autouse=True)
def init_schema(fc, fq, db_path):
    db_path.parent.mkdir(parents=True, exist_ok=True)
    fc.connect().close()
    fq._connect(create=True).close()


def _ago(minutes):
    return datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=minutes)


def _ts(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _snapshot(env, accounts):
    """`accounts`: {label: {"dataAsOf"|"lastSuccessAt": dt, "quotas": {key: pct
    or (pct, resetsAt_iso)}}}."""
    data = {"accounts": {}}
    for label, spec in accounts.items():
        quotas = {}
        for key, v in spec.get("quotas", {}).items():
            pct, resets_at = v if isinstance(v, tuple) else (v, None)
            q = {"percent": pct}
            if resets_at:
                q["resetsAt"] = resets_at
            quotas[key] = q
        acct = {"quotas": quotas}
        if "dataAsOf" in spec:
            acct["dataAsOf"] = _ts(spec["dataAsOf"])
        if "lastSuccessAt" in spec:
            acct["lastSuccessAt"] = _ts(spec["lastSuccessAt"])
        data["accounts"][label] = acct
    (env / "latest.json").write_text(json.dumps(data))


def _set_sub(fc, key, subscription, value):
    con = fc.connect()
    try:
        changed, _v = fc.set_subscription_value(con, key, subscription, value, actor="cli:t")
        assert changed
    finally:
        con.close()


def _close(fq, scope, resets_at=None):
    assert fq.close(scope, resets_at, "stop", f"test:{scope}")


REPO = "operator/eunomia"


# ------------------------------------------------------------- the basic limit


def test_79_qualifies_80_does_not(env, fq):
    _snapshot(env, {"claude": {"dataAsOf": _ago(0), "quotas": {"weekly": 79}}})
    result, code = fq.qualify(REPO, "implementer", "sub-sonnet")
    assert (result["qualifies"], code) == (True, 0)
    _snapshot(env, {"claude": {"dataAsOf": _ago(0), "quotas": {"weekly": 80}}})
    result, code = fq.qualify(REPO, "implementer", "sub-sonnet")
    assert (result["qualifies"], code) == (False, fq.EX_CLOSED)


def test_a_configured_limit_of_90_moves_the_boundary(env, fq, fc):
    _set_sub(fc, "auto_use_limit_percent", "claude", "90")
    _snapshot(env, {"claude": {"dataAsOf": _ago(0), "quotas": {"weekly": 89}}})
    result, code = fq.qualify(REPO, "implementer", "sub-sonnet")
    assert (result["qualifies"], code) == (True, 0)
    _snapshot(env, {"claude": {"dataAsOf": _ago(0), "quotas": {"weekly": 90}}})
    result, code = fq.qualify(REPO, "implementer", "sub-sonnet")
    assert (result["qualifies"], code) == (False, fq.EX_CLOSED)


def test_session_and_weekly_each_disqualify_the_other(env, fq, fc):
    _set_sub(fc, "expected_windows", "codex", "session|weekly")
    _snapshot(env, {"codex": {"dataAsOf": _ago(0),
                              "quotas": {"session": 85, "weekly": 10}}})
    result, code = fq.qualify(REPO, "implementer", "sub-codex")
    assert (result["qualifies"], code) == (False, fq.EX_CLOSED)
    _snapshot(env, {"codex": {"dataAsOf": _ago(0),
                              "quotas": {"session": 10, "weekly": 85}}})
    result, code = fq.qualify(REPO, "implementer", "sub-codex")
    assert (result["qualifies"], code) == (False, fq.EX_CLOSED)


# ------------------------------------------------------------- expected windows


def test_weekly_fresh_session_stale_is_unknown(env, fq, fc):
    _set_sub(fc, "expected_windows", "codex", "session|weekly")
    _snapshot(env, {"codex": {"dataAsOf": _ago(0), "quotas": {"weekly": 10}}})
    result, code = fq.qualify(REPO, "implementer", "sub-codex")
    assert (result["qualifies"], code) == (False, fq.EX_CLOSED)
    assert result["windows"]["session"]["state"] == "unknown"


def test_claude_with_no_session_qualifies_only_when_expected_windows_is_weekly(env, fq, fc):
    _snapshot(env, {"claude": {"dataAsOf": _ago(0), "quotas": {"weekly": 10}}})
    result, code = fq.qualify(REPO, "implementer", "sub-sonnet")
    assert (result["qualifies"], code) == (True, 0)
    _set_sub(fc, "expected_windows", "claude", "session|weekly")
    result, code = fq.qualify(REPO, "implementer", "sub-sonnet")
    assert (result["qualifies"], code) == (False, fq.EX_CLOSED)


def test_an_account_that_reports_no_windows_does_not_qualify(env, fq):
    _snapshot(env, {"claude": {"dataAsOf": _ago(0), "quotas": {}}})
    result, code = fq.qualify(REPO, "implementer", "sub-sonnet")
    assert (result["qualifies"], code) == (False, fq.EX_CLOSED)


def test_an_unexpected_reported_window_at_or_above_the_limit_disqualifies(env, fq):
    _snapshot(env, {"claude": {"dataAsOf": _ago(0),
                               "quotas": {"weekly": 10, "mystery": 95}}})
    result, code = fq.qualify(REPO, "implementer", "sub-sonnet")
    assert (result["qualifies"], code) == (False, fq.EX_CLOSED)
    assert "mystery" in result["inventory_gap"]


def test_every_unexpected_reported_window_is_logged_even_below_the_limit(env, fq):
    _snapshot(env, {"claude": {"dataAsOf": _ago(0),
                               "quotas": {"weekly": 10, "mystery": 5}}})
    result, code = fq.qualify(REPO, "implementer", "sub-sonnet")
    assert (result["qualifies"], code) == (True, 0)
    assert "mystery" in result["inventory_gap"]
    assert result["windows"]["mystery"]["state"] == "below"


# ------------------------------------------------------------- model buckets


def test_a_fable_runner_is_held_by_its_own_bucket(env, fq):
    _snapshot(env, {"claude": {"dataAsOf": _ago(0),
                               "quotas": {"weekly": 10, "fable": 100}}})
    result, code = fq.qualify(REPO, "implementer", "sub-fable")
    assert (result["qualifies"], code) == (False, fq.EX_CLOSED)
    assert result["windows"]["fable"]["state"] == "at_or_above"


def test_fable_at_100_never_holds_sub_opus_5_5(env, fq):
    _snapshot(env, {"claude": {"dataAsOf": _ago(0),
                               "quotas": {"weekly": 10, "fable": 100}}})
    result, code = fq.qualify(REPO, "code_reviewer", "sub-opus-5-5")
    assert (result["qualifies"], code) == (True, 0)
    assert "fable" not in result["windows"]


def test_default_expected_windows_per_account(fc):
    assert fc.parse_expected_windows(
        fc._subscription_default("expected_windows", "claude")) == ["weekly"]
    assert fc.parse_expected_windows(
        fc._subscription_default("expected_windows", "gemini")) == ["session", "weekly"]


@pytest.mark.parametrize("bad", ["fable", "argon-weekly"])
def test_setting_expected_windows_to_a_model_bucket_is_refused(fc, bad):
    con = fc.connect()
    try:
        with pytest.raises(ValueError):
            fc.set_subscription_value(con, "expected_windows", "claude", bad, actor="cli:t")
    finally:
        con.close()


def test_model_use_limit_percent_fable_50_on_claude(env, fq, fc):
    _set_sub(fc, "model_use_limit_percent", "claude", "fable=50")
    _snapshot(env, {"claude": {"dataAsOf": _ago(0),
                               "quotas": {"weekly": 10, "fable": 49}}})
    result, code = fq.qualify(REPO, "implementer", "sub-fable")
    assert (result["qualifies"], code) == (True, 0)
    assert result["windows"]["fable"]["limit"] == 50
    assert result["windows"]["weekly"]["limit"] == 80

    _snapshot(env, {"claude": {"dataAsOf": _ago(0),
                               "quotas": {"weekly": 10, "fable": 50}}})
    result, code = fq.qualify(REPO, "implementer", "sub-fable")
    assert (result["qualifies"], code) == (False, fq.EX_CLOSED)

    _snapshot(env, {"claude": {"dataAsOf": _ago(0),
                               "quotas": {"weekly": 10, "fable": 99}}})
    result, code = fq.qualify(REPO, "code_reviewer", "sub-opus-5-5")
    assert (result["qualifies"], code) == (True, 0)

    # the subscription's own limit (weekly, 80) still applies regardless
    _snapshot(env, {"claude": {"dataAsOf": _ago(0),
                               "quotas": {"weekly": 80, "fable": 10}}})
    result, code = fq.qualify(REPO, "implementer", "sub-fable")
    assert (result["qualifies"], code) == (False, fq.EX_CLOSED)


def test_fable_default_limit_with_no_override_is_80(env, fq):
    _snapshot(env, {"claude": {"dataAsOf": _ago(0),
                               "quotas": {"weekly": 10, "fable": 79}}})
    result, code = fq.qualify(REPO, "implementer", "sub-fable")
    assert (result["qualifies"], code) == (True, 0)
    _snapshot(env, {"claude": {"dataAsOf": _ago(0),
                               "quotas": {"weekly": 10, "fable": 80}}})
    result, code = fq.qualify(REPO, "implementer", "sub-fable")
    assert (result["qualifies"], code) == (False, fq.EX_CLOSED)


def test_argon_weekly_60_on_gemini(env, fq, fc):
    _set_sub(fc, "model_use_limit_percent", "gemini", "argon-weekly=60")
    _snapshot(env, {"gemini": {"dataAsOf": _ago(0),
                               "quotas": {"session": 10, "weekly": 10, "argon-weekly": 60}}})
    # no seat runs argon since antigravity 1.5.20 (2026-11-30): its own
    # limit at 60 holds neither Gemini seat
    for runner in ("sub-antigravity", "sub-antigravity-flash"):
        result, code = fq.qualify(REPO, "implementer", runner)
        assert (result["qualifies"], code) == (True, 0)


def test_gemini_3p_and_argon_at_100_hold_no_gemini_seat(env, fq):
    _snapshot(env, {"gemini": {"dataAsOf": _ago(0),
                               "quotas": {"session": 10, "weekly": 10,
                                         "argon-weekly": 100, "3p-weekly": 100,
                                         "3p-5h": 100}}})
    result, code = fq.qualify(REPO, "implementer", "sub-antigravity-flash")
    assert (result["qualifies"], code) == (True, 0)
    assert result["inventory_gap"] == []
    result, code = fq.qualify(REPO, "implementer", "sub-antigravity")
    assert (result["qualifies"], code) == (True, 0)


# ------------------------------------------------------------- gates


def test_a_closed_vendor_codex_gate_disqualifies_codex(env, fq):
    _close(fq, "vendor:codex")
    _snapshot(env, {"codex": {"dataAsOf": _ago(0),
                              "quotas": {"session": 1, "weekly": 1}}})
    result, code = fq.qualify(REPO, "implementer", "sub-codex")
    assert (result["qualifies"], code) == (False, fq.EX_CLOSED)
    assert "vendor:codex" in result["reason"]


def test_a_closed_claude_credential_holds_claude_only(env, fq):
    """`credential` is the Claude account's token (docs/quota-gate.md D6):
    it holds a claude-spending seat and never a vendor one."""
    _close(fq, "credential")
    _snapshot(env, {
        "claude": {"dataAsOf": _ago(0), "quotas": {"weekly": 10}},
        "codex": {"dataAsOf": _ago(0), "quotas": {"session": 1, "weekly": 1}},
        "gemini": {"dataAsOf": _ago(0),
                   "quotas": {"session": 1, "weekly": 1, "argon-weekly": 1}},
        "muse": {"dataAsOf": _ago(0), "quotas": {"session": 1, "weekly": 1}},
    })
    result, code = fq.qualify(REPO, "implementer", "sub-sonnet")
    assert (result["qualifies"], code) == (False, fq.EX_CLOSED)
    assert "credential" in result["reason"]
    for runner in ("sub-codex", "sub-antigravity", "sub-muse"):
        result, code = fq.qualify(REPO, "implementer", runner)
        assert (result["qualifies"], code) == (True, 0)


def test_a_gate_scope_with_no_row_counts_as_open(env, fq):
    _snapshot(env, {"claude": {"dataAsOf": _ago(0), "quotas": {"weekly": 10}}})
    result, code = fq.qualify(REPO, "implementer", "sub-sonnet")
    assert (result["qualifies"], code) == (True, 0)


def test_fleet_db_unreadable_cannot_judge_never_open(env, fq, db_path):
    db_path.unlink()
    _snapshot(env, {"claude": {"dataAsOf": _ago(0), "quotas": {"weekly": 10}}})
    result, code = fq.qualify(REPO, "implementer", "sub-sonnet")
    assert (result["qualifies"], code) == (False, fq.EX_UNKNOWN)


# ------------------------------------------------------------- per-use/local


@pytest.mark.parametrize("name", ["hosted-glm-5.3", "hosted-muse-spark-open", "local-qwen"])
def test_per_use_and_local_runners_qualify_without_any_meter(env, fq, name):
    result, code = fq.qualify(REPO, "implementer", name)
    assert result == {"qualifies": True, "billing": "per-use", "next_reset": None}
    assert code == 0


# ------------------------------------------------------------- venture / unknown


def test_venture_implementer_is_unmetered_reviewer_is_claude(env, fq, orch, monkeypatch):
    monkeypatch.setattr(orch, "principal_of",
                        lambda repo, path=None: "someventure" if repo == "the/venture" else "operator")
    result, code = fq.qualify("the/venture", "implementer", "sub-sonnet")
    assert (result["qualifies"], code) == (False, fq.EX_CLOSED)
    assert result["reason"] == "unmetered subscription"

    _snapshot(env, {"claude": {"dataAsOf": _ago(0), "quotas": {"weekly": 10}}})
    result, code = fq.qualify("the/venture", "code_reviewer", "sub-sonnet")
    assert (result["qualifies"], code) == (True, 0)


def test_unknown_runner_cannot_be_judged(fq):
    result, code = fq.qualify(REPO, "implementer", "not-a-runner")
    assert code == fq.EX_UNKNOWN


def test_seat_unknown_cannot_be_judged(fq, orch, monkeypatch):
    fake = orch.Runner("fake-unknown", (), False, "oauth_token", (), "", "mystery",
                       model="claude-mystery-1")
    monkeypatch.setitem(orch.RUNNERS, "fake-unknown", fake)
    result, code = fq.qualify(REPO, "implementer", "fake-unknown")
    assert code == fq.EX_UNKNOWN
    assert result["reason"] == "seat unknown"


# ------------------------------------------------------------- freshness


def test_last_success_at_is_used_when_data_as_of_is_absent(env, fq):
    _snapshot(env, {"claude": {"lastSuccessAt": _ago(0), "quotas": {"weekly": 10}}})
    result, code = fq.qualify(REPO, "implementer", "sub-sonnet")
    assert (result["qualifies"], code) == (True, 0)


def test_with_neither_timestamp_every_window_is_unknown(env, fq):
    _snapshot(env, {"claude": {"quotas": {"weekly": 10}}})
    result, code = fq.qualify(REPO, "implementer", "sub-sonnet")
    assert (result["qualifies"], code) == (False, fq.EX_CLOSED)
    assert result["windows"]["weekly"]["state"] == "unknown"


# ------------------------------------------------------------- next_reset


def test_next_reset_prefers_configured_schedule_and_rolls_forward(env, fq, fc):
    now = datetime.datetime.now(datetime.timezone.utc)
    _set_sub(fc, "reset_schedule", "claude", "weekly=Monday 00:00 UTC")
    _snapshot(env, {"claude": {"dataAsOf": _ago(0),
                               "quotas": {"weekly": (10, _ts(now - datetime.timedelta(days=1)))}}})
    result, code = fq.qualify(REPO, "implementer", "sub-sonnet")
    assert result["qualifies"]
    assert result["next_reset"] is not None
    next_dt = datetime.datetime.strptime(result["next_reset"], "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=datetime.timezone.utc)
    assert next_dt > now


def test_an_owner_overridden_schedule_moves_next_reset_never_qualifies(env, fq, fc):
    _snapshot(env, {"claude": {"dataAsOf": _ago(0),
                               "quotas": {"weekly": (10, "2026-01-01T00:00:00Z")}}})
    result1, code1 = fq.qualify(REPO, "implementer", "sub-sonnet")
    _set_sub(fc, "reset_schedule", "claude", "weekly=Friday 09:00 America/New_York")
    result2, code2 = fq.qualify(REPO, "implementer", "sub-sonnet")
    assert code1 == code2 == 0
    assert result1["qualifies"] == result2["qualifies"] is True
    assert result1["next_reset"] != result2["next_reset"]


def test_an_explicit_empty_reset_schedule_falls_back_to_the_builtin(env, fq, fc):
    """A stored empty override means "no override", not "no schedule at
    all" (`_validate_reset_schedule`'s own docstring): it must resolve to
    the same builtin default as never setting the key."""
    _set_sub(fc, "reset_schedule", "claude", "weekly=Friday 09:00 America/New_York")
    _set_sub(fc, "reset_schedule", "claude", "")
    value, source, _changed_at = fc.resolve_subscription_setting("reset_schedule", "claude")
    assert fc.parse_reset_schedule(value) == fc.parse_reset_schedule(
        fc._subscription_default("reset_schedule", "claude"))
    assert source == "subscription_setting"


def test_reset_schedule_refuses_a_non_weekly_type_window(fc):
    con = fc.connect()
    try:
        with pytest.raises(ValueError):
            fc.set_subscription_value(
                con, "reset_schedule", "codex", "session=Monday 00:00 UTC", actor="cli:t")
    finally:
        con.close()
