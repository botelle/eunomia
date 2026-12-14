"""Tests for fleet-hosts — the one reader of config/hosts.conf (plan 0257
§4).

Run: python3 -m pytest tests/test_fleet_hosts.py -q
"""
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "bin"


def _run(args, conf=None, env_extra=None):
    import os
    env = dict(os.environ)
    # never the real fleet.db or last-known file (plan 0286)
    scratch = tempfile.mkdtemp(prefix="fleet-hosts-test-")
    env["FLEET_DB"] = os.path.join(scratch, "fleet.db")
    env["EUNOMIA_FLEET_DIR"] = scratch
    if conf is not None:
        env["FLEET_HOSTS_CONF"] = str(conf)
    else:
        env.pop("FLEET_HOSTS_CONF", None)
    if env_extra:
        env.update(env_extra)
    return subprocess.run([sys.executable, str(BIN / "fleet-hosts")] + args,
                          env=env, capture_output=True, text=True)


def _conf(tmp_path, rows, name="hosts.conf"):
    p = tmp_path / name
    p.write_text("\n".join(rows) + "\n")
    return p


# ---------------------------------------------------------------- DoD #1 — the shipped file

def test_shipped_file_parses_and_list_prints_exactly_the_three_rows():
    r = _run(["list"], conf=ROOT / "config" / "hosts.conf")
    assert r.returncode == 0, r.stderr
    lines = r.stdout.splitlines()
    assert lines == [
        "opshost xcode=0(hosts.conf) ci=0(hosts.conf) ci-linux=0(hosts.conf) sims=3(hosts.conf)",
        "buildhost xcode=2(hosts.conf) ci=4(hosts.conf) ci-linux=0(hosts.conf) sims=3(hosts.conf)",
        "gpuhost xcode=0(hosts.conf) ci=0(hosts.conf) ci-linux=2(hosts.conf) sims=0(hosts.conf)",
    ], r.stdout


def test_check_exits_0_on_the_shipped_file():
    r = _run(["check"], conf=ROOT / "config" / "hosts.conf")
    assert r.returncode == 0, r.stderr


# ---------------------------------------------------------------- DoD #2 — one test per fault

def test_fault_unparseable_row(tmp_path):
    conf = _conf(tmp_path, ["not a host row at all"])
    r = _run(["check"], conf=conf)
    assert r.returncode == 2
    assert f"{conf}:1:" in r.stderr and "not a 'host:" in r.stderr


def test_fault_bad_name_characters(tmp_path):
    conf = _conf(tmp_path, ["host: Not_Valid sims=1"])
    r = _run(["check"], conf=conf)
    assert r.returncode == 2
    assert f"{conf}:1:" in r.stderr and "not a valid host name" in r.stderr


def test_fault_duplicate_host(tmp_path):
    conf = _conf(tmp_path, ["host: opshost sims=1", "host: opshost sims=2"])
    r = _run(["check"], conf=conf)
    assert r.returncode == 2
    assert f"{conf}:2:" in r.stderr and "duplicate host" in r.stderr


def test_fault_unknown_key(tmp_path):
    conf = _conf(tmp_path, ["host: opshost bogus=1"])
    r = _run(["check"], conf=conf)
    assert r.returncode == 2
    assert f"{conf}:1:" in r.stderr and "unknown key" in r.stderr


def test_fault_key_given_twice(tmp_path):
    conf = _conf(tmp_path, ["host: opshost sims=1 sims=2"])
    r = _run(["check"], conf=conf)
    assert r.returncode == 2
    assert f"{conf}:1:" in r.stderr and "given twice" in r.stderr


def test_fault_value_not_a_decimal_integer(tmp_path):
    conf = _conf(tmp_path, ["host: opshost sims=three"])
    r = _run(["check"], conf=conf)
    assert r.returncode == 2
    assert f"{conf}:1:" in r.stderr and "decimal integer" in r.stderr


def test_fault_value_out_of_range(tmp_path):
    conf = _conf(tmp_path, ["host: opshost sims=65"])
    r = _run(["check"], conf=conf)
    assert r.returncode == 2
    assert f"{conf}:1:" in r.stderr and "decimal integer" in r.stderr


def test_fault_row_with_no_keys(tmp_path):
    conf = _conf(tmp_path, ["host: opshost"])
    r = _run(["check"], conf=conf)
    assert r.returncode == 2
    assert f"{conf}:1:" in r.stderr and "has no keys" in r.stderr


def test_fault_bad_field_shape(tmp_path):
    conf = _conf(tmp_path, ["host: opshost sims"])
    r = _run(["check"], conf=conf)
    assert r.returncode == 2
    assert f"{conf}:1:" in r.stderr and "bad field" in r.stderr


def test_fault_unreadable_file(tmp_path):
    conf = tmp_path / "does-not-exist.conf"
    r = _run(["check"], conf=conf)
    assert r.returncode == 2
    assert "cannot read" in r.stderr


def test_value_zero_and_comments_and_blank_lines_are_fine(tmp_path):
    conf = _conf(tmp_path, ["# a comment", "", "host: opshost sims=0"])
    r = _run(["check"], conf=conf)
    assert r.returncode == 0, r.stderr


# ---------------------------------------------------------------- DoD #3 — `limit`

def test_limit_prints_zero_for_unknown_host_and_exits_2_for_unknown_key(tmp_path):
    conf = _conf(tmp_path, ["host: opshost sims=3"])
    r = _run(["limit", "no-such-host", "sims"], conf=conf)
    assert r.returncode == 0 and r.stdout.strip() == "0"
    r2 = _run(["limit", "opshost", "bogus"], conf=conf)
    assert r2.returncode == 2 and "not a known key" in r2.stderr
    r3 = _run(["limit", "opshost", "xcode"], conf=conf)
    assert r3.returncode == 0 and r3.stdout.strip() == "0"
    r4 = _run(["limit", "opshost", "sims"], conf=conf)
    assert r4.returncode == 0 and r4.stdout.strip() == "3"
