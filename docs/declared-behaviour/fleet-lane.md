### bin/fleet-lane

declared

**Purpose.** Spawns one blackbox test lane against one plan at a pinned
commit: builds the repository's generated contract, hands it to one of the
repository's resolved `tester` runners (an omitted `--runner` means ordinal
1) with no filesystem or tool access of its own,
validates what comes back, and lands it as a draft pull request. One
runner, one invocation, no loop and no retry. A subscription CLI whose own
process can otherwise read anywhere (`sub-codex`, `sub-muse`) is spawned
under an outer `sandbox-exec` profile named in its own adapter entry
(`config/codex-tester.sb`, `config/muse-tester.sb`); the profile, never a
CLI flag, is what confines it (ADR-0006 §6).

**Exit codes.**
- `0`: a dry run completed, or a real run validated the vendor's result and
  opened the pull request; on success it prints `pr: <repo>#<number>` on
  standard output.
- `1`: any gate refused (plan zone, a runner that is not one of the repository's resolved tester
  rows or no tester at ordinal 1, unmeasured or unwired
  runner, a settings precondition, a mandatory bundle gap, or a
  `lane_run_cap` that is unset, unreadable, `0` or silent about the runner,
  or a target workflow that would run the lane — checked twice: on `main` as
  fetched before the cap is reserved, and again at landing, on the tree the
  branch is cut from, with a detail starting `at landing:`),
  the vendor's result failed validation or path confinement, the vendor
  stopped on an error that is not a usage limit, or a git or forge step
  after that point failed.
- `75`: "later, unchanged, this may pass" — the runner has reached its
  `lane_run_cap` in the last 24 hours (`capped`), or the vendor refused on
  a usage limit (`quota`). The `lane_run` row's outcome tells them apart.
- `2`: a malformed CLI argument, including argparse's own exit 2.

**Writes.**
- A prompt file, its wire-encoded form, the built contract, and (on a real
  run) the vendor's own scratch working directory, all under the fleet's
  work area, keyed by plan id and runner name; none of it is committed.
- Gate 7 reads the first existing of `.forgejo/workflows`, `.gitea/workflows`
  and `.github/workflows`. A workflow runs the lane if its `push` or
  `pull_request`/`pull_request_target` filters admit the lane, or if it has
  any other event outside the closed safe list (`schedule`,
  `workflow_dispatch`, `release`, `delete`, `fork`, `issues`, `label`,
  `milestone`, `registry_package`, `watch`); `create`, `issue_comment`,
  `pull_request_review*`, `workflow_call` and unknown names refuse.
- A per-run log recording each gate and phase, appended under the fleet's
  work area's log directory.
- One `lane_run` row in the fleet database per run (a durable table): repo,
  plan, runner, commit, prompt hash, whether a second turn was sent
  (`second_turn`: 1 or 0, plan 0277), the usage the CLI reported and how the
  run ended. The cap is checked and the row reserved in one transaction just
  before the vendor is spawned; a run that a gate refuses is recorded as
  unspawned and never counts against the cap.
- The vendor's redacted output, mode `0600`, as
  `lane-<plan>-<runner>-<run_id>.txt` under the transcript directory
  (`EUNOMIA_TRANSCRIPT_DIR`, else `~/dev/.orchestrator-transcripts`), never under
  the fleet tree; a transcript directory inside the fleet tree refuses the run
  before it spawns. The run log and a vendor-error's reason name that path and
  carry none of the vendor's text. (A quota stop is the one exception: its
  reason is the vendor's own limit sentence.) Every runner runs from a fresh
  system-temp directory, removed when the run ends, and a run whose temp
  directory is inside the fleet tree is refused before it spawns.
- On success: one new branch under `agent/tests/<plan>/<runner>`, pushed to
  the target repository, and one pull request against its `main`, titled
  with a `WIP: ` prefix. Its body opens with a header block (the lines before
  the first blank line): `Tests-for: <plan>` (never the dispatcher's own
  `Plan: <id>` marker), `runner:`, `sha:`, `prompt sha256:` and `usage:` (the
  same JSON the `lane_run` row stores, or `-`). Everything a vendor wrote —
  each gap and the notes — follows, every line prefixed `> `. Files land only
  under `tests/lane/`, mode 0644, and a returned file whose basename repeats a
  test module already under `tests/` is refused.
- One page (delivered or not) recording a refusal or the opened pull
  request, through the same durable page log every other fleet unit writes;
  a vendor usage-limit stop sends its own separate page.
- No review is ever dispatched on the pull request this program opens.

**Plan 0278.** Plan item ids are read in every form plans use: `### D<n>.`,
`### D<n> —`, `### D<n> ` followed by text, `**D<n>.`, `**D<n> —`, `**D<n>:**`
and `**D<n>:`, each optionally a list item. A suffixed id (`D2b`) is kept as
written, never folded into `D2`. The schema check also enforces `maxItems` and
`maxLength`, which bound a vendor's `covers` marker in the findings schema.
