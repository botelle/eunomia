"""Tests for plan 0256 D2: once `resolve_runner` has allowed a codex/muse/
antigravity runner, `fleet-followups triage` sends exactly one subscription
job through operator/talos's own entry point for the reviewer uid,
`review_subscription_ordinal` — never a sudo or wrapper invocation of this
program's own — and reads the triage prompt's verdicts back the same way a
Claude session's are read.

Reuses tests/test_fleet_followups.py's module loader and fakes, and
tests/test_followup_triage_seat.py's stand-in talos module, the way
test_followups_claude_token.py reuses test_fleet_followups.py's.
"""
import json
import os
import stat

import pytest

from test_fleet_followups import (  # noqa: F401  (helpers reused by name)
    _mod, make_origin, FakeForge, REPO, OWNER_UID, reply, row,
    triage_comments, failed_comments,
)
from test_followup_triage_seat import FAKE_TALOS  # noqa: F401  (template reused by name)


@pytest.fixture
def talos(tmp_path, monkeypatch):
    """Writes the stand-in talos module (`test_followup_triage_seat.FAKE_TALOS`)
    and points `FLEET_TALOS_DISPATCH_REVIEW` at it. Reach the loaded module,
    after a call that needs it, through `mod._talos_mod()`."""
    shared = tmp_path / "talos-shared"
    (shared / "checkouts").mkdir(parents=True)
    path = tmp_path / "fake-dispatch-review.py"
    path.write_text(FAKE_TALOS.format(shared=str(shared)))
    monkeypatch.setenv("FLEET_TALOS_DISPATCH_REVIEW", str(path))
    return path


@pytest.fixture
def env(tmp_path, monkeypatch, talos):
    mod = _mod(monkeypatch, tmp_path)
    monkeypatch.setattr(mod._orch_mod(), "claude_token", lambda principal="operator": "claude-tok")
    make_origin(tmp_path, {"src/a.py": "def keep():\n    return compute_value(x)\n"})
    return mod, FakeForge()


def _at(mod):
    return mod.watch._ts_utc("2026-09-27T12:00:00Z")


def _granted(mod):
    mod._talos_mod().repo_access_state = lambda h: ("ok", "")


# --------------------------------------------------------- D2 the one job sent


def test_exactly_one_job_carries_access_repo_and_talos_own_keys(env):
    """`review_subscription_ordinal` builds the wrapper's `job` itself (talos
    `dispatch-review.py`, commit 30569db073): `access: "repo"`, `checkout`,
    `base_sha` and `head_sha` from `repo=`, only when `repo` is given, plus
    `timeout`. The fake mirrors that construction (`FAKE_TALOS`), so this
    asserts on the `job` it records — not just the `repo=` eunomia passed
    in, which never carries `access` or `timeout` itself."""
    mod, forge = env
    _granted(mod)
    forge.add_issue(1, 7, ["still broken"])

    tmod = mod._talos_mod()
    calls = []
    real = tmod.review_subscription_ordinal

    def spy(args, reviewer, prompt, repo=None, timeout=None):
        text, billing, served = real(args, reviewer, prompt, repo=repo, timeout=timeout)
        calls.append(dict(tmod.CALLS[-1]))
        return reply(row("1", "unclear")), billing, served
    tmod.review_subscription_ordinal = spy

    mod.triage_run(forge, [REPO], 10, OWNER_UID, "sub-muse", at=_at(mod))

    assert len(calls) == 1
    call = calls[0]
    assert call["reviewer"] == {"harness": "muse", "model": "muse-wonder-1.0"}
    assert call["repo"]["base_sha"] == call["repo"]["head_sha"]
    assert len(call["repo"]["head_sha"]) == 40
    assert call["args"].bill == "subscription" and call["args"].via_api is False
    assert call["args"].effort == mod.SUBSCRIPTION_EFFORT
    assert "ITEMS" in call["prompt"] and "still broken" in call["prompt"]
    job = call["job"]
    assert job["access"] == "repo"
    assert job["checkout"] == call["repo"]["checkout"]
    assert job["base_sha"] == call["repo"]["base_sha"]
    assert job["head_sha"] == call["repo"]["head_sha"]
    assert job["timeout"] == mod.SESSION_TIMEOUT
    assert triage_comments(forge, 1)


def test_verdicts_are_parsed_the_same_way_as_a_claude_session(env):
    mod, forge = env
    _granted(mod)
    forge.add_issue(1, 7, ["gone item"])

    tmod = mod._talos_mod()

    def ordinal(args, reviewer, prompt, repo=None, timeout=None):
        return (reply(row("1", "gone", "absent: src/old.py")), "subscription", None)
    tmod.review_subscription_ordinal = ordinal

    mod.triage_run(forge, [REPO], 10, OWNER_UID, "sub-muse", at=_at(mod))

    body = triage_comments(forge, 1)[0]["body"]
    assert "gone" in body
    assert "muse-wonder-1.0" not in body            # the runner NAME is shown, not the model id
    assert "sub-muse" in body


