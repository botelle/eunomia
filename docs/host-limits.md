# Host limits — the contract

*Plan 0286, ADR-0035. Other repositories' plans read this file.*

A host's limits — how many jobs of each kind (`xcode`, `ci`, `ci-linux`,
`sims`) it takes at once — are set by the **owner**, directly, without a pull
request.

## Resolution order

`fleet-hosts limit`, `fleet-hosts list` and `fleet-hosts.limit(host, key)`:

1. the owner's value (`host_setting` in `fleet.db`);
2. the host's value in `config/hosts.conf`;
3. 0.

`list` prints the source after every value: `owner`, `hosts.conf` or
`last-known`.

**When `fleet.db` cannot be read** (missing, locked, or without the table), the
answer is the last values successfully read, kept in
`~/dev/.fleet/host-limits.last.json` (atomic rewrite after each successful
read), and only without that file the `config/hosts.conf` value. `limit` says
on stderr when it answered that way. Never 0 and never unlimited, because a
host that silently drops to 0 stops all CI and one that loses its cap takes
more than the owner allowed (ADR-0035 §2). No limit ever comes from an
environment variable (§3).

## Verbs

| Command | Effect |
|---|---|
| `fleet-hosts set <host> <kind> <n> [--actor A]` | the owner's value, integer 0–64 |
| `fleet-hosts unset <host> <kind> [--actor A]` | back to the `config/hosts.conf` value |
| `fleet-hosts limit <host> <kind>` | prints the number |
| `fleet-hosts list` | every host, all four kinds, with sources |
| `fleet-hosts check` | parses `config/hosts.conf` only |

Exit codes: `0` success (including a `set` to the value already in force,
which writes nothing); `2` refusal — a host with no `config/hosts.conf` row, a
kind outside the four, a value that is not an integer 0–64, a bad usage line, or
a faulty `config/hosts.conf` — nothing is written; `1` the ledger append failed
and the change was rolled back. `--actor` defaults to `cli:$USER`; lynceus
passes its own identity.

## Who may write

The owner only. Fleet agents read limits and never set them: the
`host-limit-write` row in `config/secret-patterns.conf` makes
`bin/fleet-secret-guard` refuse `fleet-hosts set` and `unset` in an agent
session. The owner works from a terminal or lynceus, neither of which runs
through the agent hook. The honest limit is the one `pin-worktree-mutation`
states: an agent that imports `bin/fleet-config` from Python, or writes
`fleet.db` directly, is not stopped by a regex; the ledger event names the
actor of every change, so such a write is visible afterwards.

## The event

Each change appends one `fleet-setting-changed` event with `detail`
`{"key": <kind>, "host": <host>, "old": <int|null>, "new": <int|null>}`;
`new` is `null` for an `unset`. `host_setting` and `host_setting_change` are
durable, and `reconstruct_host_setting` rebuilds `host_setting` from the events
into an absent or empty table (SPEC.md; `docs/fleet-db.md`).

## A host with no row

`set` refuses it, because enrolment stays a reviewed row in `config/hosts.conf`.
`limit` answers 0. `cihost` has no row until its runner retires: its single
runner predates kinds, and its capacity stays in operator/infra.

## What reads these values

- `bin/fleet-sim` — `limit(host, "sims")`, today.
- Plan 0287's per-host file, which feeds the root applier on each runner host
  (operator/infra). **Nothing applies a limit to a runner yet**: until that
  applier exists, a runner keeps its configured capacity.
