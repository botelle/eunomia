# The host limits file — the contract

*Plan 0287, ADR-0035. operator/infra's root applier reads this file.*

Every host that has a row in `config/hosts.conf` holds the limits the owner has
set for it (`docs/host-limits.md`) in one file, brought there by
`fleet-usage pull` within a minute of a change, over the connection the pull
already makes. Nothing here applies a limit to a runner; that is the applier.

## Path and modes

`~/.local/state/fleet-limits/limits.json`, in `operator`'s home on the host. The
directory is mode 0755 and the file 0644, both owned by `operator`, so root can
read it and no one else can write it. A host with no `config/hosts.conf` row
(cihost) is given no file, and an existing file there is left alone.

## Format

Exactly one JSON object:

```json
{
  "format": 1,
  "host": "buildhost",
  "written_at": "2026-12-06T17:00:00Z",
  "revision": "<64 hex: sha256 of the canonical limits object>",
  "limits": {"ci": 4, "ci-linux": 2, "sims": 3, "xcode": 2},
  "sources": {"ci": "owner", "ci-linux": "hosts.conf", "sims": "hosts.conf", "xcode": "owner"}
}
```

- `format` is the integer 1.
- `host` is the fleet's name for the machine, as in `config/hosts.conf`.
- `limits` has exactly the four keys, each an integer 0–64.
- `revision` is the sha256 of `limits` serialized as
  `json.dumps(limits, sort_keys=True, separators=(",", ":"))`.
- `sources` is informational: `owner`, `hosts.conf` or `last-known`.

The file is written to a temporary file in the same directory, flushed, and
renamed over the old one, so a reader never sees half a file.

## The file is untrusted input to root

The file is writable by `operator`, and every agent runs as `operator`. **A root
reader must check all of these, in this order, and on any failure ignore the
file and keep its last applied values:**

1. The document parses as one JSON object.
2. `format` is 1.
3. `host` equals its own short hostname, lower-cased.
4. `limits` has exactly the four keys, with integers in range 0–64.
5. `revision` matches `limits`.

The reference checker is `check_limits_document(raw, hostname)` in
`bin/fleet-usage`; it returns `(limits, None)` or `(None, reason)`. The applier
should mirror it. The revision check catches a damaged file, not a forged one:
anyone who can write the file can compute the revision.

## How it arrives

`fleet-usage pull` reads the values once per cycle from `bin/fleet-hosts` (plan
0286's order and last-known fallback; this program never reads `fleet.db` or
`config/hosts.conf` itself). It sends a host's document, in a second block on
the pull's stdin, only when the revision the host last reported differs. When
the values cannot be read nothing is sent. Each pull line carries `limits`:
`sent`, `unchanged`, `no-row` or `error`.
