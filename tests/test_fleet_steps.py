"""The dispatch's steps are one list (plan 0289): config/dispatch-steps.json.

`bin/fleet-steps` prints it and refuses a bad one; the diagram generator draws its
step boxes from it; and these tests fail when any of the three disagree. The script
is loaded by path and its functions are given a list path, so there is no flag or
environment variable that points the production program at another file.
"""
import hashlib
import importlib.machinery
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "bin" / "fleet-steps"
LIST = ROOT / "config" / "dispatch-steps.json"
GENERATOR = ROOT / "docs" / "diagrams" / "gen-plan-dispatch-flow.py"
DIAGRAM = ROOT / "docs" / "diagrams" / "plan-dispatch-flow.svg"
DOCSITE = ROOT / "docs" / "docsite" / "plan-dispatch-flow.svg"
SVG = "{http://www.w3.org/2000/svg}"

EXPECTED = [
    ("planning", "plan", "agent", "always", "submitted"),
    ("plan-review", "plan", "agent", "always", None),
    ("merge-plan", "plan", "human", "always", "approved"),
    ("ignition", "plan", "mechanical", "always", None),
    ("implementation-lane", "build", "mechanical", "always", None),
    ("implementation-session", "build", "agent", "always", "implementation"),
    ("ci", "build", "mechanical", "always", "ci"),
    ("review", "build", "agent", "always", "review"),
    ("merge-code", "build", "human", "always", "merged"),
    ("test-lane", "test", "mechanical", "always", "test"),
    ("tester", "test", "agent", "always", "test"),
    ("test-pull-request", "test", "mechanical", "always", "test"),
    ("second-approval", "test", "human", "always", None),
    ("meeting", "meet", "mechanical", "always", None),
    ("mediator", "meet", "agent", "when-run", None),
    ("follow-up", "meet", "mechanical", "when-run", None),
    ("merge-plan-md", "plan", "human", "never", None),
    ("failure-handle", "plan", "mechanical", "never", None),
]


def _load(name, path):
    ldr = importlib.machinery.SourceFileLoader(name, str(path))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, ldr))
    ldr.exec_module(mod)
    return mod


steps_mod = _load("fleet_steps", SCRIPT)


def _run_list(path, *extra, capsys):
    rc = steps_mod.main(["fleet-steps", "list", *extra], path=path)
    cap = capsys.readouterr()
    return rc, cap.out, cap.err


def test_json_lists_the_eighteen_steps_in_order(capsys):
    rc, out, err = _run_list(LIST, "--format", "json", capsys=capsys)
    assert rc == 0 and err == ""
    doc = json.loads(out)
    assert [(s["id"], s["lane"], s["actor"], s["strip"], s["stage"]) for s in doc["steps"]] == EXPECTED
    assert doc["steps"] == json.loads(LIST.read_text())["steps"]
    assert doc["list_version"] == hashlib.sha256(LIST.read_bytes()).hexdigest()[:12]
    assert re.fullmatch(r"[0-9a-f]{12}", doc["list_version"])


def test_the_real_program_runs():
    r = subprocess.run([sys.executable, str(SCRIPT), "list"], capture_output=True, text=True)
    assert r.returncode == 0
    assert len(r.stdout.splitlines()) == 18
    assert r.stdout.splitlines()[0].split("\t") == ["planning", "Planning session", "plan", "agent", "always", "submitted"]


def test_other_subcommand_is_a_usage_error():
    r = subprocess.run([sys.executable, str(SCRIPT), "show"], capture_output=True, text=True)
    assert r.returncode == 2 and r.stdout == ""


def _mutated(tmp_path, edit):
    doc = json.loads(LIST.read_text())
    out = edit(doc)
    p = tmp_path / "list.json"
    p.write_text(out if isinstance(out, str) else json.dumps(doc))
    return p


def _step(doc, i=2):
    return doc["steps"][i]


def _set(key, value):
    def edit(doc):
        _step(doc)[key] = value
    return edit


def _drop(key):
    def edit(doc):
        del _step(doc)[key]
    return edit


def _dup(doc):
    doc["steps"][3]["id"] = doc["steps"][0]["id"]


def _extra_top(doc):
    doc["extra"] = 1


