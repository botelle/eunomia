"""Plan 0222: the `plan-question` event carries `why` and `options` beside
the question, so a client that reads the event (intakebot, and through it the
owner's Intakeapp inbox) can show why the question matters and offer one
button per option, without reading the forge thread (intakebot plan 0015).

Reuses tests/test_orchestrator_question.py's harness: the session, forge and
`_go` helper are unchanged by this plan, only the event `handle_plan_question`
emits.
"""
import importlib.machinery
import importlib.util
import json
from pathlib import Path

import test_orchestrator_question as Q
import test_orchestrator_session as S

BIN = Path(__file__).resolve().parent.parent / "bin"


def test_a_valid_question_emits_why_and_options_verbatim(tmp_path):
    mod, calls, forge, rc = Q._go(
        tmp_path, "pushed.\n" + Q._block(Q.GOOD), [S._pull(n=5)])
    assert rc == 1
    d, = [e[2] for e in calls["emit"] if e[0] == "plan-question"]
    assert d["why"] == Q.GOOD["why"]
    assert d["options"] == Q.GOOD["options"]


def test_a_question_with_no_options_key_emits_an_empty_list(tmp_path):
    no_opts = {k: v for k, v in Q.GOOD.items() if k != "options"}
    mod, calls, forge, rc = Q._go(
        tmp_path, Q._block(no_opts), [S._pull(n=5)])
    assert rc == 1
    d, = [e[2] for e in calls["emit"] if e[0] == "plan-question"]
    assert d["options"] == []


def test_a_question_carrying_a_secret_emits_no_plan_question_event(tmp_path):
    mod, calls, forge, rc = Q._go(
        tmp_path, Q._block(dict(Q.GOOD, question=f"is {S.TOKEN} right?")),
        [S._pull(n=5)])
    assert [e[0] for e in calls["emit"]] == ["plan-failed"]
    assert "plan-question" not in [e[0] for e in calls["emit"]]
    assert S.TOKEN not in json.dumps(calls["emit"])


# ------------------------------------------------- bin/fleet-events pass-through
def _load_fleet_events(fleet_dir):
    spec = importlib.util.spec_from_loader(
        "fleet-events",
        importlib.machinery.SourceFileLoader("fleet-events", str(BIN / "fleet-events")))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.FLEET_DIR = fleet_dir
    mod.EVENTS = fleet_dir / "events.jsonl"
    return mod


def test_fleet_events_json_passes_through_why_and_options(tmp_path, capsys):
    fleet_dir = tmp_path / "fleet"
    fleet_dir.mkdir()
    event = {"ts": "2026-08-23T21:00:00Z", "actor": "orch-test",
              "type": "plan-question", "repo": "operator/demo", "pr": None,
              "sha": None, "lease": None,
              "detail": {"plan": "0042-a-feature", "question_id": "q-1",
                         "section": "3. Boundaries", "question": "Which table?",
                         "blocking": True, "where": {"pr": 5},
                         "why": "two tables fit", "options": ["a", "b"]}}
    with (fleet_dir / "events.jsonl").open("w") as fh:
        fh.write(json.dumps(event) + "\n")
    mod = _load_fleet_events(fleet_dir)
    rc = mod.main(["--type", "plan-question", "--json"])
    out = capsys.readouterr().out
    line, = [json.loads(l) for l in out.splitlines()]
    assert rc == 0
    assert line["detail"]["why"] == "two tables fit"
    assert line["detail"]["options"] == ["a", "b"]
