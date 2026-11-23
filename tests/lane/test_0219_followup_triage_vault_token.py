from pathlib import Path
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
FLEET_FOLLOWUPS = REPO_ROOT / "bin" / "fleet-followups"
DOCS_FOLLOWUPS = REPO_ROOT / "docs" / "followups.md"


@pytest.mark.covers("D3")
def test_docs_followups_describes_vault_token_and_log() -> None:
    assert DOCS_FOLLOWUPS.is_file(), "docs/followups.md must exist"
    content = DOCS_FOLLOWUPS.read_text(encoding="utf-8")
    assert "FLEET_CLAUDE_TOKEN_CMD" in content
    assert "followups.log" in content
    assert "keychain" in content.lower()


@pytest.mark.covers("D3")
def test_docs_followups_does_not_instruct_claude_auth_login() -> None:
    assert DOCS_FOLLOWUPS.is_file(), "docs/followups.md must exist"
    content = DOCS_FOLLOWUPS.read_text(encoding="utf-8")
    assert "claude auth login" not in content


@pytest.mark.covers()
def test_fleet_followups_cli_triage_options_match_contract() -> None:
    top_help = subprocess.run(
        [sys.executable, str(FLEET_FOLLOWUPS), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert top_help.returncode == 0
    assert "triage" in top_help.stdout

    triage_help = subprocess.run(
        [sys.executable, str(FLEET_FOLLOWUPS), "triage", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert triage_help.returncode == 0
    assert "--repos-conf" in triage_help.stdout
    assert "--conf" in triage_help.stdout


@pytest.mark.covers()
def test_fleet_followups_triage_rejects_unknown_flag_with_exit_2() -> None:
    res = subprocess.run(
        [sys.executable, str(FLEET_FOLLOWUPS), "triage", "--unknown-flag"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 2