# ------------------------------------------------------------- D2 the checkout


def test_the_checkout_sits_directly_under_talos_shared_checkouts(env):
    mod, forge = env
    _granted(mod)
    forge.add_issue(1, 7, ["x"])
    tmod = mod._talos_mod()
    seen = {}

    def ordinal(args, reviewer, prompt, repo=None, timeout=None):
        seen["checkout"] = repo["checkout"]
        return reply(row("1", "unclear")), "subscription", None
    tmod.review_subscription_ordinal = ordinal

    mod.triage_run(forge, [REPO], 10, OWNER_UID, "sub-muse", at=_at(mod))

    assert os.path.dirname(seen["checkout"]) == os.path.join(tmod.SHARED_TREE, "checkouts")
    assert not os.path.exists(seen["checkout"])     # cleaned up after the run


def test_the_checkout_is_traversable_by_an_account_outside_its_owning_group(env):
    """`tempfile.mkdtemp` makes a creator-private (0700) directory. talos's
    reviewer uid is neither this process's owner nor a member of its group
    (talos `dispatch-review.py` `unreadable_by_others`'s own reasoning, cited
    in `SubscriptionCheckout.__init__`), so without widening it, the
    wrapper's `git -C <checkout> rev-parse HEAD` — run as that uid, before
    anything else — could never even traverse into the checkout, and every
    subscription triage would be refused regardless of `repo_access_state`."""
    mod, forge = env
    _granted(mod)
    forge.add_issue(1, 7, ["x"])
    tmod = mod._talos_mod()
    seen = {}

    def ordinal(args, reviewer, prompt, repo=None, timeout=None):
        seen["mode"] = stat.S_IMODE(os.stat(repo["checkout"]).st_mode)
        return reply(row("1", "unclear")), "subscription", None
    tmod.review_subscription_ordinal = ordinal

    mod.triage_run(forge, [REPO], 10, OWNER_UID, "sub-muse", at=_at(mod))

    assert seen["mode"] & stat.S_IROTH and seen["mode"] & stat.S_IXOTH


# -------------------------------------------------------------- D2 the failures


def test_a_review_stopped_timeout_is_recorded_as_a_failure(env):
    mod, forge = env
    _granted(mod)
    forge.add_issue(1, 7, ["x"])
    tmod = mod._talos_mod()

    def ordinal(args, reviewer, prompt, repo=None, timeout=None):
        raise tmod.ReviewStopped("timeout", "the reviewer did not return within 3600s")
    tmod.review_subscription_ordinal = ordinal

    mod.triage_run(forge, [REPO], 10, OWNER_UID, "sub-muse", at=_at(mod))

    body = failed_comments(forge, 1)[0]["body"]
    assert "did not return within 3600s" in body
    assert not triage_comments(forge, 1)


def test_a_review_stopped_error_is_recorded_as_a_failure(env):
    mod, forge = env
    _granted(mod)
    forge.add_issue(1, 7, ["x"])
    tmod = mod._talos_mod()

    def ordinal(args, reviewer, prompt, repo=None, timeout=None):
        raise tmod.ReviewStopped("other", "claude reported an error result: boom")
    tmod.review_subscription_ordinal = ordinal

    mod.triage_run(forge, [REPO], 10, OWNER_UID, "sub-muse", at=_at(mod))

    body = failed_comments(forge, 1)[0]["body"]
    assert "boom" in body


def test_an_empty_reply_reads_no_output(env):
    mod, forge = env
    _granted(mod)
    forge.add_issue(1, 7, ["x"])
    tmod = mod._talos_mod()

    def ordinal(args, reviewer, prompt, repo=None, timeout=None):
        return "", "subscription", None
    tmod.review_subscription_ordinal = ordinal

    mod.triage_run(forge, [REPO], 10, OWNER_UID, "sub-muse", at=_at(mod))

    body = failed_comments(forge, 1)[0]["body"]
    assert "no output" in body


def test_a_fatal_preflight_sys_exit_is_recorded_as_a_failure_not_a_crash(env):
    """`review_subscription_ordinal` itself `sys.exit`s on a stale wrapper or
    profile (talos's own preflight, re-checked immediately before the
    spawn); this program must not crash on that, and must not start a
    second session for it."""
    mod, forge = env
    _granted(mod)
    forge.add_issue(1, 7, ["x"])
    tmod = mod._talos_mod()

    def ordinal(args, reviewer, prompt, repo=None, timeout=None):
        raise SystemExit("FATAL: ordinal 1 (muse-wonder-1.0): repo access is "
                         "not proven: the evidence is stale.")
    tmod.review_subscription_ordinal = ordinal

    mod.triage_run(forge, [REPO], 10, OWNER_UID, "sub-muse", at=_at(mod))

    body = failed_comments(forge, 1)[0]["body"]
    assert "repo access is not proven" in body


