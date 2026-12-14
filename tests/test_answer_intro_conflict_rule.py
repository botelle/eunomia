"""Plan 0272 D4: the resumed prompt gives one rule for a conflict."""
import importlib.machinery
import importlib.util
from pathlib import Path

BIN = Path(__file__).resolve().parent.parent / "bin"


def _orch():
    loader = importlib.machinery.SourceFileLoader("orch_intro", str(BIN / "orchestrator"))
    spec = importlib.util.spec_from_loader("orch_intro", loader)
    m = importlib.util.module_from_spec(spec)
    loader.exec_module(m)
    return m


def test_answer_intro_has_one_conflict_rule():
    m = _orch()
    assert "say so in the pull request thread" not in m.ANSWER_INTRO
    assert m.ANSWER_INTRO.startswith(m.ANSWER_PLAN_FIRST)
    assert "stop with a new `plan-question` for the owner" in m.ANSWER_INTRO
