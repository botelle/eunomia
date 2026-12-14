"""Plan 0274 D2 (and boundaries of D3/D6) as seen through the generated contract.

Blackbox: runs bin/fleet-bundle on this repository and reads the declared
vocabularies it reports. Vocabulary values are reported sorted, so only the
membership of WORKFLOW_DIRS is observable here, not Forgejo's order.
"""
import functools
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@functools.lru_cache(maxsize=1)
def _bundle():
    run = subprocess.run(
        [sys.executable, str(ROOT / "bin" / "fleet-bundle"), str(ROOT)],
        cwd=ROOT, capture_output=True, text=True, timeout=900)
    if run.returncode == 2 and "usage" in run.stderr.lower():
        pytest.skip("fleet-bundle's argument surface is not in the contract: "
                    + run.stderr.strip()[:200])
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def _vocabulary(name, source):
    found = [v for v in _bundle()["vocabularies"]
             if v["name"] == name and v["source"] == source]
    assert len(found) == 1, f"{name} from {source}: {found}"
    return found[0]["values"]


def test_workflow_dirs_are_forgejos_three_directories():
    assert set(_vocabulary("WORKFLOW_DIRS", "bin/fleet-lane")) == {
        ".forgejo/workflows", ".gitea/workflows", ".github/workflows"}


def test_lane_outcomes_still_include_refused():
    # D3: a refusal at landing ends `refused`.
    assert "refused" in _vocabulary("OUTCOMES", "bin/fleet-lane")


def test_fleet_record_still_publishes_protection():
    # D6: fleet-record needs no change; protection/ stays publishable.
    assert "protection/" in _vocabulary("PUBLISH_PREFIXES", "bin/fleet-record")


def test_attest_still_declares_control_change():
    assert "control-change" in _vocabulary("CLASSES", "bin/fleet-attest")
