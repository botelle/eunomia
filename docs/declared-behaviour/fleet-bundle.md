### bin/fleet-bundle

declared

**Purpose.** Read-only tool that introspects a repository and emits this
document's own carrier: its "generated contract" (an API document if one is
present, CLI argument surfaces, declared closed vocabularies, configuration
key names, and CI/test harness structure). Takes no token, writes to no
repository, opens no network connection.

**Exit codes.**
- `0`: success — contract document produced (to stdout or `--out` file).
- `2`: the given repository path is not a directory.
- argparse's own exit 2 on malformed CLI arguments.
- Internal errors while inspecting one file (a file that doesn't parse,
  declares no argument surface, times out, exits at import) are not process
  exit codes — they become `gaps` entries in the output and the run still
  exits 0.
- An internal `--introspect PATH` mode, used only when this program
  re-invokes itself as a child process, always returns 0 and writes a
  parser-structure payload or an error payload after a sentinel marker.

**Writes.**
- Stdout (default) or a file given via `--out PATH`: JSON (default) or a
  plain-text rendering of the same document. Nothing else is written —
  no database, no forge object, no event.
- To read a CLI's argument surface it imports each candidate file in a
  **child process**, given a restricted environment (a fixed allowlist of
  general-purpose variables plus two internal markers), so a default value
  read from the environment is never evaluated with a real credential
  present and cannot leak its live value into the output.

**Shape.** Top-level JSON keys: `bundle_version`, `repo`; `openapi` (list of
`{path, routes}` for any API document found on disk — never synthesised);
`clis` (list of `{path, prog, arguments, options, subcommands}`, argument
fields limited to a fixed set, with any default whose value could not be
proven literal in source replaced by the token `"<computed>"` rather than
its evaluated value); `vocabularies` (list of `{name, source, values}` —
module-level constants holding literal string collections, which is how
this repository declares closed sets such as its event type names);
`config_keys` (list of `{name, read_by}` — environment variable **names**
only, never values); `harness` (`{workflows, test_files, executables}`);
`declared_behaviour` (the repository's declared-behaviour text, carried
whole and hand-written rather than generated — see this document's own
README); `gaps` (list of `{target, reason}` — everything the tool could not
represent, surfaced rather than omitted). Every string in the finished
document has the scanned repository's own root path and the operator's
home directory rewritten to placeholders, as a backstop.

**The declared-behaviour document, either layout (plan 0221).** A
repository keeps this document as one file, `docs/declared-behaviour.md`,
or as a directory, `docs/declared-behaviour/`, holding one `*.md` file per
program plus `README.md` and `records.md`; this program reads whichever
layout is on disk and the `declared_behaviour` field carries the same text
either way. In the directory layout the text is `README.md`, then every
other file except `records.md` in byte order of file name, then
`records.md`, joined so each part ends with exactly one blank line before
the next — never the order the directory listing or any plan happens to
give. `declared_behaviour` is `null` and a `gaps` entry with `target`
`docs/declared-behaviour.md` appears whenever the document cannot be read
as one text: neither the file nor the directory exists (`reason` "no
declared-behaviour document"); both exist (`reason` "two declared-behaviour
documents"); or the directory exists but is missing `README.md` or
`records.md`, or holds a file that is not `.md` (`reason` names the
missing or offending file).

