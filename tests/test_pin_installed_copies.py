"""fleet-pin-advance's installed-copies check (plan 0246): a pin that
advances past a file installed as root from it is paged once, with the
files named -- and it never installs, copies or sudos anything itself.

Reuses `_load` from test_pin_advance.py so this suite loads the same module
with `watch.notify` stubbed to a recorder, exactly like that file's own
tests, rather than restating the import dance.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_pin_advance import _load  # noqa: E402


def _pin(tmp_path, files):
    """A real (tiny) git repo holding `files` -- {rel: content} -- so the
    `differ` page's short commit is a real HEAD, not a stub."""
    pin = tmp_path / "pin"
    pin.mkdir()
    for rel, content in files.items():
        p = pin / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    subprocess.run(["git", "init", "-q", str(pin)], check=True)
    subprocess.run(["git", "-C", str(pin), "config", "user.email", "t@t"], check=True)
    subprocess.run(["git", "-C", str(pin), "config", "user.name", "t"], check=True)
    subprocess.run(["git", "-C", str(pin), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(pin), "commit", "-qm", "one"], check=True)
    return pin


def _installed(tmp_path, files):
    d = tmp_path / "installed"
    for rel, content in files.items():
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    return d


def _rows(pin, installed, names):
    return [{"pin": str(pin), "rel": name, "installed": str(installed / name)}
           for name in names]


def _mod(tmp_path):
    mod = _load(tmp_path / "fleet")
    return mod


# --- equal pairs -------------------------------------------------------

def test_all_pairs_equal_no_page_and_state_records_empty_list(tmp_path):
    pin = _pin(tmp_path, {"a": "one\n", "b": "two\n"})
    installed = _installed(tmp_path, {"a": "one\n", "b": "two\n"})
    mod = _mod(tmp_path)
    rows = _rows(pin, installed, ["a", "b"])
    mod.check_installed_copies(mod._by_pin(rows))
    assert mod.notify_calls == []
    st = json.loads(mod._installed_state_path(str(pin)).read_text())
    assert st["differing"] == []


def test_equal_from_the_start_never_paged_no_match_again_page(tmp_path):
    pin = _pin(tmp_path, {"a": "one\n"})
    installed = _installed(tmp_path, {"a": "one\n"})
    mod = _mod(tmp_path)
    rows = _rows(pin, installed, ["a"])
    mod.check_installed_copies(mod._by_pin(rows))
    mod.check_installed_copies(mod._by_pin(rows))
    assert mod.notify_calls == []


# --- one file differs, then a second, then equal again -----------------

def test_one_file_differs_pages_once_then_pages_nothing_on_a_second_run(tmp_path):
    pin = _pin(tmp_path, {"a": "pin\n", "b": "two\n"})
    installed = _installed(tmp_path, {"a": "old\n", "b": "two\n"})
    mod = _mod(tmp_path)
    rows = _rows(pin, installed, ["a", "b"])

    mod.check_installed_copies(mod._by_pin(rows))
    assert len(mod.notify_calls) == 1
    title, body, _label = mod.notify_calls[0]
    assert title == "Installed files are behind their pin"
    assert str(pin) in body
    assert str(installed / "a") in body

    mod.check_installed_copies(mod._by_pin(rows))
    assert len(mod.notify_calls) == 1, "an unchanged list must not page again"


def test_a_second_file_then_differs_too_pages_again_listing_both(tmp_path):
    pin = _pin(tmp_path, {"a": "pin\n", "b": "pin\n"})
    installed = _installed(tmp_path, {"a": "old\n", "b": "pin\n"})
    mod = _mod(tmp_path)
    rows = _rows(pin, installed, ["a", "b"])
    mod.check_installed_copies(mod._by_pin(rows))
    assert len(mod.notify_calls) == 1

    (installed / "b").write_text("still old\n")  # pin now differs here too
    mod.check_installed_copies(mod._by_pin(rows))
    assert len(mod.notify_calls) == 2
    body = mod.notify_calls[1][1]
    assert str(installed / "a") in body and str(installed / "b") in body


