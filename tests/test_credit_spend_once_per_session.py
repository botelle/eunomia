"""A session is booked in credit_spend once (plan 0270 D1)."""
import json
import sqlite3

from test_fleet_credits import (FABLE, REPO, close_gate, db, decide, env, events, fc,  # noqa: F401
                                open_window, run)


def rec(env, usd="2.5", session="s1", pr="1", *extra):
    return run(env, "record", *extra, "--repo", REPO, "--pr", pr, "--model", FABLE,
               "--usd", usd, "--session", session)


def test_two_records_one_session_give_one_row(env):
    a, b = rec(env), rec(env)
    assert db(env).execute("SELECT COUNT(*) FROM credit_spend").fetchone()[0] == 1
    assert a.returncode == 0 and b.returncode == 0, b.stderr
    assert "duplicate" not in json.loads(a.stdout)
    assert json.loads(b.stdout)["duplicate"] is True
    assert "already booked" in b.stderr


def test_a_repeat_with_another_usd_keeps_the_first_and_names_usd(env):
    rec(env, "2.5")
    r = rec(env, "9")
    assert r.returncode == 0
    assert db(env).execute("SELECT usd FROM credit_spend").fetchone()[0] == 2.5
    assert "usd" in r.stderr


def test_a_repeat_settles_nothing_and_emits_nothing(fc, env):
    close_gate(fc)
    open_window(fc)
    rec(env)                                # no reservation yet: books the session
    assert decide(env)["bill"] == "credits"       # a later run's reservation
    before = len(events(env, "credits-spent"))
    r = rec(env)
    assert r.returncode == 0
    res = db(env).execute("SELECT settled_at FROM credit_reservation").fetchone()
    assert res["settled_at"] is None
    assert len(events(env, "credits-spent")) == before == 1


def test_record_then_record_estimated_both_exit_zero(env):
    assert rec(env, "1", "contract-check").returncode == 0
    assert rec(env, "1", "contract-check", "1", "--estimated").returncode == 0


def test_the_index_is_unique_on_session_id(env):
    rec(env)
    rows = db(env).execute("PRAGMA index_list(credit_spend)").fetchall()
    uniq = [r for r in rows if r["unique"]]
    cols = [[c[2] for c in db(env).execute(f"PRAGMA index_info({u['name']})")] for u in uniq]
    assert ["session_id"] in cols


def test_existing_duplicates_stop_the_command_and_lose_nothing(env):
    con = sqlite3.connect(env["FLEET_DB"])
    con.executescript("""CREATE TABLE credit_spend (
      id INTEGER PRIMARY KEY, window_id INTEGER, repo TEXT NOT NULL, pr INTEGER NOT NULL,
      model TEXT NOT NULL, usd REAL NOT NULL, session_id TEXT NOT NULL,
      estimated INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, updated_at REAL NOT NULL);""")
    for _ in range(2):
        con.execute("INSERT INTO credit_spend (repo,pr,model,usd,session_id,created_at,updated_at)"
                    " VALUES ('r',1,'m',1,'dup',1,1)")
    con.commit()
    con.close()
    r = rec(env, session="other")
    assert r.returncode != 0 and "dup" in r.stderr
    assert db(env).execute("SELECT COUNT(*) FROM credit_spend").fetchone()[0] == 2
