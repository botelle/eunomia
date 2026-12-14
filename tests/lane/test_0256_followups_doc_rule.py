# Blackbox checks of plan 0256's D3 on docs/followups.md: the old blanket
# refusal is gone, and the doc states the talos-evidence rule and how a
# harness becomes eligible.
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / 'docs' / 'followups.md'


def _text():
    assert DOC.is_file(), 'docs/followups.md is missing'
    return re.sub(r'\s+', ' ', DOC.read_text(encoding='utf-8')).lower()


@pytest.mark.covers('D3')
def test_blanket_non_claude_refusal_sentence_is_gone():
    assert 'a non-claude runner is refused' not in _text()


@pytest.mark.covers('D3')
@pytest.mark.parametrize('harness', ['codex', 'muse', 'antigravity'])
def test_doc_names_each_eligible_harness(harness):
    assert harness in _text()


@pytest.mark.covers('D3')
def test_doc_ties_eligibility_to_talos_probe_evidence():
    text = _text()
    assert 'talos' in text
    assert 'probe' in text
    assert 'evidence' in text
    assert 'install' in text


@pytest.mark.covers('D3')
def test_doc_keeps_local_runner_refusal():
    text = _text()
    assert 'local' in text
    assert 'refuse' in text