def test_files_made_equal_again_sends_one_match_again_page(tmp_path):
    pin = _pin(tmp_path, {"a": "pin\n"})
    installed = _installed(tmp_path, {"a": "old\n"})
    mod = _mod(tmp_path)
    rows = _rows(pin, installed, ["a"])
    mod.check_installed_copies(mod._by_pin(rows))
    assert len(mod.notify_calls) == 1

    (installed / "a").write_text("pin\n")        # now matches
    mod.check_installed_copies(mod._by_pin(rows))
    assert len(mod.notify_calls) == 2
    assert mod.notify_calls[1][0] == "Installed files match their pin again"

    mod.check_installed_copies(mod._by_pin(rows))
    assert len(mod.notify_calls) == 2, "nothing further once settled"


# --- missing / unreadable, and no digest in the page --------------------

def test_a_missing_file_and_an_unreadable_file_are_each_listed_with_their_word(tmp_path):
    pin = _pin(tmp_path, {"a": "pin\n", "b": "pin\n"})
    installed = _installed(tmp_path, {"a": "pin\n", "b": "pin\n"})
    (installed / "a").unlink()
    (installed / "b").chmod(0o000)
    mod = _mod(tmp_path)
    rows = _rows(pin, installed, ["a", "b"])
    try:
        mod.check_installed_copies(mod._by_pin(rows))
    finally:
        (installed / "b").chmod(0o644)
    assert len(mod.notify_calls) == 1
    body = mod.notify_calls[0][1]
    assert f"{installed / 'a'} (missing)" in body
    assert f"{installed / 'b'} (unreadable)" in body
    assert "sha256" not in body.lower()
    import hashlib
    digest = hashlib.sha256(b"pin\n").hexdigest()
    assert digest not in body


# --- twelve differing files: ten listed, then "and N more" --------------

def test_twelve_differing_files_lists_ten_then_and_n_more(tmp_path):
    names = [f"f{i}" for i in range(12)]
    pin = _pin(tmp_path, {n: "pin\n" for n in names})
    installed = _installed(tmp_path, {n: "old\n" for n in names})
    mod = _mod(tmp_path)
    rows = _rows(pin, installed, names)
    mod.check_installed_copies(mod._by_pin(rows))
    assert len(mod.notify_calls) == 1
    body = mod.notify_calls[0][1]
    assert "and 2 more" in body
    listed = sum(1 for n in names if str(installed / n) in body)
    assert listed == 10


# --- a failed delivery is retried, never silently dropped ---------------

def test_a_failed_delivery_is_retried_next_run_for_the_same_list(tmp_path):
    pin = _pin(tmp_path, {"a": "pin\n"})
    installed = _installed(tmp_path, {"a": "old\n"})
    mod = _mod(tmp_path)
    rows = _rows(pin, installed, ["a"])

    attempts = []

    def flaky(title, body, label=None):
        attempts.append(1)
        return len(attempts) > 1       # first call fails, second succeeds

    mod.watch.notify = flaky
    mod.check_installed_copies(mod._by_pin(rows))
    assert len(attempts) == 1
    mod.check_installed_copies(mod._by_pin(rows))
    assert len(attempts) == 2, "a failed page must be retried, not swallowed"
    mod.check_installed_copies(mod._by_pin(rows))
    assert len(attempts) == 2, "once delivered, the flag must stick"


# --- one pin's state-write failure must not abort the rest --------------

def test_a_state_write_failure_on_one_pin_does_not_abort_the_rest(tmp_path, capsys):
    """A regression this reviewer caught in round 2: `_save_installed_state`
    raising `OSError` (a full disk, an unwritable state dir) used to
    propagate straight out of `check_installed_copies`, so a pin earlier in
    sort order that failed to persist its state silently stopped every pin
    after it from even being compared."""
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    pin_a = _pin(tmp_path / "a", {"a": "pin\n"})
    installed_a = _installed(tmp_path / "a", {"a": "old\n"})
    pin_b = _pin(tmp_path / "b", {"b": "pin\n"})
    installed_b = _installed(tmp_path / "b", {"b": "old\n"})
    mod = _mod(tmp_path)
    rows = _rows(pin_a, installed_a, ["a"]) + _rows(pin_b, installed_b, ["b"])

    real_save = mod._save_installed_state

    def flaky_save(pin, st):
        if pin == str(pin_a):
            raise OSError("no space left on device")
        return real_save(pin, st)

    mod._save_installed_state = flaky_save
    mod.check_installed_copies(mod._by_pin(rows))

    # pin_a's page went out (notify happens before the failed save) but its
    # state never persisted, so it still shows as un-paged on disk --
    # pin_b's page also went out and DID persist, unaffected by pin_a's
    # failure earlier in sort order.
    assert len(mod.notify_calls) == 2
    assert not mod._installed_state_path(str(pin_a)).exists()
    assert mod._installed_state_path(str(pin_b)).exists()
    err = capsys.readouterr().err
    assert str(pin_a) in err and "OSError" in err


