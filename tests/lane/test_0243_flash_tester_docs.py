"""Plan 0243, D2: the operational docs describe sub-antigravity-flash as a tester."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
FLASH = "sub-antigravity-flash"
BARE_ANTIGRAVITY = re.compile(r"sub-antigravity(?!-flash)")
GATE3 = "has no entry in this program's adapter table"
CAP_REFUSAL = "lane_run_cap does not name"


def _read(name):
    path = DOCS / name
    assert path.is_file(), f"{path} is missing"
    return path.read_text(encoding="utf-8").replace("\u2019", "'").replace("`", "")


def _flat(text):
    return re.sub(r"\s+", " ", text)


def _blocks(text):
    return [_flat(b) for b in re.split(r"\n\s*\n", text) if b.strip()]


@pytest.mark.covers("D2")
def test_test_lane_doc_lists_flash():
    assert FLASH in _read("test-lane.md")


@pytest.mark.covers("D2")
def test_test_lane_doc_says_flash_shares_antigravity_adapter():
    blocks = [b for b in _blocks(_read("test-lane.md")) if FLASH in b]
    assert any(
        BARE_ANTIGRAVITY.search(b)
        and "adapter" in b.lower()
        and ("shar" in b.lower() or "same" in b.lower())
        for b in blocks
    ), "no passage naming sub-antigravity-flash says it shares sub-antigravity's adapter"


@pytest.mark.covers("D2")
def test_per_repo_models_says_flash_can_hold_tester():
    blocks = [b for b in _blocks(_read("per-repo-models.md")) if FLASH in b]
    assert any("tester" in b for b in blocks), "sub-antigravity-flash is never named alongside tester"


@pytest.mark.covers("D2")
def test_per_repo_models_names_the_gate3_refusal():
    text = _flat(_read("per-repo-models.md"))
    assert "fleet-models set" in text
    assert GATE3 in text


@pytest.mark.covers("D2")
def test_per_repo_models_names_the_cap_refusal():
    text = _flat(_read("per-repo-models.md"))
    assert CAP_REFUSAL in text
