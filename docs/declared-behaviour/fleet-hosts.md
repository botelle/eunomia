### bin/fleet-hosts

declared

No argparse — this program hand-parses its arguments; usage errors take
the same `sys.exit`-to-stderr path as every other refusal, not a distinct
argparse code.

**Purpose.** The sole parser of the file that names every machine taking
fleet work and how much of each kind it takes at once. Verbs: `list`
(every host's limits, zeros included, in file order); `limit <host> <key>`
(the number for one host and key, `0` for a host with no row — never a
default standing in for an unreviewed one); `check` (parse only); `set <host>
<kind> <n> [--actor A]` and `unset <host> <kind> [--actor A]` (plan 0286: the
owner's limit, through `bin/fleet-config`'s one host write path). `limit` and
`list` answer from the owner's value, then `config/hosts.conf`, then 0; `list`
names the source of each value (`owner`, `hosts.conf`, `last-known`). When
`fleet.db` cannot be read they answer from the last values read
(`host-limits.last.json` in the fleet directory), and only without that file
from `config/hosts.conf`; `limit` says so on stderr. Other
programs that need a limit load this file as a module rather than
re-parsing the grammar, so there is never a second reader to drift from
this one.

**Exit codes.**
- `0`: `list` and `check` when the file parses; `limit` for any host and a
  recognised key, including a host with no row (answered `0`, not refused).
- `1`: usage errors — wrong verb, or the wrong number of arguments.
- `2`: `set` or `unset` refused: a host with no row, a key outside the four, a
  value that is not an integer 0–64. Nothing is written.
- `1` also: `set`/`unset` whose ledger append failed (nothing was changed).
- `2`: the enrolment file cannot be read, or parses with one or more
  faults — every fault is printed with its line number before this exit,
  for every verb, not just `check`; `limit` given a key outside the fixed
  set the file supports.

**Faults a row can carry**, each refusing the whole file: a line that is
not a recognised row shape; a host name outside the allowed characters; the
same host named twice; a key outside the fixed set; the same key given
twice on one row; a value that is not a decimal integer in the allowed
range; a row naming no key at all.

**Writes.**
- `list`, `limit` and `check` write nothing, except that a successful read of
  `fleet.db` rewrites `host-limits.last.json` atomically.
- `set` and `unset` write `host_setting` and `host_setting_change` and append
  one `fleet-setting-changed` event (`key`, `host`, `old`, `new`), all through
  `bin/fleet-config`; this program writes no SQL itself. A fleet agent session
  is refused the command by the `host-limit-write` guard row.
- No forge interaction, no lease.
- Stdout: `list`'s lines, or `limit`'s single number, on success; `set` and
  `unset` print one confirmation line.