CASES = {
    "not-json": lambda doc: "{not json",
    "not-an-object": lambda doc: "[]",
    "steps-not-a-list": lambda doc: json.dumps({"steps": {}}),
    "extra-top-level-key": _extra_top,
    "missing-key": _drop("actor"),
    "unknown-key": _set("colour", "red"),
    "duplicate-id": _dup,
    "id-with-capital": _set("id", "Merge-Plan"),
    "id-with-underscore": _set("id", "merge_plan"),
    "id-with-double-dash": _set("id", "merge--plan"),
    "empty-boxes": _set("boxes", []),
    "bad-lane": _set("lane", "deploy"),
    "bad-actor": _set("actor", "robot"),
    "bad-strip": _set("strip", "sometimes"),
    "bad-stage": _set("stage", "deployed"),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_invalid_list_is_exit_2_with_nothing_on_stdout(case, tmp_path, capsys):
    p = _mutated(tmp_path, CASES[case])
    for extra in ((), ("--format", "json")):
        rc, out, err = _run_list(p, *extra, capsys=capsys)
        assert rc == 2
        assert out == ""
        assert len(err.strip().splitlines()) == 1


def test_the_error_names_the_entry(tmp_path, capsys):
    p = _mutated(tmp_path, _set("lane", "deploy"))
    _, _, err = _run_list(p, capsys=capsys)
    assert "merge-plan" in err


def test_stage_names_equal_fleet_plans():
    plan = _load("fleet_plan_for_stage_names", ROOT / "bin" / "fleet-plan")
    assert tuple(steps_mod.STAGE_NAMES) == tuple(plan.STAGE_NAMES)


def _diagram_boxes(path):
    """step id -> [(title, actor mark)] in drawing order, read from the SVG text."""
    boxes = {}
    cur = None
    for el in ET.parse(path).getroot().iter():
        tag = el.tag.replace(SVG, "")
        if tag == "rect":
            cur = None
            if "data-step" in el.attrib:
                cur = (el.attrib["data-step"], {})
                boxes.setdefault(cur[0], []).append(cur[1])
        elif tag == "text" and cur is not None:
            cls = el.attrib.get("class", "")
            if cls in ("actA", "actM", "actH"):
                cur[1]["actor"] = {"actA": "agent", "actM": "mechanical", "actH": "human"}[cls]
            elif cls == "h":
                cur[1]["title"] = el.text
                cur = None
    return boxes


def test_diagram_boxes_are_the_list():
    steps = json.loads(LIST.read_text())["steps"]
    drawn = _diagram_boxes(DIAGRAM)
    assert set(drawn) == {s["id"] for s in steps}
    for s in steps:
        assert [b["title"] for b in drawn[s["id"]]] == s["boxes"], s["id"]
        assert [b["actor"] for b in drawn[s["id"]]] == [s["actor"]] * len(s["boxes"]), s["id"]


def test_generator_reproduces_the_committed_diagram(tmp_path):
    tree = tmp_path / "tree"
    (tree / "docs" / "diagrams").mkdir(parents=True)
    (tree / "config").mkdir()
    shutil.copy(GENERATOR, tree / "docs" / "diagrams")
    shutil.copy(LIST, tree / "config")
    r = subprocess.run([sys.executable, str(tree / "docs" / "diagrams" / GENERATOR.name)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert (tree / "docs" / "diagrams" / DIAGRAM.name).read_bytes() == DIAGRAM.read_bytes()


def _generator_tree(tmp_path, edit):
    tree = tmp_path / "tree"
    (tree / "docs" / "diagrams").mkdir(parents=True)
    (tree / "config").mkdir()
    shutil.copy(GENERATOR, tree / "docs" / "diagrams")
    doc = json.loads(LIST.read_text())
    edit(doc)
    (tree / "config" / "dispatch-steps.json").write_text(json.dumps(doc))
    return tree


def test_generator_refuses_a_list_step_with_no_box(tmp_path):
    tree = _generator_tree(tmp_path, lambda d: d["steps"].append(
        {"id": "brand-new", "label": "New", "boxes": ["New"], "lane": "plan", "actor": "agent",
         "strip": "always", "stage": None}))
    r = subprocess.run([sys.executable, str(tree / "docs" / "diagrams" / GENERATOR.name)],
                       capture_output=True, text=True)
    assert r.returncode == 1 and "brand-new" in r.stderr


def test_generator_refuses_a_box_the_list_lacks(tmp_path):
    tree = _generator_tree(tmp_path, lambda d: d["steps"].pop(0))
    r = subprocess.run([sys.executable, str(tree / "docs" / "diagrams" / GENERATOR.name)],
                       capture_output=True, text=True)
    assert r.returncode == 1 and "planning" in r.stderr


@pytest.mark.skip(reason="compares with the internal docs site's copy, which the public cut omits")
def test_docsite_copy_is_the_diagram():
    assert DOCSITE.read_bytes() == DIAGRAM.read_bytes()
