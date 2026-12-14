"""Plan 0274 definition of done: the plan is `done` in the same pull request."""
import pytest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PLAN = ROOT / "plans" / "0274-ci-and-status-checks-fail-closed.md"


def _front_matter():
    lines = PLAN.read_text(encoding="utf-8").splitlines()
    assert lines and lines[0].strip() == "---", "no front matter"
    end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    return lines[1:end]


@pytest.mark.skip(reason="asserts on the private fleet's plan history, which the public cut omits")
def test_plan_status_is_done():
    statuses = [line.split(":", 1)[1].strip()
                for line in _front_matter() if line.startswith("status:")]
    assert statuses == ["done"], statuses
