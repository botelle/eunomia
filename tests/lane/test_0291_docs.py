# Blackbox checks of plan 0291's documents (D3): the text they must hold.

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PLAN_STEPS = ROOT / 'docs' / 'plan-steps.md'
DECLARED = ROOT / 'docs' / 'declared-behaviour' / 'fleet-steps.md'

SENTENCE = ('A followed change reports one line. `fleet-steps show` is the authority. '
            'Where the two differ, `show` is right.')

# Every source and arrival D2's table names.
D2_NAMES = [
    'branch--', 'lane--', 'triage--', 'events.jsonl', 'plan_review_job', 'pull_request',
    'start', 'routed', 'implementer-start', 'verified', 'unverified', 'ci-waiting',
    'ci-resolved', 'review-dispatch', 'review-approved', 'review-stopped', 'steward-end',
    'meeting-done', 'meeting-refused', 'gate-start', 'bundle', 'refused', 'spawn',
    'result', 'spawn-exit', 'defect-issue-create', 'undetermined-issue-create',
    'plan-blocked',
]


def flat(text):
    return ' '.join(text.split())


@pytest.mark.covers('D3')
def test_plan_steps_holds_the_authority_sentence():
    assert SENTENCE in flat(PLAN_STEPS.read_text())


@pytest.mark.covers('D2', 'D3')
def test_plan_steps_holds_the_table_of_d2():
    text = PLAN_STEPS.read_text()
    assert [name for name in D2_NAMES if name not in text] == []


@pytest.mark.covers('D3')
def test_declared_behaviour_declares_follow():
    text = DECLARED.read_text()
    assert '`follow` arrives with plan 0291' not in flat(text)
    wanted = ('follow', '--since', 'events.jsonl', 'fleet.db', 'work/logs', 'pull_request')
    assert [word for word in wanted if word not in text] == []
