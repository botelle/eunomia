"""plan 0253: when a dispatch stops with "no verified marked PR: ...", the
page and the `plan-failed` event quote the implementer's own final message
(`said`), redacted and cut to one line. The stop's `reason` itself never
changes by one character — mopsus classifies `reason` by pattern, and free
text from a session could match a class nobody asked for.

Two layers:
  - `session_said()` directly, against a `Session` built the way
    `_spawn_session` builds one — exercises every content shape (empty,
    multiline, a credential, the no-result-record fallback, both the Claude
    and the codex writer reader) with no subprocess at all.
  - `bin/orchestrator`'s own `main()`, run in-process against a real fake
    `claude` on PATH, reusing tests/test_orchestrator_session.py's harness
    (`_mod`/`_lease`/`_wire`/`_run`/`_fake_claude`) with `notify`/`emit`/
    `verify_marked_pr`/`review_loop`/`steward` replaced by recorders — proves
    the one call site that passes `said=` is wired, and that every stop
    above it (timeout, credential, backend error) never does.
"""
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "bin"


def _load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


# The harness that spawns a real fake `claude`, calls the real `main()` in
# process, and stubs notify/emit/verify_marked_pr/review_loop/steward.
S = _load("orch_session_for_said", ROOT / "tests" / "test_orchestrator_session.py")

# A standalone load for the fast, no-subprocess tests of session_said()/_stop()
# directly — this module never reads the environment at import time.
orch = _load("orchestrator_for_said", BIN / "orchestrator")

# A Forgejo PAT shape (40 hex, no prefix) — the one credential this fleet's
# implementer actually holds, and the one shape no FINDINGS pattern matches
# (only PARANOID's long-hex does). Same value used in test_orchestrator_session.py.
HEX_SECRET = "b17c0ffee5a9d3e2f10ab4c96d7e8f0123456789"


@pytest.fixture(autouse=True)
def _restore_environ():
    """S._mod()/S._load() mutate os.environ to build a module for a test — give
    it back afterwards, or a later test file's own `git`/env reads see it."""
    saved = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(saved)


def _write_transcript(path, raw_text):
    """What write_transcript() leaves on disk for `raw_text` — redacted, as one
    block, with the same redactor session_said() re-applies to `result`."""
    clean, _ = orch.redact_transcript(raw_text)
    path.write_text(clean, encoding="utf-8")
    return clean


def _result_record(text):
    return json.dumps({"type": "result", "subtype": "success", "is_error": False,
                       "result": text})


# ------------------------------------------------------- session_said() itself
def test_a_real_final_message_is_quoted(tmp_path):
    raw = _result_record("Blocked: needs sudo")
    path = tmp_path / "t.log"
    _write_transcript(path, raw)
    session = orch.Session(0, False, str(path), [], 5, 1,
                           result=orch.read_result_text(raw))
    assert orch.session_said(session) == "Blocked: needs sudo"


def test_no_session_says_nothing():
    assert orch.session_said(None) is None


@pytest.mark.parametrize("result", [None, ""])
def test_an_empty_or_missing_message_says_nothing(tmp_path, result):
    path = tmp_path / "t.log"
    _write_transcript(path, "")
    session = orch.Session(0, False, str(path), [], 5, 1, result=result)
    assert orch.session_said(session) is None


def test_the_no_result_record_fallback_is_not_a_sentence(tmp_path):
    """A session killed before it wrote a `result` record: `read_result_text`
    returns the WHOLE raw transcript, which is what got killed mid-tool-call —
    not a final message, so nothing is quoted."""
    raw = "some earlier tool output\nKilled\n"
    result = orch.read_result_text(raw)
    assert result == raw, "the reader's own fallback, pinned so this test fails " \
                          "loudly if that reader ever changes shape"
    path = tmp_path / "t.log"
    _write_transcript(path, raw)
    session = orch.Session(137, False, str(path), [], 5, 1, result=result)
    assert orch.session_said(session) is None


def test_a_stream_json_result_with_no_result_field_is_empty_not_the_transcript(tmp_path):
    """A `result` record exists but carries no `result` key (plan 0010's own
    pinned shape, test_orchestrator_session.py's byte-for-byte test): the
    reader returns "", and "" says nothing — never the raw record either."""
    raw = json.dumps({"type": "result", "is_error": False})
    result = orch.read_result_text(raw)
    assert result == ""
    path = tmp_path / "t.log"
    _write_transcript(path, raw)
    session = orch.Session(0, False, str(path), [], 5, 1, result=result)
    assert orch.session_said(session) is None


