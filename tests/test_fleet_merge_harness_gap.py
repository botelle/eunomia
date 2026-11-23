"""Tests for bin/fleet-merge check 9's discharge (plan 0231, ADR-0006 §8): an
implementation whose only failing lane tests are ones `fleet-triage` ruled
`test-harness-gap`, with verified evidence, and whose lane `fleet-triage`
closed for that reason, merges — every other failure still blocks. Against
the fake forge and doubles in tests/test_fleet_merge.py.
"""
import hashlib
import json

import pytest

from test_fleet_merge import (  # noqa: F401
    HEAD, PLAN, REPO, env, findings, merge, put_findings, run,
)

LANE_PR = 8
LANE_HEAD = "c" * 40
LANE_RUNNER = "r"


def gapped_findings(tmp_path, n_pass=5, n_fail=6, head=HEAD, plan=PLAN):
    """5 pass, 6 fail (intakebot#141's own shape, by default) — one lane, so
    every non-pass test is keyed under `LANE_RUNNER`."""
    doc = findings(tests=("pass",) * n_pass + ("fail",) * n_fail, head=head, plan=plan,
                   all_passed=(n_fail == 0))
    put_findings(tmp_path, doc, plan=plan, head=head)
    raw = (tmp_path / "work" / "meetings" / plan / head[:12] / "findings.json").read_bytes()
    return doc, hashlib.sha256(raw).hexdigest()


def fail_ids(doc):
    return [t["id"] for t in doc["lanes"][0]["tests"] if t["outcome"] != "pass"]


def write_findings(tmp_path, doc, plan=PLAN, head=HEAD):
    """Writes an already-built findings document (one this file mutated
    itself, e.g. to add a second lane) and returns its digest, the same
    shape `gapped_findings` returns."""
    put_findings(tmp_path, doc, plan=plan, head=head)
    raw = (tmp_path / "work" / "meetings" / plan / head[:12] / "findings.json").read_bytes()
    return doc, hashlib.sha256(raw).hexdigest()


def add_lane(doc, runner, pr=9, head=("d" * 40), outcome="ran", tests=(),
             branch="agent/tests/x/z"):
    """Appends a second lane to a `findings()` doc, in the same shape
    `fleet-meet` writes, so the two-lane findings this file tests (D1: a
    discharged lane plus a lane that never ran) are schema-valid."""
    pyoc = {"pass": "passed", "fail": "failed", "error": "error", "skip": "skipped"}
    test_list = [{"id": f"{runner}{i}", "outcome": o, "pytest_outcome": pyoc[o],
                 "reason": None, "reason_redacted": [], "source_path": "tests/lane/b.py",
                 "duration_s": 0.1} for i, o in enumerate(tests)]
    counts = {k: sum(1 for o in tests if o == k) for k in ("pass", "fail", "error", "skip")}
    lane = dict(doc["lanes"][0], pr=pr, head_sha=head, branch=branch, runner=runner,
               run={"outcome": outcome, "pytest_exit": (0 if outcome == "ran" else None),
                    "duration_s": 1.0, "reason": None if outcome == "ran" else "boom"},
               counts=counts, tests=test_list)
    doc["lanes"].append(lane)
    return lane


def triage_path(tmp_path, plan, head):
    return tmp_path / "work" / "meetings" / plan / head[:12] / "triage.json"


def write_triage(tmp_path, digest, test_ids, plan=PLAN, head=HEAD, repo=REPO,
                 action="close", closed=True, cls="test-harness-gap", failure=None,
                 impl_sha=None, lane_pr=LANE_PR, lane_head=LANE_HEAD, runner=LANE_RUNNER,
                 extra_dispositions=None):
    tests = [{"test": tid, "class": cls, "rationale": "r"} for tid in test_ids]
    dispositions = [{"pr": lane_pr, "lane_head": lane_head, "runner": runner,
                     "action": action, "tests": tests, "digest": digest, "comment_id": 1,
                     "closed": closed, "issue": None, "pending": [], "paged": [],
                     "skip": False}]
    if extra_dispositions:
        dispositions += extra_dispositions
    record = {"schema": "meeting-triage/1", "findings_digest": digest, "repo": repo,
             "plan": plan, "impl_sha": impl_sha if impl_sha is not None else head,
             "runner": "codex", "model": "m", "prompt_sha256": "p" * 64, "raw": {},
             "failure": failure, "items": [], "gaps": [], "untriaged": [], "notes": [],
             "posted_comment_id": 1, "dispositions": dispositions, "no_defect_notice": None}
    p = triage_path(tmp_path, plan, head)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(record))
    return record


def lane_pr_state(env, state="closed", merged=False, num=LANE_PR):
    """The lane PR's own forge state, read independently of the
    implementation PR (`env.pr`, number 7) that `FakeForge.get_pull` always
    answers with otherwise."""
    env.lane_pr = {"number": num, "state": state, "merged": merged}
    orig = env.get_pull

    def get_pull(repo, n):
        if n == env.lane_pr["number"]:
            return 200, {"number": n, "state": env.lane_pr["state"],
                        "merged": env.lane_pr["merged"]}
        return orig(repo, n)
    env.get_pull = get_pull


