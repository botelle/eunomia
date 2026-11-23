### bin/fleet-root-install

declared

**Purpose.** A root-only job (plan 0254, ADR-0034) that reinstalls the
files a merge to `main` has changed in `config/installed-copies.conf`,
taking the content from root's own clones and never from the account every
agent runs as. Imports nothing from this repository and runs no program
from a clone or from a pin; it only compares git blobs by digest and
copies them.

**Exit codes.**

- `run`: `0` when every row this run considered is `current` or
  `installed`, or when another instance already holds the lock (nothing is
  read in that case); `1` when any row or pin was skipped or failed; `2`
  when the process is not running as the required uid, or when root's own
  configuration or the manifest it names is refused.
- `status`: `0` when a result file exists and is printed; `1` when there is
  none, or it is not valid JSON.

**What it refuses**, named and nothing installed for the row or pin named:

- `run` refuses outright (exit `2`, nothing read) when the effective uid is
  not the required one.
- Root's own configuration is refused whole, with the line number: any row
  that is not `manifest <path>`, `pin <pin> <clone>` or `allow <path>`; a
  relative path in any of those; a pin path or an allow path named twice;
  a missing or duplicated `manifest` row; the configuration file, a named
  clone, the deploy key or the known-hosts file not owned by the required
  uid or writable by group or other, checked on the path and on every
  parent directory up to `/`.
- The manifest (`config/installed-copies.conf` at a clone's `origin/main`)
  is refused whole, with the line number, on the same faults
  `fleet-pin-advance`'s own parser refuses: a malformed row, a non-absolute
  pin or installed path, a relative file escaping the pin, or a duplicate
  installed path.
- A pin is skipped entirely, with a reason, and none of its rows are
  touched: its `.git`/`HEAD` do not resolve to a 40-character lowercase
  commit id (`pin HEAD is not a commit id`); it has no `pin` row in root's
  configuration (`no root clone for this pin`); its commit is not
  `origin/main` in root's clone or an ancestor of it (`commit is not on
  main`); its commit is older than the one this job last installed for it
  (`commit is older than the last install`), or, with nothing recorded yet,
  is anything other than `origin/main` itself (`no install recorded yet
  and the pin is not at main`).
- A row is skipped, with a reason, and nothing is installed for it: the
  installed path is not on root's own `allow` list (`not on root's list`);
  it is one of the paths this job never installs regardless of that list —
  its own program, the secret guard, `INSTALLED`, or anything under
  `config/` or `sbin/` of the install root (`never installed by this
  job`); it resolves outside the install root (`outside the install
  root`); the installed file or its directory is missing (`missing`), not
  a regular file (`not a regular file`), or not owned by the required uid
  or writable by group or other (`not root-owned`); or the row's file is
  not a regular blob of root's clone at the decided commit (`not a file at
  this commit`).
- A clone that cannot be fetched is used as it stands, and the result says
  so; this does not by itself skip anything.

**Writes.**

- Its own non-blocking lock file.
- A state file (one entry per pin: the last commit installed for it),
  `0600`, written only for a pin none of whose rows failed on this run.
- A result file, `0644`: for every pin considered, either its skip reason
  or its decided commit and one word per row (`current`, `installed`,
  `failed`, or a skip reason above) — never a file's content or a digest.
  Both files are written to a temporary name in the same directory and
  renamed into place.
- When a row's blob differs from the installed file: a private temporary
  directory, removed before the row finishes, holding one copy of the
  blob, then the installed file itself, replaced in place with the
  existing file's owning group and mode kept.
- Stdout: the same lines the result file holds.
- No page, and no forge, vault or other credential beyond the deploy key
  used to fetch root's own clones.

**`status`.** Prints the last `run`'s result file, or says there is none;
takes no privilege and changes nothing.
