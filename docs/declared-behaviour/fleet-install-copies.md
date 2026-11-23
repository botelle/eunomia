### bin/fleet-install-copies

declared

**Purpose.** The owner's one command for the installed-copies list (plan
0251): `check` lists every installed copy that differs from its pin;
`install`, run by a person at a terminal, installs all of them as root with
one password. It is the action the page `fleet-pin-advance`'s
installed-copies check sends names, never run by anything else -- no
scheduled unit, no other program, and no flag that skips the terminal
check.

**Subcommands.**
- `check`: reads the installed-copies list and compares each entry against
  its pin, exactly as `fleet-pin-advance`'s own comparison does (same
  function, not a second one). Prints one line per differing entry: the
  installed path and `differs`, `missing` or `unreadable`, with `missing`
  or `unreadable` reworded to say the pin's own copy of the file when that
  is the side that is missing or unreadable, since the shared comparison
  does not say which side it is. Prints one line saying everything matches
  when nothing differs. Calls no credential helper and needs no terminal.
- `install` (`--dry-run` accepted): refuses outright, before reading
  anything else, unless stdin and stdout are both a terminal. For every
  pin holding a differing entry, refuses that pin's entries together when
  the pin is not a clean, detached checkout at (or behind) its own
  `origin/main`, or when the repository is not vouched for as having a
  protected default branch -- see Boundaries for exactly what these catch
  and, just as importantly, what they do not. For each remaining entry,
  refuses it alone when the pin's copy is a symlink, is outside the pin, is
  not a regular file, or when the installed copy is missing, unreadable, or
  not owned by root and locked down (together with its directory). Prints
  what it is about to do -- every entry it will install, with its pin and
  short commit, and every entry it is skipping with the reason -- before
  asking for a password once. Immediately before installing each entry it
  takes a fresh private copy of the pin's file and checks the copy against
  the pin's own repository history; a change since the earlier check skips
  that one entry instead of installing it. Every real install runs as an
  explicit argument list, never through a shell, and every installed file
  is read back and compared to the copy just installed; a mismatch there is
  reported as failed, with a note that it may hold content that was never
  verified and must be installed again before it is trusted. `--dry-run`
  runs every check and prints what it would install and skip, and the
  command line it would run for each, asking for no password and installing
  nothing.

**Exit codes.**
- `check`: `0` when every entry matches; `1` when any differs; `2` when the
  installed-copies list cannot be read (a malformed row, a relative or
  duplicate path).
- `install`: `0` when every differing entry was installed and verified (or,
  under `--dry-run`, would be); `1` when any entry was skipped or failed
  (or, under `--dry-run`, would be skipped); `2` when there is no terminal,
  the installed-copies list cannot be read, or asking for the one password
  fails -- in every `2` case nothing is installed.

**Writes.** Nothing but the installed files themselves, each replaced in
place with its existing owner, group and mode kept. A private, mode-0700
temporary directory holding one fresh copy of each pin's file immediately
before that file's install call, removed again once the run ends. No lock
file, no state, no event, no page -- the page that names what to run comes
from `fleet-pin-advance`'s existing installed-copies check, not from here.

**What it is not.** The checks `install` runs catch an honest mistake -- a
pin left on the wrong commit or a branch, a tree with an edit in it, a pin
cloned from the wrong repository, a stale or changed copy -- never a
process already running as the account that owns the pin and the installed
files: every one of those checks reads state that same account can write,
so they are not a defence against it, and nothing in this program is
described as one.

**Boundaries.**
- Never creates a missing installed file; a first install of a newly added
  entry is a documented owner step done once by hand, not something this
  program decides a mode or a directory for.
- Only ever acts on the rows the installed-copies list already names, in
  its existing format; adds no row, no format change, and no new file to
  that list.
- Prints paths, commits and refusal reasons only -- never a file's
  contents and never a digest, since this output can end up in a
  transcript.
- Adds no passwordless rule for installing these files; the one password
  prompt per `install` run is deliberate, not a cost to engineer away.