def blocked(env, reason_substr):
    out = run(env)
    assert env.merges == [], out
    assert "check 9" in out, out
    assert reason_substr in out, out


def test_intakebot_141_shape_merges_with_the_d2_log_line(env):
    doc, digest = gapped_findings(env.tmp)
    write_triage(env.tmp, digest, fail_ids(doc))
    lane_pr_state(env)
    out = run(env)
    assert env.merges == [(7, HEAD)]
    assert "check 9: 6 lane tests discharged as test-harness-gap" in out


@pytest.mark.parametrize("cls", ["implementation-defect", "undetermined"])
def test_one_test_classified_otherwise_refuses_naming_it(env, cls):
    doc, digest = gapped_findings(env.tmp)
    ids = fail_ids(doc)
    bad = ids[0]
    tests = [{"test": t, "class": ("test-harness-gap" if t != bad else cls),
             "rationale": "r"} for t in ids]
    record = write_triage(env.tmp, digest, [])
    record["dispositions"][0]["tests"] = tests
    triage_path(env.tmp, PLAN, HEAD).write_text(json.dumps(record))
    lane_pr_state(env)
    blocked(env, f"{bad!r} is {cls}")


def test_one_test_missing_from_the_disposition_refuses_naming_it(env):
    doc, digest = gapped_findings(env.tmp)
    ids = fail_ids(doc)
    missing = ids[0]
    write_triage(env.tmp, digest, [t for t in ids if t != missing])
    lane_pr_state(env)
    blocked(env, f"{missing!r} is missing from triage")


def test_digest_mismatch_refuses(env):
    doc, digest = gapped_findings(env.tmp)
    write_triage(env.tmp, "0" * 64, fail_ids(doc))
    lane_pr_state(env)
    blocked(env, "triage: triage.json is for other findings")


def test_impl_sha_of_another_head_refuses(env):
    doc, digest = gapped_findings(env.tmp)
    write_triage(env.tmp, digest, fail_ids(doc), impl_sha="d" * 40)
    lane_pr_state(env)
    blocked(env, "triage: triage.json is for another plan or head")


def test_failure_set_refuses(env):
    doc, digest = gapped_findings(env.tmp)
    write_triage(env.tmp, digest, fail_ids(doc), failure="the triager timed out")
    lane_pr_state(env)
    blocked(env, "triage: triage failed")


def test_no_triage_json_refuses(env):
    gapped_findings(env.tmp)
    blocked(env, "triage: no triage.json")


def test_lane_pr_reopened_on_the_forge_refuses(env):
    doc, digest = gapped_findings(env.tmp)
    write_triage(env.tmp, digest, fail_ids(doc))
    lane_pr_state(env, state="open")
    blocked(env, f"lane PR {LANE_PR} is open")


def test_lane_pr_merged_on_the_forge_refuses(env):
    doc, digest = gapped_findings(env.tmp)
    write_triage(env.tmp, digest, fail_ids(doc))
    lane_pr_state(env, state="closed", merged=True)
    blocked(env, f"lane PR {LANE_PR} is merged")


@pytest.mark.parametrize("action,closed", [("keep", True), ("close", False)])
def test_disposition_not_a_confirmed_close_refuses(env, action, closed):
    doc, digest = gapped_findings(env.tmp)
    write_triage(env.tmp, digest, fail_ids(doc), action=action, closed=closed)
    lane_pr_state(env)
    blocked(env, f"lane {LANE_RUNNER!r} is not closed")


def test_all_tests_fail_as_test_harness_gap_refuses_under_condition_5(env):
    doc, digest = gapped_findings(env.tmp, n_pass=0, n_fail=6)
    write_triage(env.tmp, digest, fail_ids(doc))
    lane_pr_state(env)
    blocked(env, "triage: no lane test passed")


def test_all_pass_with_no_triage_json_merges_exactly_as_before(env):
    out = run(env)
    assert env.merges == [(7, HEAD)]
    assert "merged (all checks hold)" in out


def test_second_lane_not_ran_blocks_even_when_first_lane_is_discharged(env):
    """D1: the only reason left has to be non-pass tests. A second lane that
    never ran contributes no entries to `tests`, so it would never appear in
    `bad` and the discharge path would never see it — it still has to block
    the merge even though the first lane's failures are fully discharged."""
    doc = findings(tests=("pass",) * 5 + ("fail",) * 6)
    add_lane(doc, "r2", pr=9, outcome="timeout", tests=())
    doc["all_passed"] = False
    doc, digest = write_findings(env.tmp, doc)
    write_triage(env.tmp, digest, fail_ids(doc))
    lane_pr_state(env)
    blocked(env, "lane 'r2' did not run (run outcome: timeout)")


