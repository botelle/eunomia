"""Tests for plan 0230 — a state inherited from an ancestor on a tip younger
than `PROVISIONAL_WINDOW_SECS` is `provisional`, and `fleet-watch` walks
`main` again on the next read rather than settling on it.

Same forge stub as tests/test_main_health.py (`MainForge`, the `watch`
fixture and `_health`), reused rather than redefined so the two files stay
in step with what `main_health` actually does.
"""
import json

from test_main_health import (  # noqa: F401 -- reused fixtures
    LINT, REPO, TESTS, _health, watch,
)


def test_a_code_tip_with_no_status_is_provisional_then_settles(watch):
    mod, forge, pages = watch
    first = forge.push((TESTS, "success"))
    assert _health(mod)["state"] == "green"
    tip = forge.push()                                    # pushed, no status yet
    rec = _health(mod)
    assert rec["state"] == "green" and rec["sha"] == first
    assert rec["provisional"] is True

    forge.status_reads = 0
    rec = _health(mod)                                    # tip unchanged: walks again
    assert forge.status_reads > 0
    assert rec["state"] == "green" and rec["sha"] == first and rec["provisional"] is True

    forge.statuses[tip] = [(TESTS, "pending")]
    rec = _health(mod)
    assert rec["state"] == "running" and rec["sha"] == tip and rec["provisional"] is False
    assert pages == []

    forge.statuses[tip] = [(TESTS, "failure")]
    rec = _health(mod)
    assert rec["state"] == "red" and rec["sha"] == tip and rec["provisional"] is False
    assert len(pages) == 1 and "main is red" in pages[0][1]


def test_a_plan_only_tip_is_provisional_then_settles_after_five_minutes(watch):
    mod, forge, pages = watch
    forge.push((TESTS, "success"))
    assert _health(mod)["state"] == "green"
    for _ in range(10):
        forge.push((LINT, "success"))                     # plan-only merges on top
    rec = _health(mod)
    assert rec["state"] == "green" and rec["provisional"] is True
    seen_at = rec["tip_seen_at"]

    forge.status_reads = 0
    rec = _health(mod)                                    # less than 5 minutes: walks again
    assert forge.status_reads > 0 and rec["provisional"] is True
    assert rec["tip_seen_at"] == seen_at                   # the tip has not moved

    rec["tip_seen_at"] = seen_at - mod.PROVISIONAL_WINDOW_SECS
    mod._write_main_health(REPO, rec)
    forge.status_reads = 0
    rec = _health(mod)
    assert forge.status_reads > 0                          # one more walk, five minutes on
    assert rec["state"] == "green" and rec["provisional"] is False

    forge.status_reads = 0
    rec = _health(mod)                                     # now settled: no walk
    assert forge.status_reads == 0 and rec["provisional"] is False


def test_a_read_within_the_window_as_a_wake_can_cause_leaves_it_provisional(watch):
    mod, forge, pages = watch
    first = forge.push((TESTS, "success"))
    forge.push()
    rec = _health(mod)
    assert rec["provisional"] is True
    rec = _health(mod)
    assert rec["state"] == "green" and rec["sha"] == first and rec["provisional"] is True


def test_a_fix_read_too_early_on_a_red_main_keeps_the_hold_and_pages_green_once(watch):
    mod, forge, pages = watch
    forge.push((TESTS, "failure"))
    rec = _health(mod)
    assert rec["state"] == "red" and rec["provisional"] is False  # decided at its own tip
    fix = forge.push()                                      # the fix, no status yet
    rec = _health(mod)
    assert rec["state"] == "red" and rec["provisional"] is True
    assert mod.main_hold(rec)
    assert len(pages) == 1                                  # the first red page only

    forge.statuses[fix] = [(TESTS, "success")]
    rec = _health(mod)
    assert rec["state"] == "green" and rec["sha"] == fix and rec["provisional"] is False
    assert not mod.main_hold(rec)
    assert len(pages) == 2 and "main is green" in pages[1][1]
    rec = _health(mod)
    assert len(pages) == 2                                  # once, not once a cycle


def test_a_running_tip_is_never_provisional(watch):
    mod, forge, pages = watch
    forge.push((TESTS, "pending"))
    rec = _health(mod)
    assert rec["state"] == "running" and rec["provisional"] is False


def test_a_none_tip_is_never_provisional_and_is_not_rewalked(watch):
    mod, forge, pages = watch
    for _ in range(3):
        forge.push((LINT, "success"))
    rec = _health(mod)
    assert rec["state"] == "none" and rec["provisional"] is False
    forge.status_reads = 0
    _health(mod)
    assert forge.status_reads == 0                          # a none record is not re-walked


def test_an_unknown_tip_is_never_provisional(watch):
    mod, forge, pages = watch
    forge.push((TESTS, "success"))
    forge.get_branch = lambda repo, name: (500, None)
    rec = _health(mod)
    assert rec["state"] == "unknown" and rec["provisional"] is False


def test_tip_seen_at_is_kept_across_cycles_and_across_an_unknown_read(watch):
    mod, forge, pages = watch
    first = forge.push((TESTS, "success"))
    tip = forge.push()                                      # inherited green, provisional
    rec = _health(mod)
    seen_at = rec["tip_seen_at"]
    assert rec["sha"] == first and rec["provisional"] is True

    forge.get_commit_status = lambda repo, sha: (500, None)
    rec = _health(mod)
    assert rec["state"] == "unknown" and rec["provisional"] is False
    assert rec["tip_seen_at"] == seen_at                      # the tip itself did not move
    del forge.get_commit_status

    rec = _health(mod)
    assert rec["state"] == "green" and rec["sha"] == first
    assert rec["tip_seen_at"] == seen_at


def test_a_provisional_green_after_green_pages_nothing_and_holds_nothing(watch):
    mod, forge, pages = watch
    first = forge.push((TESTS, "success"))
    assert _health(mod)["state"] == "green" and pages == []
    forge.push()
    rec = _health(mod)
    assert rec["state"] == "green" and rec["provisional"] is True
    assert pages == [] and not mod.main_hold(rec)


def test_a_record_with_neither_field_gains_them_and_an_inherited_one_is_rewalked(watch):
    mod, forge, pages = watch
    first = forge.push((TESTS, "success"))
    tip = forge.push()
    mod._write_main_health(REPO, {
        "repo": REPO, "tip": tip, "state": "green", "sha": first, "failing": [],
        "red_since": None, "completed": "green", "prefixes": [mod.main_tests_prefix()],
        "own_prefixes": False})
    rec = json.loads(mod.main_health_path(REPO).read_text())
    assert "tip_seen_at" not in rec and "provisional" not in rec

    rec = _health(mod)
    assert rec["tip_seen_at"] is not None and rec["provisional"] is True

    forge.status_reads = 0
    rec = _health(mod)
    assert forge.status_reads > 0                            # walked again


def test_a_none_record_with_neither_field_gains_them_and_is_not_rewalked(watch):
    mod, forge, pages = watch
    for _ in range(3):
        forge.push((LINT, "success"))
    tip = forge.line[0]
    mod._write_main_health(REPO, {
        "repo": REPO, "tip": tip, "state": "none", "sha": None, "failing": [],
        "red_since": None, "completed": None, "prefixes": [mod.main_tests_prefix()],
        "own_prefixes": False})
    rec = _health(mod)
    assert rec["tip_seen_at"] is not None and rec["provisional"] is False

    forge.status_reads = 0
    rec = _health(mod)
    assert forge.status_reads == 0
