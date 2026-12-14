"""An Auto seat (plan 0237): resolves to the qualifying tier member whose
subscription resets soonest, with a preferred member and holds when none
qualifies.

Tests use the real `complex` tier (sub-fable, sub-codex-astra, sub-codex,
sub-muse, sub-antigravity, hosted-glm-5.3, catalog order) and a fake `fleet-quota`
module (`_load_quota`), rather than a real UsageBar snapshot — `qualify`
itself is plan 0236's own module and is exercised there.
"""
import importlib.machinery
import importlib.util
import json
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "bin"

COMPLEX = ["sub-fable", "sub-codex-astra", "sub-codex", "sub-muse", "sub-antigravity",
           "hosted-glm-5.3"]


def _load(name, mod_name=None):
    mod_name = mod_name or name.replace("-", "_")
    loader = importlib.machinery.SourceFileLoader(mod_name, str(BIN / name))
    spec = importlib.util.spec_from_loader(mod_name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _fm(tmp_path, monkeypatch):
    """Plan 0264 emptied `_AUTO_LAUNCHER_PENDING` as shipped — every position
    plan 0237 named (`AUTO_POSITIONS`) is wired end to end."""
    monkeypatch.setenv("FLEET_DB", str(tmp_path / "fleet.db"))
    mod = _load("fleet-models")
    orch = mod._load_orchestrator()
    pages = []
    monkeypatch.setattr(orch, "notify",
                        lambda title, body: (pages.append((title, body)), True)[1])
    monkeypatch.setattr(mod, "_load_orchestrator", lambda: orch)
    return mod, pages


def _qualify_stub(results):
    """A fake fleet-quota module whose `qualify(repo, position, runner, now=...)`
    answers from `results[runner]` — `(qualifies, reason_or_None,
    next_reset_or_None, billing)`. A test that says nothing about
    `sub-codex-astra` gets it held: it shares `sub-codex`'s account, and those
    tests are about the other members. Any other unnamed runner is a KeyError."""
    results = {"sub-codex-astra": (False, "held", None, None), **results}

    def qualify(repo, position, runner, now=None, **kw):
        qualifies, reason, next_reset, billing = results[runner]
        if qualifies:
            out = {"qualifies": True, "next_reset": next_reset}
            if billing:
                out["billing"] = billing
            return out, 0
        return {"qualifies": False, "reason": reason, "next_reset": next_reset}, 75
    return types.SimpleNamespace(qualify=qualify,
                                 contract_path=lambda: Path("/nonexistent"))


def _dispatcher_contract(tmp_path, with_launch=True):
    path = tmp_path / "eunomia-calls.json"
    calls = [{"id": "fleet-models-reviewers", "program": "fleet-models",
             "argv": ["reviewers", "{repo}", "{position}", "--json"]}]
    if with_launch:
        calls.append({"id": "fleet-models-reviewers-launch", "program": "fleet-models",
                      "argv": ["reviewers", "{repo}", "{position}", "--json", "--launch"]})
    path.write_text(json.dumps({"v": 5, "calls": calls}))
    return path


# ---------------------------------------------------------- parsing (D1) ----


def test_parse_auto_value():
    mod = _load("fleet-models")
    assert mod.parse_auto_value("auto-complex") == ("complex", None)
    assert mod.parse_auto_value("auto-complex:sub-fable") == ("complex", "sub-fable")
    assert mod.parse_auto_value("sub-fable") is None
    assert mod.parse_auto_value(None) is None
    assert mod.is_auto_value("auto-general")


# ---------------------------------------------- set refuses unwired positions


@pytest.mark.parametrize("position", ["tester", "mediator", "followup_triage",
                                      "impl_supervisor", "test_supervisor"])
@pytest.mark.parametrize("repo", ["operator/eunomia", "default"])
def test_set_refuses_auto_at_an_unwired_position(tmp_path, monkeypatch, position, repo):
    mod, _pages = _fm(tmp_path, monkeypatch)
    con = mod.connect()
    with pytest.raises(ValueError, match=position):
        mod.set_runner(con, repo, position, "auto-complex")
    assert con.execute("SELECT COUNT(*) FROM repo_model").fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM repo_model_change").fetchone()[0] == 0


@pytest.mark.parametrize("position", ["implementer", "plan_reviewer", "code_reviewer",
                                      "style_reviewer", "lane_reviewer"])
def test_set_accepts_auto_at_every_wired_position(tmp_path, monkeypatch, position):
    mod, _pages = _fm(tmp_path, monkeypatch)
    monkeypatch.setattr(mod, "_require_launch_dispatcher", lambda position: None)
    con = mod.connect()
    ordinal, changed = mod.set_runner(con, "operator/eunomia", position, "auto-complex")
    assert changed is True


def test_auto_launcher_pending_is_empty():
    """Plan 0264's last step (D1): every position plan 0237 named
    (`AUTO_POSITIONS`) is wired end to end, as shipped — never lifted one
    position alone (0237's boundary)."""
    mod = _load("fleet-models")
    assert mod._AUTO_LAUNCHER_PENDING == set()
    assert set(mod.AUTO_POSITIONS) == {"implementer", "plan_reviewer", "code_reviewer",
                                       "style_reviewer", "lane_reviewer"}


def test_set_refuses_a_reviewer_seat_without_a_launch_dispatcher(tmp_path, monkeypatch):
    mod, _pages = _fm(tmp_path, monkeypatch)
    quota = mod._load_quota()
    monkeypatch.setattr(quota, "contract_path", lambda: tmp_path / "missing.json")
    monkeypatch.setattr(mod, "_load_quota", lambda: quota)
    con = mod.connect()
    with pytest.raises(ValueError, match="talos plan 0058"):
        mod.set_runner(con, "operator/eunomia", "code_reviewer", "auto-complex")


def test_set_accepts_a_reviewer_seat_with_a_launch_dispatcher(tmp_path, monkeypatch):
    mod, _pages = _fm(tmp_path, monkeypatch)
    quota = mod._load_quota()
    monkeypatch.setattr(quota, "contract_path", lambda: _dispatcher_contract(tmp_path))
    monkeypatch.setattr(mod, "_load_quota", lambda: quota)
    con = mod.connect()
    ordinal, changed = mod.set_runner(con, "operator/eunomia", "code_reviewer",
                                      "auto-complex")
    assert changed is True


@pytest.mark.parametrize("position", ["implementer", "plan_reviewer", "code_reviewer",
                                      "style_reviewer", "lane_reviewer"])
@pytest.mark.parametrize("repo", ["operator/eunomia", "default"])
def test_set_accepts_auto_at_every_wired_position_either_layer(tmp_path, monkeypatch,
                                                                position, repo):
    """D1's last step, as shipped (plan 0264): every position plan 0237
    named is wired end to end, at either layer, with a dispatcher that has
    the launch entry — replaces the pre-0264 refusal this same case used to
    assert."""
    mod, _pages = _fm(tmp_path, monkeypatch)
    quota = mod._load_quota()
    monkeypatch.setattr(quota, "contract_path", lambda: _dispatcher_contract(tmp_path))
    monkeypatch.setattr(mod, "_load_quota", lambda: quota)
    con = mod.connect()
    ordinal, changed = mod.set_runner(con, repo, position, "auto-complex")
    assert changed is True
    assert con.execute("SELECT COUNT(*) FROM repo_model").fetchone()[0] == 1


@pytest.mark.parametrize("position", ["tester", "mediator"])
def test_a_hand_written_auto_row_at_an_unwired_position_fails_closed(
        tmp_path, monkeypatch, position):
    """`tester` and `mediator` are not in `AUTO_POSITIONS` at all — never
    wired by plan 0264 (its boundary), so a hand-written row there still
    fails closed, same as before this plan."""
    mod, _pages = _fm(tmp_path, monkeypatch)
    con = mod.connect()
    con.execute("INSERT INTO repo_model (repo, position, ordinal, runner, disabled) "
                "VALUES ('operator/eunomia', ?, 1, 'auto-complex', 0)", (position,))
    with pytest.raises(mod.UnknownRunner, match="auto-complex"):
        mod.resolve(con, "operator/eunomia", position)


def test_set_refuses_a_preferred_runner_not_in_the_tier(tmp_path, monkeypatch):
    mod, _pages = _fm(tmp_path, monkeypatch)
    monkeypatch.setattr(mod, "_require_launch_dispatcher", lambda position: None)
    con = mod.connect()
    with pytest.raises(ValueError, match="not a member of tier"):
        mod.set_runner(con, "operator/eunomia", "code_reviewer", "auto-complex:sub-ghost")


def _deny(mod, monkeypatch, denied):
    """Make the REAL check_policy refuse `denied` (auto_members stays real)."""
    real = mod.check_policy

    def check_policy(name, position, repo, **kw):
        if name in denied:
            raise mod.PolicyRefused(f"{name} denied at {position} by test policy")
        return real(name, position, repo, **kw)
    monkeypatch.setattr(mod, "check_policy", check_policy)


def test_set_refuses_when_every_tier_member_is_policy_denied(tmp_path, monkeypatch):
    mod, _pages = _fm(tmp_path, monkeypatch)
    monkeypatch.setattr(mod, "_require_launch_dispatcher", lambda position: None)
    _deny(mod, monkeypatch, set(COMPLEX))
    con = mod.connect()
    with pytest.raises(ValueError, match="no member that qualifies.*denied at code_reviewer"):
        mod.set_runner(con, "operator/eunomia", "code_reviewer", "auto-complex")


def test_set_refuses_a_preferred_member_the_seat_cannot_start(tmp_path, monkeypatch):
    """Real auto_members: local-gemma3-12b (light tier) cannot serve a
    reviewer seat, so naming it is refused with that reason (review of
    #1725, HIGH)."""
    mod, _pages = _fm(tmp_path, monkeypatch)
    monkeypatch.setattr(mod, "_require_launch_dispatcher", lambda position: None)
    con = mod.connect()
    with pytest.raises(ValueError, match="is refused at code_reviewer#1: .*cannot serve"):
        mod.set_runner(con, "operator/eunomia", "code_reviewer",
                       "auto-light:local-gemma3-12b")


# ---------------------------------------------------- resolve_auto (D2/D3) --


def test_a_member_the_seat_cannot_start_is_skipped_not_a_crash(tmp_path, monkeypatch):
    """Real auto_members (no stub): its refusal reason is a string, and
    resolve_auto records it rather than raising (review of #1725, HIGH)."""
    mod, _pages = _fm(tmp_path, monkeypatch)
    members = [n for n, _ok, _r in mod.auto_members("light", "code_reviewer",
                                                    "operator/eunomia", 1)]
    quota = _qualify_stub({n: (True, None, "2026-12-0%dT00:00:00Z" % (i + 1), None)
                           for i, n in enumerate(members)})
    monkeypatch.setattr(mod, "_load_quota", lambda: quota)
    con = mod.connect()
    res = mod.resolve_auto(con, "operator/eunomia", "code_reviewer", 1, "light")
    assert res["runner"] is not None and res["runner"] != "local-gemma3-12b"
    assert "cannot serve" in res["skipped"]["local-gemma3-12b"]


def test_a_policy_denied_member_is_skipped_not_a_crash(tmp_path, monkeypatch):
    mod, _pages = _fm(tmp_path, monkeypatch)
    _deny(mod, monkeypatch, {"sub-codex"})
    quota = _qualify_stub({
        "sub-fable": (True, None, "2026-12-05T00:00:00Z", None),
        "sub-codex": (True, None, "2026-12-01T00:00:00Z", None),   # earliest, denied
        "sub-muse": (True, None, "2026-12-06T00:00:00Z", None),
        "sub-antigravity": (True, None, "2026-12-07T00:00:00Z", None),
        "hosted-glm-5.3": (True, None, None, "per-use"),
    })
    monkeypatch.setattr(mod, "_load_quota", lambda: quota)
    con = mod.connect()
    res = mod.resolve_auto(con, "operator/eunomia", "code_reviewer", 1, "complex")
    assert res["runner"] == "sub-fable"
    assert "denied at code_reviewer" in res["skipped"]["sub-codex"]


def test_a_subscription_member_with_no_known_reset_still_beats_per_token(
        tmp_path, monkeypatch):
    """Order keys on billing, not on whether a reset is known (review of
    #1725): `hosted-glm-5.3` sorts before `sub-…` by name, so a presence-of-
    reset key would pick it."""
    mod, _pages = _fm(tmp_path, monkeypatch)
    quota = _qualify_stub({
        "sub-fable": (False, "held", None, None),
        "sub-codex": (False, "held", None, None),
        "sub-muse": (False, "held", None, None),
        "sub-antigravity": (True, None, None, "subscription"),
        "hosted-glm-5.3": (True, None, None, "per-use"),
    })
    monkeypatch.setattr(mod, "_load_quota", lambda: quota)
    con = mod.connect()
    res = mod.resolve_auto(con, "operator/eunomia", "implementer", 1, "complex")
    assert res["runner"] == "sub-antigravity"


def test_the_soonest_reset_member_is_picked(tmp_path, monkeypatch):
    mod, _pages = _fm(tmp_path, monkeypatch)
    quota = _qualify_stub({
        "sub-fable": (True, None, "2026-12-05T00:00:00Z", None),
        "sub-codex": (True, None, "2026-12-01T00:00:00Z", None),   # earliest
        "sub-muse": (True, None, "2026-12-06T00:00:00Z", None),
        "sub-antigravity": (True, None, "2026-12-07T00:00:00Z", None),
        "hosted-glm-5.3": (True, None, None, "per-use"),
    })
    monkeypatch.setattr(mod, "_load_quota", lambda: quota)
    con = mod.connect()
    res = mod.resolve_auto(con, "operator/eunomia", "implementer", 1, "complex")
    assert res["runner"] == "sub-codex"
    assert "sub-fable" in res["skipped"]


def test_a_preferred_member_is_chosen_over_an_earlier_reset(tmp_path, monkeypatch):
    mod, _pages = _fm(tmp_path, monkeypatch)
    quota = _qualify_stub({
        "sub-fable": (True, None, "2026-12-05T00:00:00Z", None),
        "sub-codex": (True, None, "2026-12-01T00:00:00Z", None),
        "sub-muse": (True, None, "2026-12-06T00:00:00Z", None),
        "sub-antigravity": (True, None, "2026-12-07T00:00:00Z", None),
        "hosted-glm-5.3": (True, None, None, "per-use"),
    })
    monkeypatch.setattr(mod, "_load_quota", lambda: quota)
    con = mod.connect()
    res = mod.resolve_auto(con, "operator/eunomia", "implementer", 1, "complex",
                           preferred="sub-fable")
    assert res["runner"] == "sub-fable"


def test_a_preferred_member_that_does_not_qualify_is_skipped_like_any_other(
        tmp_path, monkeypatch):
    mod, _pages = _fm(tmp_path, monkeypatch)
    quota = _qualify_stub({
        "sub-fable": (False, "fable at 55% >= limit 50%", None, None),
        "sub-codex": (True, None, "2026-12-01T00:00:00Z", None),
        "sub-muse": (True, None, "2026-12-06T00:00:00Z", None),
        "sub-antigravity": (True, None, "2026-12-07T00:00:00Z", None),
        "hosted-glm-5.3": (True, None, None, "per-use"),
    })
    monkeypatch.setattr(mod, "_load_quota", lambda: quota)
    con = mod.connect()
    res = mod.resolve_auto(con, "operator/eunomia", "implementer", 1, "complex",
                           preferred="sub-fable")
    assert res["runner"] == "sub-codex"
    assert "fable at 55%" in res["skipped"]["sub-fable"]


def test_a_per_token_member_is_picked_last(tmp_path, monkeypatch):
    mod, _pages = _fm(tmp_path, monkeypatch)
    quota = _qualify_stub({
        "sub-fable": (False, "held", None, None),
        "sub-codex": (False, "held", None, None),
        "sub-muse": (False, "held", None, None),
        "sub-antigravity": (False, "held", None, None),
        "hosted-glm-5.3": (True, None, None, "per-use"),
    })
    monkeypatch.setattr(mod, "_load_quota", lambda: quota)
    con = mod.connect()
    res = mod.resolve_auto(con, "operator/eunomia", "implementer", 1, "complex")
    assert res["runner"] == "hosted-glm-5.3"


def test_a_subscription_member_is_never_beaten_by_a_per_token_one(tmp_path, monkeypatch):
    mod, _pages = _fm(tmp_path, monkeypatch)
    quota = _qualify_stub({
        "sub-fable": (True, None, "2026-12-01T00:00:00Z", None),
        "sub-codex": (False, "held", None, None),
        "sub-muse": (False, "held", None, None),
        "sub-antigravity": (False, "held", None, None),
        "hosted-glm-5.3": (True, None, None, "per-use"),
    })
    monkeypatch.setattr(mod, "_load_quota", lambda: quota)
    con = mod.connect()
    res = mod.resolve_auto(con, "operator/eunomia", "implementer", 1, "complex")
    assert res["runner"] == "sub-fable"


def test_none_qualifying_holds_once_and_pages_once(tmp_path, monkeypatch):
    mod, pages = _fm(tmp_path, monkeypatch)
    quota = _qualify_stub({n: (False, f"{n} held", None, None) for n in COMPLEX})
    monkeypatch.setattr(mod, "_load_quota", lambda: quota)
    con = mod.connect()
    res1 = mod.resolve_auto(con, "operator/eunomia", "implementer", 1, "complex",
                            launch=True)
    assert res1["runner"] is None and res1["held"] is not None
    rows = con.execute("SELECT * FROM auto_hold").fetchall()
    assert len(rows) == 1
    assert len(pages) == 1
    res2 = mod.resolve_auto(con, "operator/eunomia", "implementer", 1, "complex",
                            launch=True)
    assert res2["runner"] is None
    assert len(pages) == 1                 # no second page for the same episode
    assert con.execute("SELECT COUNT(*) FROM auto_hold").fetchone()[0] == 1


def test_a_read_never_writes_pages_or_blocks_on_a_hold(tmp_path, monkeypatch):
    mod, pages = _fm(tmp_path, monkeypatch)
    quota = _qualify_stub({n: (False, f"{n} held", None, None) for n in COMPLEX})
    monkeypatch.setattr(mod, "_load_quota", lambda: quota)
    con = mod.connect()
    res = mod.resolve_auto(con, "operator/eunomia", "implementer", 1, "complex",
                           launch=False)
    assert res["runner"] is None and res["held"] is not None
    assert not pages
    tables = con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='auto_hold'").fetchall()
    assert tables == []


def test_resuming_deletes_the_hold_row_and_logs_auto_resolved(tmp_path, monkeypatch, capsys):
    mod, pages = _fm(tmp_path, monkeypatch)
    held = {n: (False, f"{n} held", None, None) for n in COMPLEX}
    quota = _qualify_stub(held)
    monkeypatch.setattr(mod, "_load_quota", lambda: quota)
    con = mod.connect()
    mod.resolve_auto(con, "operator/eunomia", "implementer", 1, "complex", launch=True)
    assert con.execute("SELECT COUNT(*) FROM auto_hold").fetchone()[0] == 1
    fresh = dict(held)
    fresh["sub-codex"] = (True, None, "2026-12-01T00:00:00Z", None)
    quota2 = _qualify_stub(fresh)
    monkeypatch.setattr(mod, "_load_quota", lambda: quota2)
    res = mod.resolve_auto(con, "operator/eunomia", "implementer", 1, "complex",
                           launch=True)
    assert res["runner"] == "sub-codex"
    assert con.execute("SELECT COUNT(*) FROM auto_hold").fetchone()[0] == 0
    assert "auto-resolved" in capsys.readouterr().err


def test_an_auto_hold_schema_mismatch_holds_auto_but_leaves_explicit_seats_alone(
        tmp_path, monkeypatch):
    mod, pages = _fm(tmp_path, monkeypatch)
    con = mod.connect()
    con.executescript("CREATE TABLE auto_hold (repo TEXT, position TEXT);")
    quota = _qualify_stub({n: (True, None, None, "per-use") for n in COMPLEX})
    monkeypatch.setattr(mod, "_load_quota", lambda: quota)
    # even a qualifying member cannot be written through a mismatched table,
    # since the mismatch is only ever discovered on a hold path; force it by
    # making nothing qualify.
    quota2 = _qualify_stub({n: (False, "x", None, None) for n in COMPLEX})
    monkeypatch.setattr(mod, "_load_quota", lambda: quota2)
    res = mod.resolve_auto(con, "operator/eunomia", "implementer", 1, "complex",
                           launch=True)
    assert "schema mismatch" in list(res["held"]["reasons"].values())[0]
    mod.set_runner(con, "operator/eunomia", "code_reviewer", "sub-fable")
    assert con.execute(
        "SELECT runner FROM repo_model WHERE position='code_reviewer'"
    ).fetchone()[0] == "sub-fable"


def test_a_resolving_seat_never_touches_a_mismatched_auto_hold_table(
        tmp_path, monkeypatch):
    """A launch that resolves must not DELETE from a foreign `auto_hold`
    (review of #1725, MEDIUM): a table lacking `ordinal` would raise."""
    mod, pages = _fm(tmp_path, monkeypatch)
    con = mod.connect()
    con.executescript("CREATE TABLE auto_hold (repo TEXT, position TEXT);"
                      "INSERT INTO auto_hold VALUES ('operator/eunomia', 'implementer');")
    quota = _qualify_stub({n: (True, None, "2026-12-01T00:00:00Z", None) for n in COMPLEX})
    monkeypatch.setattr(mod, "_load_quota", lambda: quota)
    res = mod.resolve_auto(con, "operator/eunomia", "implementer", 1, "complex",
                           launch=True)
    assert res["runner"] is not None and res["held"] is None
    assert con.execute("SELECT COUNT(*) FROM auto_hold").fetchone()[0] == 1


def test_an_auto_hold_schema_mismatch_pages_once_not_every_launch(tmp_path, monkeypatch):
    mod, pages = _fm(tmp_path, monkeypatch)
    con = mod.connect()
    con.executescript("CREATE TABLE auto_hold (repo TEXT, position TEXT);")
    quota = _qualify_stub({n: (False, "x", None, None) for n in COMPLEX})
    monkeypatch.setattr(mod, "_load_quota", lambda: quota)
    for position in ("implementer", "implementer", "code_reviewer"):
        res = mod.resolve_auto(con, "operator/eunomia", position, 1, "complex",
                               launch=True)
        assert "schema mismatch" in res["held"]["reasons"]["*"]
    assert len(pages) == 1


def test_an_existing_1480_schema_table_is_reused(tmp_path, monkeypatch):
    mod, _pages = _fm(tmp_path, monkeypatch)
    con = mod.connect()
    con.executescript(mod.AUTO_HOLD_DDL)
    ok, reason = mod._ensure_auto_hold_table(con)
    assert ok and reason is None


# --------------------------------------------- cmd_reviewers read vs launch -


def _args(repo, position, launch=False):
    return types.SimpleNamespace(repo=repo, position=position, launch=launch)


def test_reviewers_read_prints_held_and_never_writes_or_exits_75(tmp_path, monkeypatch,
                                                                  capsys):
    mod, pages = _fm(tmp_path, monkeypatch)
    quota = mod._load_quota()
    monkeypatch.setattr(quota, "contract_path", lambda: _dispatcher_contract(tmp_path))
    monkeypatch.setattr(mod, "_load_quota", lambda: quota)
    con = mod.connect()
    mod.set_runner(con, "operator/eunomia", "code_reviewer", "auto-complex")
    fake_quota = _qualify_stub({n: (False, f"{n} held", None, None) for n in COMPLEX})
    monkeypatch.setattr(mod, "_load_quota", lambda: fake_quota)
    code = mod.cmd_reviewers(con, _args("operator/eunomia", "code_reviewer", launch=False))
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert out[0]["runner"] is None and out[0]["held"] is not None
    assert out[0]["auto"] == "auto-complex"
    tables = con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='auto_hold'").fetchall()
    assert tables == []


def test_reviewers_launch_exits_75_and_writes_one_hold(tmp_path, monkeypatch, capsys):
    mod, pages = _fm(tmp_path, monkeypatch)
    quota = mod._load_quota()
    monkeypatch.setattr(quota, "contract_path", lambda: _dispatcher_contract(tmp_path))
    monkeypatch.setattr(mod, "_load_quota", lambda: quota)
    con = mod.connect()
    mod.set_runner(con, "operator/eunomia", "code_reviewer", "auto-complex")
    fake_quota = _qualify_stub({n: (False, f"{n} held", None, None) for n in COMPLEX})
    monkeypatch.setattr(mod, "_load_quota", lambda: fake_quota)
    code = mod.cmd_reviewers(con, _args("operator/eunomia", "code_reviewer", launch=True))
    assert code == 75
    out = json.loads(capsys.readouterr().out)
    assert len(out["held"]) == 1 and out["held"][0]["position"] == "code_reviewer"
    assert con.execute("SELECT COUNT(*) FROM auto_hold").fetchone()[0] == 1
    assert len(pages) == 1


def test_reviewers_launch_resolves_and_exits_0_when_a_member_qualifies(
        tmp_path, monkeypatch, capsys):
    mod, pages = _fm(tmp_path, monkeypatch)
    quota = mod._load_quota()
    monkeypatch.setattr(quota, "contract_path", lambda: _dispatcher_contract(tmp_path))
    monkeypatch.setattr(mod, "_load_quota", lambda: quota)
    con = mod.connect()
    mod.set_runner(con, "operator/eunomia", "code_reviewer", "auto-complex")
    fake_quota = _qualify_stub({
        "sub-fable": (True, None, "2026-12-01T00:00:00Z", None),
        "sub-codex": (False, "x", None, None),
        "sub-muse": (False, "x", None, None),
        "sub-antigravity": (False, "x", None, None),
        "hosted-glm-5.3": (True, None, None, "per-use"),
    })
    monkeypatch.setattr(mod, "_load_quota", lambda: fake_quota)
    code = mod.cmd_reviewers(con, _args("operator/eunomia", "code_reviewer", launch=True))
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert out[0]["runner"] == "sub-fable"
    assert out[0]["auto"] == "auto-complex"


def test_an_explicit_seat_and_a_bakeoff_are_unaffected(tmp_path, monkeypatch, capsys):
    mod, _pages = _fm(tmp_path, monkeypatch)
    con = mod.connect()
    mod.set_runner(con, "operator/eunomia", "code_reviewer", "sub-fable")
    code = mod.cmd_reviewers(con, _args("operator/eunomia", "code_reviewer"))
    out = json.loads(capsys.readouterr().out)
    assert code == 0 and out[0]["runner"] == "sub-fable" and "auto" not in out[0]


# ------------------------------- page failures and stale holds (D3, 2026-12-02)


def _all_held(mod, monkeypatch):
    quota = _qualify_stub({n: (False, f"{n} held", None, None) for n in COMPLEX})
    quota.contract_path = mod._load_quota().contract_path
    monkeypatch.setattr(mod, "_load_quota", lambda: quota)


@pytest.mark.parametrize("failure", ["raises", "returns-false"])
@pytest.mark.parametrize("mismatch", [False, True])
def test_a_failed_page_never_breaks_the_launch(tmp_path, monkeypatch, capsys, failure,
                                               mismatch):
    mod, _pages = _fm(tmp_path, monkeypatch)
    monkeypatch.setattr(mod, "_require_launch_dispatcher", lambda position: None)
    con = mod.connect()
    if mismatch:
        con.executescript("CREATE TABLE auto_hold (repo TEXT, position TEXT);")
    mod.set_runner(con, "operator/eunomia", "code_reviewer", "auto-complex")
    _all_held(mod, monkeypatch)

    def notify(title, body):
        if failure == "raises":
            raise RuntimeError("no channel")
        return False
    monkeypatch.setattr(mod._load_orchestrator(), "notify", notify)
    code = mod.cmd_reviewers(con, _args("operator/eunomia", "code_reviewer", launch=True))
    cap = capsys.readouterr()
    assert code == 75
    assert json.loads(cap.out)["held"][0]["position"] == "code_reviewer"
    assert "page " in cap.err and "auto-hold: operator/eunomia code_reviewer#1" in cap.err


def _launch(mod, con, tier="complex"):
    return mod.resolve_auto(con, "operator/eunomia", "code_reviewer", 1, tier, launch=True)


@pytest.mark.parametrize("layer", ["operator/eunomia", "default"])
def test_a_seat_change_ends_the_hold_episode(tmp_path, monkeypatch, layer):
    mod, pages = _fm(tmp_path, monkeypatch)
    monkeypatch.setattr(mod, "_require_launch_dispatcher", lambda position: None)
    con = mod.connect()
    mod.set_runner(con, layer, "code_reviewer", "auto-complex", ordinal=1)
    _all_held(mod, monkeypatch)
    _launch(mod, con)
    _launch(mod, con)
    assert len(pages) == 1
    mod.set_runner(con, layer, "code_reviewer", "sub-fable", ordinal=1)
    assert con.execute("SELECT COUNT(*) FROM auto_hold").fetchone()[0] == 0
    mod.set_runner(con, layer, "code_reviewer", "auto-complex", ordinal=1)
    _launch(mod, con)
    assert len(pages) == 2
    assert con.execute("SELECT backoff_n FROM auto_hold").fetchone()[0] == 0


def test_a_disable_ends_the_hold_episode(tmp_path, monkeypatch):
    mod, _pages = _fm(tmp_path, monkeypatch)
    monkeypatch.setattr(mod, "_require_launch_dispatcher", lambda position: None)
    con = mod.connect()
    mod.set_runner(con, "operator/eunomia", "code_reviewer", "auto-complex")
    _all_held(mod, monkeypatch)
    _launch(mod, con)
    mod.disable(con, "operator/eunomia", "code_reviewer", 1)
    assert con.execute("SELECT COUNT(*) FROM auto_hold").fetchone()[0] == 0


def test_a_default_change_leaves_the_hold_of_a_repo_with_its_own_row(tmp_path, monkeypatch):
    mod, _pages = _fm(tmp_path, monkeypatch)
    monkeypatch.setattr(mod, "_require_launch_dispatcher", lambda position: None)
    con = mod.connect()
    mod.set_runner(con, "operator/eunomia", "code_reviewer", "auto-complex")
    _all_held(mod, monkeypatch)
    _launch(mod, con)
    mod.set_runner(con, "default", "code_reviewer", "sub-fable", ordinal=1)
    assert con.execute("SELECT repo FROM auto_hold").fetchall()[0][0] == "operator/eunomia"


def test_a_seat_change_never_touches_a_mismatched_auto_hold_table(tmp_path, monkeypatch):
    mod, _pages = _fm(tmp_path, monkeypatch)
    con = mod.connect()
    con.executescript("CREATE TABLE auto_hold (repo TEXT, position TEXT);"
                      "INSERT INTO auto_hold VALUES ('operator/eunomia', 'code_reviewer');")
    mod.set_runner(con, "operator/eunomia", "code_reviewer", "sub-fable")
    assert con.execute("SELECT COUNT(*) FROM auto_hold").fetchone()[0] == 1


def test_a_hold_under_another_tier_is_a_new_episode(tmp_path, monkeypatch):
    mod, pages = _fm(tmp_path, monkeypatch)
    quota = types.SimpleNamespace(
        qualify=lambda repo, position, runner, now=None: (
            {"qualifies": False, "reason": "held", "next_reset": None}, 75))
    monkeypatch.setattr(mod, "_load_quota", lambda: quota)
    con = mod.connect()
    _launch(mod, con)
    _launch(mod, con)
    _launch(mod, con, tier="general")
    assert len(pages) == 2
    assert con.execute("SELECT tier, backoff_n FROM auto_hold").fetchall()[0][:] \
        == ("general", 0)


# ------------------------------------------- policy preview and reseat (D4) -


def _policy_seat(tmp_path, monkeypatch, denied):
    """One Auto seat, judged under a candidate policy that denies `denied`.
    The candidate is the shipped policy with a marker, so the real loader reads
    both files and the fake check can tell them apart."""
    mod, _pages = _fm(tmp_path, monkeypatch)
    monkeypatch.setattr(mod, "_require_launch_dispatcher", lambda position: None)
    con = mod.connect()
    mod.set_runner(con, "operator/eunomia", "code_reviewer", "auto-complex")
    monkeypatch.setattr(mod, "_resolved_seats", lambda con: [
        ("operator/eunomia", "code_reviewer", 1, "auto-complex")])
    shipped, candidate = mod.load_policy(), mod.load_policy()
    real = mod.check_policy

    def check_policy(name, position, repo, pol=None, **kw):
        if pol is candidate and name in denied:
            raise mod.PolicyRefused(f"{name} denied by the candidate")
        return real(name, position, repo, pol=pol, **kw)
    monkeypatch.setattr(mod, "check_policy", check_policy)
    return mod, con, shipped, candidate


@pytest.mark.parametrize("denied,blocked", [({"sub-fable"}, False), (set(COMPLEX), True)])
def test_preview_and_reseat_agree_about_an_auto_seat(tmp_path, monkeypatch, capsys,
                                                     denied, blocked):
    mod, con, shipped, candidate = _policy_seat(tmp_path, monkeypatch, denied)
    loads = iter([shipped, candidate])
    monkeypatch.setattr(mod, "load_policy", lambda: next(loads))
    rows = mod.preview(con, tmp_path / "candidate.json")["rows"]
    monkeypatch.setattr(mod, "load_policy", lambda: candidate)
    moved = mod.reseat(con)
    assert [r["outcome"] for r in rows] == (["blocked"] if blocked else [])
    assert moved == rows
    if blocked:
        assert set(rows[0]["reasons"]) == set(COMPLEX)
        assert "denied by the candidate" in capsys.readouterr().err
    assert con.execute("SELECT runner FROM repo_model").fetchall()[0][0] == "auto-complex"