@pytest.mark.parametrize("outcome", ["collection-error", "refused"])
def test_second_lane_other_non_ran_outcomes_also_block(env, outcome):
    doc = findings(tests=("pass",) * 5 + ("fail",) * 6)
    add_lane(doc, "r2", pr=9, outcome=outcome, tests=())
    doc["all_passed"] = False
    doc, digest = write_findings(env.tmp, doc)
    write_triage(env.tmp, digest, fail_ids(doc))
    lane_pr_state(env)
    blocked(env, f"lane 'r2' did not run (run outcome: {outcome})")


def test_not_run_entry_blocks_even_when_the_lane_is_discharged(env):
    """Same as the lane-that-never-ran case, for a lane the mediator could
    not dispatch at all (`not_run`, never a `lanes` entry in the first
    place)."""
    doc = findings(tests=("pass",) * 5 + ("fail",) * 6)
    doc["not_run"] = [{"pr": 10, "head_sha": "e" * 40, "reason": "no PR body"}]
    doc["all_passed"] = False
    doc, digest = write_findings(env.tmp, doc)
    write_triage(env.tmp, digest, fail_ids(doc))
    lane_pr_state(env)
    blocked(env, "1 lane PR(s) did not run")


def test_duplicate_disposition_for_a_test_refuses(env):
    doc, digest = gapped_findings(env.tmp)
    ids = fail_ids(doc)
    dup = ids[0]
    extra = [{"pr": LANE_PR, "lane_head": LANE_HEAD, "runner": LANE_RUNNER, "action": "close",
             "tests": [{"test": dup, "class": "test-harness-gap", "rationale": "r"}],
             "digest": digest, "comment_id": 2, "closed": True, "issue": None,
             "pending": [], "paged": [], "skip": False}]
    write_triage(env.tmp, digest, ids, extra_dispositions=extra)
    lane_pr_state(env)
    blocked(env, f"{dup!r} appears in 2 dispositions")


def test_mixed_type_disposition_pr_refuses_instead_of_crashing(env):
    """A malformed `triage.json` whose dispositions carry `pr` values of
    different types (one lane's PR number written as an int, another's as a
    string) must not reach `sorted()` over a mixed-type set — that raises an
    uncaught `TypeError` and aborts the whole pass without paging. It has to
    surface as an ordinary check-9 refusal instead."""
    doc = findings(tests=("pass", "fail"))
    add_lane(doc, "r2", pr=9, outcome="ran", tests=("fail",))
    doc, digest = write_findings(env.tmp, doc)
    dispositions = [
        {"pr": LANE_PR, "lane_head": LANE_HEAD, "runner": LANE_RUNNER, "action": "close",
         "tests": [{"test": "t1", "class": "test-harness-gap", "rationale": "r"}],
         "digest": digest, "comment_id": 1, "closed": True, "issue": None,
         "pending": [], "paged": [], "skip": False},
        {"pr": "9", "lane_head": "d" * 40, "runner": "r2", "action": "close",
         "tests": [{"test": "r20", "class": "test-harness-gap", "rationale": "r"}],
         "digest": digest, "comment_id": 2, "closed": True, "issue": None,
         "pending": [], "paged": [], "skip": False},
    ]
    record = {"schema": "meeting-triage/1", "findings_digest": digest, "repo": REPO,
             "plan": PLAN, "impl_sha": HEAD, "runner": "codex", "model": "m",
             "prompt_sha256": "p" * 64, "raw": {}, "failure": None, "items": [], "gaps": [],
             "untriaged": [], "notes": [], "posted_comment_id": 1,
             "dispositions": dispositions, "no_defect_notice": None}
    triage_path(env.tmp, PLAN, HEAD).write_text(json.dumps(record))
    lane_pr_state(env)
    blocked(env, "lane 'r2' carries a non-integer pr")


def test_refusal_reason_change_at_the_same_head_is_logged_again(env):
    """plan 0231 round 2: `_first_report` keys on (head, check, kind). Check
    9's two passes here land on different conditions ("no triage.json", then
    a test reclassified as `undetermined`) at the same head, and both must
    reach merge.log — not just the first, as `kind=None` for every check-9
    refusal used to fold them into one dedup stamp."""
    doc, digest = gapped_findings(env.tmp)
    out1 = run(env)
    assert env.merges == []
    assert "triage: no triage.json" in out1

    ids = fail_ids(doc)
    bad = ids[0]
    tests = [{"test": t, "class": ("test-harness-gap" if t != bad else "undetermined"),
             "rationale": "r"} for t in ids]
    record = write_triage(env.tmp, digest, [])
    record["dispositions"][0]["tests"] = tests
    triage_path(env.tmp, PLAN, HEAD).write_text(json.dumps(record))
    lane_pr_state(env)
    out2 = run(env)
    assert env.merges == []
    assert f"{bad!r} is undetermined" in out2