def test_a_long_multiline_message_is_one_line_of_300_ending_in_ellipsis(tmp_path):
    msg = "the first line explains it.\nand then it keeps going on, " * 40
    assert len(msg) > 1000
    raw = _result_record(msg)
    path = tmp_path / "t.log"
    _write_transcript(path, raw)
    session = orch.Session(0, False, str(path), [], 5, 1,
                           result=orch.read_result_text(raw))
    said = orch.session_said(session)
    assert "\n" not in said
    assert len(said) == 300 and said.endswith("…")


def test_a_short_message_is_not_padded_or_cut(tmp_path):
    raw = _result_record("too short to cut")
    path = tmp_path / "t.log"
    _write_transcript(path, raw)
    session = orch.Session(0, False, str(path), [], 5, 1,
                           result=orch.read_result_text(raw))
    assert orch.session_said(session) == "too short to cut"


def test_a_bare_hex_secret_is_redacted_not_quoted(tmp_path):
    msg = f"here is a value {HEX_SECRET} trailing"
    raw = _result_record(msg)
    path = tmp_path / "t.log"
    _write_transcript(path, raw)
    session = orch.Session(0, False, str(path), [], 5, 1,
                           result=orch.read_result_text(raw))
    said = orch.session_said(session)
    assert HEX_SECRET not in said
    assert "[redacted:long-hex]" in said


def test_a_token_assignment_is_redacted_not_quoted(tmp_path):
    msg = "token: abcdefgh12345678 is what you need"
    raw = _result_record(msg)
    path = tmp_path / "t.log"
    _write_transcript(path, raw)
    session = orch.Session(0, False, str(path), [], 5, 1,
                           result=orch.read_result_text(raw))
    said = orch.session_said(session)
    assert "abcdefgh12345678" not in said
    assert "[redacted:assignment]" in said


def test_a_secret_straddling_character_300_is_still_fully_redacted(tmp_path):
    """Redaction runs on the WHOLE message before the cut. A cut applied first
    would split the secret so that neither half matches `long-hex`, and this
    fails loudly (`redact_transcript` instead of `redact` is the other half of
    this guarantee, and is exercised by every other test in this file)."""
    msg = ("y" * 280) + HEX_SECRET + ("z" * 40)
    assert 280 < len(msg[:320]) <= 320 and HEX_SECRET in msg[270:330]
    raw = _result_record(msg)
    path = tmp_path / "t.log"
    _write_transcript(path, raw)
    session = orch.Session(0, False, str(path), [], 5, 1,
                           result=orch.read_result_text(raw))
    said = orch.session_said(session)
    assert HEX_SECRET not in said
    assert len(said) <= 300


def test_a_codex_writers_final_answer_is_quoted(tmp_path):
    """WRITER_RESULT_READERS["openai"], decoded the way _run_writer builds
    Session.result for a codex session."""
    raw = json.dumps({"type": "item.completed",
                      "item": {"type": "agent_message",
                               "text": "Needs a human: the API key is missing"}})
    result = orch.read_codex_result(raw)
    path = tmp_path / "t.log"
    _write_transcript(path, raw)
    session = orch.Session(0, False, str(path), [], 5, 1, result=result)
    assert orch.session_said(session) == "Needs a human: the API key is missing"


def test_a_codex_transcript_with_no_agent_message_says_nothing(tmp_path):
    raw = json.dumps({"type": "item.completed", "item": {"type": "reasoning"}})
    result = orch.read_codex_result(raw)
    assert result == raw, "the codex reader's own fallback"
    path = tmp_path / "t.log"
    _write_transcript(path, raw)
    session = orch.Session(0, False, str(path), [], 5, 1, result=result)
    assert orch.session_said(session) is None


# ------------------------------------------------------------------- _stop()
class _Log:
    def __init__(self, path):
        self.path = Path(path)


def _stub(monkeypatch):
    notifications, emits = [], []
    monkeypatch.setattr(orch, "notify", lambda t, b: notifications.append((t, b)))
    monkeypatch.setattr(orch, "emit", lambda et, repo, detail: emits.append(detail))
    return notifications, emits


def test_stop_quotes_said_after_the_reason_and_before_the_log(monkeypatch):
    notifications, emits = _stub(monkeypatch)
    reason = ("no verified marked PR: no pull request with head feat/x "
             "(session exit 0)")
    rc = orch._stop("operator/demo", "0042-a-feature", "lease-1", reason,
                    _Log("/tmp/x.log"), transcript="/tmp/t.log",
                    said="Blocked: needs sudo")
    assert rc == 1
    assert emits[0]["reason"] == reason, "reason is unchanged by one character"
    assert emits[0]["said"] == "Blocked: needs sudo"
    _, body = notifications[0]
    assert body == (
        f'operator/demo 0042-a-feature: {reason} Session said: "Blocked: needs sudo" '
        '(log /tmp/x.log, transcript /tmp/t.log)')