# --- a pin path that is not a directory: no page, one stdout line -------

def test_a_pin_path_that_is_not_a_directory_is_skipped_not_paged(tmp_path, capsys):
    missing_pin = str(tmp_path / "no-such-pin")
    installed = _installed(tmp_path, {"a": "x\n"})
    mod = _mod(tmp_path)
    rows = _rows(missing_pin, installed, ["a"])
    mod.check_installed_copies(mod._by_pin(rows))
    assert mod.notify_calls == []
    out = capsys.readouterr().out
    assert missing_pin in out and len(out.strip().splitlines()) == 1
    assert not mod._installed_state_path(missing_pin).exists()


# --- --dry-run prints the would-be page and writes no state file --------

def test_dry_run_prints_the_would_be_page_and_writes_no_state_file(tmp_path, capsys):
    pin = _pin(tmp_path, {"a": "pin\n"})
    installed = _installed(tmp_path, {"a": "old\n"})
    mod = _mod(tmp_path)
    rows = _rows(pin, installed, ["a"])
    mod.check_installed_copies(mod._by_pin(rows), dry_run=True)
    assert mod.notify_calls == []
    out = capsys.readouterr().out
    assert "DRY-RUN" in out and "Installed files are behind their pin" in out
    assert not mod._installed_state_path(str(pin)).exists()


# --- config parsing: one malformed-file case per DoD row ----------------

def _write_conf(tmp_path, text):
    p = tmp_path / "installed-copies.conf"
    p.write_text(text)
    return p


def test_a_well_formed_conf_parses_in_order(tmp_path):
    mod = _mod(tmp_path)
    conf = _write_conf(tmp_path, (
        "# comment\n\n"
        "/pin a /installed/a\n"
        "/pin b/c /installed/b\n"
    ))
    rows = mod.load_installed_copies(conf)
    assert rows == [
        {"pin": "/pin", "rel": "a", "installed": "/installed/a"},
        {"pin": "/pin", "rel": "b/c", "installed": "/installed/b"},
    ]


@pytest.mark.parametrize("line,fragment", [
    ("/pin a\n", "installed-copies.conf:1"),               # too few fields
    ("/pin a installed/b\n", "installed-copies.conf:1"),    # installed not absolute
    ("/pin ../a /installed/b\n", "installed-copies.conf:1"),  # .. in the file
    ("/pin a /installed/b\n/pin c /installed/b\n", "installed-copies.conf:2"),  # dup
])
def test_a_malformed_or_duplicate_row_refuses_the_whole_file_naming_the_line(
        tmp_path, line, fragment):
    mod = _mod(tmp_path)
    conf = _write_conf(tmp_path, line)
    with pytest.raises(mod.InstalledCopiesConfigError) as exc:
        mod.load_installed_copies(conf)
    assert fragment in str(exc.value)


def test_a_relative_pin_path_is_refused(tmp_path):
    mod = _mod(tmp_path)
    conf = _write_conf(tmp_path, "pin a /installed/b\n")
    with pytest.raises(mod.InstalledCopiesConfigError):
        mod.load_installed_copies(conf)


# --- the shipped config ---------------------------------------------------

def test_the_shipped_config_parses_and_every_pin_path_is_the_agent_pin(tmp_path):
    mod = _mod(tmp_path)
    rows = mod.load_installed_copies(mod.INSTALLED_COPIES_CONF)
    assert rows
    assert all(r["pin"] == "/Users/operator/agent" for r in rows)