def test_a_non_review_stopped_exception_is_recorded_as_a_failure_not_a_crash(env):
    """`review_subscription_ordinal` raising anything other than
    `ReviewStopped` or `SystemExit` — an `AttributeError` on an `args`/
    `reviewer` field it reads that eunomia's call does not set, an `OSError`
    from the sudo spawn, … — must not crash `triage_run`: it is turned into
    today's ordinary failure reason, and a LATER picked issue in the same
    batch still gets its own session, proving the batch does not abort."""
    mod, forge = env
    _granted(mod)
    forge.add_issue(1, 7, ["x"])
    forge.add_issue(2, 8, ["y"])
    tmod = mod._talos_mod()
    calls = []

    def ordinal(args, reviewer, prompt, repo=None, timeout=None):
        calls.append(1)
        if len(calls) == 1:
            raise AttributeError("'Namespace' object has no attribute 'use_tools'")
        return reply(row("1", "unclear")), "subscription", None
    tmod.review_subscription_ordinal = ordinal

    mod.triage_run(forge, [REPO], 10, OWNER_UID, "sub-muse", at=_at(mod))

    assert len(calls) == 2
    body = failed_comments(forge, 1)[0]["body"]
    assert "AttributeError" in body
    assert triage_comments(forge, 2)


def test_an_unwritable_shared_checkouts_dir_fails_the_issue_not_the_run(env):
    """`SubscriptionCheckout.__init__` calls `tempfile.mkdtemp` before its
    try block; a missing or unwritable `SHARED_TREE/checkouts` must still
    come back as `Refused` — the shape `triage_run`'s own checkout-factory
    call site already catches — not a bare `OSError` that crashes the run."""
    mod, forge = env
    _granted(mod)
    forge.add_issue(1, 7, ["x"])
    tmod = mod._talos_mod()
    import shutil as _shutil
    _shutil.rmtree(os.path.join(tmod.SHARED_TREE, "checkouts"))

    with pytest.raises(mod.Refused, match="could not prepare its checkout"):
        mod.SubscriptionCheckout(REPO)


def test_the_harness_log_does_not_fire_when_the_checkout_fails(env, capsys):
    """The `fleet-followups: <repo> followup_triage runs through …` line
    claims a repo runs through a harness; it must not print that before a
    checkout for it actually exists, or a refused checkout would leave a
    misleading log behind it."""
    mod, forge = env
    _granted(mod)
    forge.add_issue(1, 7, ["x"])
    tmod = mod._talos_mod()
    import shutil as _shutil
    _shutil.rmtree(os.path.join(tmod.SHARED_TREE, "checkouts"))

    mod.triage_run(forge, [REPO], 10, OWNER_UID, "sub-muse", at=_at(mod))

    out = capsys.readouterr()
    assert "runs through" not in out.out and "runs through" not in out.err
    assert not triage_comments(forge, 1)


def test_a_subscription_only_batch_never_fetches_the_claude_token(env, monkeypatch):
    """A batch that picks only codex/muse/antigravity repos never resolves to
    a Claude-harnessed runner, so a broken `claude_token()` helper — which
    this subscription triage would never use — must not stop it."""
    mod, forge = env
    _granted(mod)
    forge.add_issue(1, 7, ["still broken"])
    tmod = mod._talos_mod()

    def ordinal(args, reviewer, prompt, repo=None, timeout=None):
        return reply(row("1", "unclear")), "subscription", None
    tmod.review_subscription_ordinal = ordinal

    def _fail_token(principal="operator"):
        raise mod._orch_mod().Stop("the vault helper is broken")
    monkeypatch.setattr(mod._orch_mod(), "claude_token", _fail_token)

    result = mod.triage_run(forge, [REPO], 10, OWNER_UID, "sub-muse", at=_at(mod))

    assert result["n"] == 1
    assert triage_comments(forge, 1)


def test_no_log_line_carries_the_prompt_issue_text_or_a_token(env, capsys):
    mod, forge = env
    _granted(mod)
    forge.add_issue(1, 7, ["a very specific secret-looking finding sentence"])
    tmod = mod._talos_mod()

    def ordinal(args, reviewer, prompt, repo=None, timeout=None):
        return reply(row("1", "unclear")), "subscription", None
    tmod.review_subscription_ordinal = ordinal

    mod.triage_run(forge, [REPO], 10, OWNER_UID, "sub-muse", at=_at(mod))

    out = capsys.readouterr()
    for stream in (out.out, out.err):
        assert "a very specific secret-looking finding sentence" not in stream
        assert "claude-tok" not in stream
        assert "ITEMS" not in stream
