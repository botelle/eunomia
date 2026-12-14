#!/usr/bin/env python3
"""ownerchannel.py — lets an owner-only command run at a terminal borrow the
installed watcher's page channel (plan 0265).

`bin/orchestrator.notify()` reads `FLEET_ANGELIA_URL`, `FLEET_ANGELIA_APP`,
`FLEET_ANGELIA_USER`, `FLEET_ANGELIA_TOKEN_CMD` and `FLEET_NTFY_URL` from the
environment. A scheduled unit's launchd plist sets all five; a terminal does
not, so `fleet-families bridge` and `fleet-credits on`, run by hand, paged
nothing (2026-12-02). `adopt()` is the fix: copy those five variables out of
`~/Library/LaunchAgents/org.eunomia.fleet-watch.plist` (or
`FLEET_OWNER_CHANNEL_PLIST`) into the process environment, but only on a
terminal that has none of them already — never for the twenty other callers
of `notify()`, most of them tests, that would otherwise send a real page from
whatever host runs them.

Loaded by path from `bin/fleet-families` and `bin/fleet-credits`, the same way
each already loads `bin/orchestrator`. Nothing else calls `adopt()`.
"""
import os
import plistlib
import sys

DEFAULT_PLIST = "~/Library/LaunchAgents/org.eunomia.fleet-watch.plist"

# The five variables `bin/orchestrator.notify()` reads (Boundaries: "do not
# give notify() a default channel for every caller" — adoption copies these
# into THIS process's environment instead).
_KEYS = ("FLEET_ANGELIA_URL", "FLEET_ANGELIA_APP", "FLEET_ANGELIA_USER",
         "FLEET_ANGELIA_TOKEN_CMD", "FLEET_NTFY_URL")


def _warn(reason):
    sys.stderr.write(f"ownerchannel: no channel adopted ({reason})\n")


def adopt(environ=os.environ):
    """Copy the installed watcher's page-channel variables into `environ`,
    when `environ` has none of its own and stdin is a terminal — the same
    terminal test `_require_owner` already makes, never a weaker one.

    Returns the list of variable NAMES it set — never a value read from the
    plist, which a page must never print, log, or hand back to a caller."""
    if not sys.stdin.isatty():
        return []
    if environ.get("FLEET_ANGELIA_URL", "").strip() or environ.get("FLEET_NTFY_URL", "").strip():
        return []
    if sys.platform != "darwin":
        _warn("not macOS")
        return []
    path = os.path.expanduser(
        environ.get("FLEET_OWNER_CHANNEL_PLIST", DEFAULT_PLIST))
    try:
        with open(path, "rb") as fh:
            data = plistlib.load(fh)
    except FileNotFoundError:
        _warn("no plist at the configured path")
        return []
    except (OSError, ValueError) as e:
        _warn(f"could not read the plist ({e.__class__.__name__})")
        return []
    env_vars = data.get("EnvironmentVariables")
    if not isinstance(env_vars, dict):
        _warn("plist has no EnvironmentVariables")
        return []
    adopted = []
    for key in _KEYS:
        value = env_vars.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        if environ.get(key, "").strip():
            continue
        environ[key] = value
        adopted.append(key)
    return adopted
