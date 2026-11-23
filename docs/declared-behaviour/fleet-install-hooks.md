### bin/fleet-install-hooks

declared

No argparse — this program hand-parses a single required repository path;
usage errors take the same `sys.exit`-to-stderr path as every other
refusal, not a distinct argparse code.

**Purpose.** Installs the fleet's pre-push git hook into exactly one
target repository (handling a linked worktree correctly, not just a plain
clone). Meant to be run once per repository by a human or a coordinator —
never by CI.

**Exit codes.**
- `0`: hook installed; already installed and byte-identical (a no-op);
  or existing unrecognised content preserved as a backup and the new hook
  installed alongside it.
- `1`, grouped: wrong argument count; the path isn't a git repository, or
  is a bare one (hooks belong where a push actually originates); the
  repository's hook path is configured somewhere non-default (refuses
  rather than write a hook git would silently never run); the hooks
  directory can't be resolved; the companion pre-push script expected as
  a sibling file is missing; the target hook path is itself a symlink
  (refuses to write through it); an existing hook file doesn't carry this
  program's own marker (refuses to overwrite a hook it didn't author).

**Writes.**
- The hook file itself: a small wrapper carrying a fixed marker comment,
  made executable. The wrapper checks its runtime and companion script
  are both present, and fails open (warns, allows the push) if either is
  missing, rather than blocking pushes on a broken toolchain; otherwise it
  runs the companion script and maps exactly one of its exit codes to a
  blocked push, warning and allowing on any other nonzero exit.
- If a marked-but-different hook already exists, the previous file's raw
  bytes are preserved first, at a backup path chosen to never collide
  with an earlier backup, before the new hook is written.
- Stdout: an installed / already-installed / backup-taken line.
- No event, no forge interaction, no database write — this program only
  ever touches the one repository's local hooks directory.

