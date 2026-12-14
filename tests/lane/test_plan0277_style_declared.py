"""Plan 0277 D5, the declaration half: `fleet-style declared` refuses a
`paths` pattern that names `.gitattributes`, and keeps `**` patterns legal.

fleet-style reads config/style-review.json beside itself, so each test runs
a copy of bin/ beside a copy of config/. The repository's declaration ships
empty (`{"v": 1, "repos": {}}`, docs/style-review.md), so the copy keeps every
entry the repository declares and adds one for a scratch repository, built
from the field table in docs/style-review.md. Each test then differs from
that baseline by one added pattern in the scratch entry's `paths`.
"""

import copy
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DECLARATION = ROOT / "config" / "style-review.json"


LANE_REPO = "lane-test/plan0277-style"

# A minimal entry that docs/style-review.md's field table makes valid.
BASE_ENTRY = {
    "paths": ["app/Theme/*.swift"],
    "screenshot": {
        "platform": "ios-simulator",
        "command": "tools/shoot.sh",
        "runtime": "com.apple.CoreSimulator.SimRuntime.iOS-27-2",
        "device": "iPhone 17",
        "scale": 3,
        "themes": ["classic"],
        "appearances": ["light", "dark"],
        "timeout_minutes": 10,
    },
}


@pytest.fixture
def workspace(tmp_path):
    assert DECLARATION.is_file(), "config/style-review.json is not in the repository"
    doc = json.loads(DECLARATION.read_text())
    assert isinstance(doc, dict) and isinstance(doc.get("repos"), dict), (
        f"config/style-review.json is not {{\"v\": 1, \"repos\": {{...}}}}: {doc!r}")
    assert LANE_REPO not in doc["repos"]
    doc = copy.deepcopy(doc)
    doc["repos"][LANE_REPO] = copy.deepcopy(BASE_ENTRY)
    ws = tmp_path / "ws"
    shutil.copytree(ROOT / "bin", ws / "bin",
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "config", ws / "config")
    workspace = {"ws": ws, "tmp": tmp_path, "doc": doc,
                 "path": ("repos", LANE_REPO), "repo": LANE_REPO}
    _write(workspace, doc)
    return workspace


def _write(workspace, doc):
    target = workspace["ws"] / "config" / "style-review.json"
    target.unlink()
    target.write_text(json.dumps(doc, indent=2) + "\n")


def _declared(workspace):
    tmp = workspace["tmp"]
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("FLEET_", "EUNOMIA_"))}
    env["HOME"] = str(tmp / "home")
    env["EUNOMIA_FLEET_DIR"] = str(tmp / "fleet")
    env["FLEET_DB"] = str(tmp / "scratch-fleet.db")
    return subprocess.run(
        [sys.executable, str(workspace["ws"] / "bin" / "fleet-style"),
         "declared", workspace["repo"], "--json"],
        cwd=tmp, env=env, capture_output=True, text=True, timeout=120,
    )


def _declare_with(workspace, pattern):
    doc = copy.deepcopy(workspace["doc"])
    entry = doc
    for key in workspace["path"]:
        entry = entry[key]
    entry["paths"] = list(entry["paths"]) + [pattern]
    _write(workspace, doc)


def _baseline_ok(workspace):
    proc = _declared(workspace)
    assert proc.returncode == 0, (
        "the baseline declaration does not pass `declared` from a copied bin/, "
        f"exit {proc.returncode}\n{proc.stdout}{proc.stderr}")
    view = json.loads(proc.stdout)
    assert view.get("declared") is True, f"the scratch entry is not declared: {view!r}"


@pytest.mark.covers("D5")
@pytest.mark.parametrize("pattern", [
    "ios/Theme/.gitattributes",
    "ios/*/.git*",
    "a/b/c/.gitattributes",
    "**/.gitattributes",
    ".gitattributes",
])
def test_declaration_naming_gitattributes_is_refused(workspace, pattern):
    _baseline_ok(workspace)
    _declare_with(workspace, pattern)
    proc = _declared(workspace)
    assert proc.returncode == 2, (
        f"paths pattern {pattern!r} for {workspace['repo']}: exit {proc.returncode}\n"
        f"{proc.stdout}{proc.stderr}")


@pytest.mark.covers("D5")
@pytest.mark.parametrize("pattern", ["ios/**", "a/**"])
def test_declaration_ending_in_double_star_stays_legal(workspace, pattern):
    _baseline_ok(workspace)
    _declare_with(workspace, pattern)
    proc = _declared(workspace)
    assert proc.returncode == 0, (
        f"paths pattern {pattern!r} for {workspace['repo']}: exit {proc.returncode}\n"
        f"{proc.stdout}{proc.stderr}")