def test_stop_with_no_said_is_todays_page_byte_for_byte(monkeypatch):
    notifications, emits = _stub(monkeypatch)
    reason = ("no verified marked PR: no pull request with head feat/x "
             "(session exit 0)")
    rc = orch._stop("operator/demo", "0042-a-feature", "lease-1", reason,
                    _Log("/tmp/x.log"), transcript="/tmp/t.log", said=None)
    assert rc == 1
    assert "said" not in emits[0]
    _, body = notifications[0]
    assert body == (f"operator/demo 0042-a-feature: {reason} "
                    "(log /tmp/x.log, transcript /tmp/t.log)")
    assert "Session said" not in body


def test_stop_called_as_every_other_site_calls_it_gets_no_said(monkeypatch):
    """Every `_stop` call site above the final one (timeout, credential
    rejection, backend error) never passes `said=` at all — proven here as
    `_stop`'s own default, since omitting the kwarg is exactly what those
    sites do."""
    notifications, emits = _stub(monkeypatch)
    rc = orch._stop("operator/demo", "0042-a-feature", "lease-1", "some other reason")
    assert rc == 1
    assert "said" not in emits[0]
    assert "Session said" not in notifications[0][1]


# --------------------------------------------------- main(), the real wiring
def test_a_claude_session_that_says_why_is_quoted_on_the_page_and_the_event(tmp_path):
    msg = "Blocked: needs sudo"
    binp = S._fake_claude(tmp_path, f"""
import sys
sys.stdin.read()
print({json.dumps(_result_record(msg))})
""")
    mod = S._mod(tmp_path, path_extra=str(binp))
    calls = S._wire(mod, verified=(
        False, "no pull request with head feat/0042-a-feature", None))
    S._lease(mod)
    assert S._run(mod) == 1
    detail = calls["emit"][0][2]
    assert detail["reason"] == (
        "no verified marked PR: no pull request with head feat/0042-a-feature "
        "(session exit 0)")
    assert detail["said"] == msg
    title, body = calls["notify"][0]
    assert body.index(detail["reason"]) < body.index(f'Session said: "{msg}"')


def test_a_resumed_run_with_no_session_gets_no_said_and_does_not_crash(tmp_path):
    mod = S._mod(tmp_path)
    S._forge_branch(tmp_path)
    calls = S._wire(mod, verified=(
        False, "no pull request with head feat/0042-a-feature", None))
    S._lease(mod)
    rc = mod.main(["--resume", "operator/demo", "plans/0042-a-feature.md", S.LEASE])
    assert rc == 1
    detail = calls["emit"][0][2]
    assert detail["reason"] == (
        "no verified marked PR: no pull request with head feat/0042-a-feature "
        "(session exit resumed)")
    assert "said" not in detail
    assert "Session said" not in calls["notify"][0][1]


def test_a_timed_out_session_with_a_final_message_gets_no_said(tmp_path):
    binp = S._fake_claude(tmp_path, """
import sys, json, time
sys.stdin.read()
print(json.dumps({"type": "result", "is_error": False, "result": "working on it"}))
sys.stdout.flush()
time.sleep(300)
""")
    mod = S._mod(tmp_path, path_extra=str(binp))
    mod.implementer_timeout_minutes = lambda *a, **k: 3.0 / 60
    calls = S._wire(mod, verified=(
        False, "no pull request with head feat/0042-a-feature", None))
    S._lease(mod)
    assert S._run(mod) == 1
    detail = calls["emit"][0][2]
    assert "timed out" in detail["reason"]
    assert "said" not in detail


def test_an_auth_rejection_on_the_first_run_gets_no_said(tmp_path):
    rec = {"type": "result", "is_error": True,
          "result": "Failed to authenticate: OAuth session expired"}
    binp = S._fake_claude(tmp_path, f"""
import sys
sys.stdin.read()
print({json.dumps(json.dumps(rec))})
sys.exit(1)
""")
    mod = S._mod(tmp_path, path_extra=str(binp))
    calls = S._wire(mod, verified=(
        False, "no pull request with head feat/0042-a-feature", None))
    S._lease(mod)
    assert S._run(mod) == 1
    detail = calls["emit"][0][2]
    assert detail["reason"].startswith(mod.CREDENTIAL_REJECTED)
    assert "said" not in detail


def test_a_backend_error_on_the_first_run_gets_no_said(tmp_path):
    binp = S._backend_claude(tmp_path)
    mod = S._mod(tmp_path, path_extra=str(binp))
    mod._forge = lambda: (None, S._Forge())
    calls = S._wire(mod, verified=(
        False, "no pull request with head feat/0042-a-feature", None))
    S._lease(mod)
    assert S._run(mod) == 1
    detail = calls["emit"][0][2]
    assert detail["reason"].startswith("session ended on a backend error")
    assert "said" not in detail
