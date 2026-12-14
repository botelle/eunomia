"""Plan 0272's definition of done, as seen from the repository tree.

The steward's behaviour (unfreeze handling, frozen_note, acked_ids) is only
reachable through a live forge thread, which no declared harness entry point
fakes; see the lane's gaps. What is observable here is the plan's own
status, the files its DoD names, and that the touched programs still parse.
"""
import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PLAN = ROOT / 'plans' / '0272-only-the-owner-instructs-the-fleet.md'


def _frontmatter(text):
    assert text.startswith('---\n'), 'plan has no front matter'
    end = text.index('\n---\n', 4)
    return text[4:end].splitlines()


def _field(lines, key):
    return [line.split(':', 1)[1].strip() for line in lines
            if line.startswith(key + ':')]


@pytest.mark.skip(reason="asserts on the private fleet's plan history, which the public cut omits")
def test_plan_is_marked_done():
    lines = _frontmatter(PLAN.read_text(encoding='utf-8'))
    assert _field(lines, 'id') == ['0272-only-the-owner-instructs-the-fleet']
    assert _field(lines, 'status') == ['done']


@pytest.mark.parametrize('rel', [
    'bin/orchestrator',
    'bin/fleetlib.py',
    'tests/test_orchestrator_steward.py',
    'tests/test_answer_intro_conflict_rule.py',
    'docs/declared-behaviour/orchestrator.md',
])
def test_declared_paths_exist(rel):
    assert (ROOT / rel).is_file(), rel


@pytest.mark.parametrize('rel', ['bin/orchestrator', 'bin/fleetlib.py'])
def test_touched_programs_parse(rel):
    source = (ROOT / rel).read_text(encoding='utf-8')
    ast.parse(source, filename=rel)


def test_orchestrator_stays_declared():
    text = (ROOT / 'docs' / 'declared-behaviour' / 'orchestrator.md').read_text(encoding='utf-8')
    assert '### bin/orchestrator' in text
    heading = text.index('### bin/orchestrator')
    assert text[heading:].split('\n', 3)[2].strip() == 'declared'
