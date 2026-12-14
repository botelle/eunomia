"""Plan 0259, observed from outside: mopsus's declared-behaviour text and its CLI surface.

The plan's behaviour (D1-D5) lives in functions and a lock-adjacent marker file
that the generated contract does not expose; see the gaps this lane recorded.
What is observable here is the declared-behaviour document (D6) and the
argparse surface the contract names.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "declared-behaviour" / "mopsus.md"
MOPSUS = ROOT / "bin" / "mopsus"


def _raw():
    assert DOC.is_file(), f"no declared-behaviour file at {DOC}"
    return DOC.read_text(encoding="utf-8")


def _blocks():
    return [re.sub(r"\s+", " ", b).lower()
            for b in re.split(r"\n\s*\n", _raw()) if b.strip()]


def _block_with(*groups):
    """The first blank-line-separated block holding, for each group, a match of one of its patterns."""
    for block in _blocks():
        if all(any(re.search(p, block) for p in group) for group in groups):
            return block
    return None


@pytest.mark.covers("D6")
def test_mopsus_declared_behaviour_file_is_present():
    assert "bin/mopsus" in _raw()


@pytest.mark.covers("D6")
def test_a_taken_slot_is_declared_a_hold_and_not_a_page():
    block = _block_with(
        (r"\bslot\b", r"review-retry\.lock"),
        (r"\bhold", r"\bheld\b"),
        (r"\bpage", r"\bpaging\b"),
    )
    assert block is not None, (
        "mopsus.md has no passage saying a taken review slot is a hold, not a page")


@pytest.mark.covers("D6")
def test_a_taken_slot_is_declared_outside_the_60_minute_bound():
    block = _block_with(
        (r"\bslot\b", r"review-retry\.lock"),
        (r"\b60[- ]?min", r"\bsixty\b", r"\bhour\b"),
        (r"interrupt",),
    )
    assert block is not None, (
        "mopsus.md does not say a slot-taken wait on the interrupted path stays "
        "outside the 60-minute bound")


@pytest.mark.covers("D6")
def test_the_slot_wanted_marker_is_declared_with_its_write_and_removal():
    block = _block_with(
        (r"\bmarker\b",),
        (r"locks/",),
        (r"\bwrit", r"\bwrote\b"),
        (r"\bremov", r"\bdelet"),
    )
    assert block is not None, (
        "mopsus.md does not describe the marker under locks/ and when it is "
        "written and removed")


@pytest.mark.covers("D6")
def test_the_order_based_account_rule_is_declared():
    block = _block_with(
        (r"\bordinal",),
        (r"second_reviewer", r"second reviewer"),
        (r"\bactive", r"\bsorted\b", r"\border\b", r"\bplace\b", r"\bposition\b"),
    )
    assert block is not None, (
        "mopsus.md does not state how a reviewer ordinal maps to an account")


@pytest.mark.covers("D6")
def test_a_lane_draft_is_declared_live():
    block = _block_with(
        (r"\bdraft",),
        (r"\blanes?\b",),
        (r"\blive\b",),
    )
    assert block is not None, "mopsus.md does not say a test-lane draft is live"


def _run(tmp_path, *args):
    env = dict(os.environ)
    env["EUNOMIA_FLEET_DIR"] = str(tmp_path / "fleet")
    env["FLEET_DB"] = str(tmp_path / "fleet.db")
    return subprocess.run([sys.executable, str(MOPSUS), *args], cwd=tmp_path,
                          env=env, capture_output=True, text=True, timeout=60)


def test_mopsus_help_still_lists_the_contract_options(tmp_path):
    done = _run(tmp_path, "--help")
    assert done.returncode == 0, done.stderr
    for flag in ("--conf", "--db", "--dry-run", "--format"):
        assert flag in done.stdout


def test_mopsus_rejects_a_format_outside_its_choices(tmp_path):
    done = _run(tmp_path, "--format", "yaml")
    assert done.returncode == 2, (done.stdout, done.stderr)
