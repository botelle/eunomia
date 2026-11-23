# fleet-sessions — which session is on which pull request

`bin/fleet-sessions` answers one question for a human (or Lynceus, or the
Claude desktop app) watching several Claude Code sessions at once on opshost:
what is each one doing, and which pull request is it on? Plan 0238. It is a
second reader of `~/.claude/projects`, the same tree `bin/fleet-collect`
reads — never a second writer of `fleet.db`'s DERIVED tables.

    fleet-sessions list [--hours N] [--json]        recent sessions, read-only
    fleet-sessions stamp --repo R --pr N --kind K   the one writer
    fleet-sessions backfill [--json]                 one-time catch-up

## `session_link`, and its one writer

One table, written only by `stamp` (and, with the weakest kind, by
`backfill`):

| column | meaning |
|---|---|
| `session_uuid` | `CLAUDE_CODE_SESSION_ID` |
| `host_session_id` | `CLAUDE_CODE_HOST_SESSION_ID`, or `NULL` for a session the desktop app did not run |
| `repo` | `owner/name` |
| `pr` | the pull request number |
| `kind` | `opened`, `pushed`, or `backfill` |
| `created_at`, `updated_at` | UTC ISO-8601 |

Primary key `(session_uuid, repo, pr)`. `stamp` reads both ids from its own
environment and refuses (exit `2`) when `CLAUDE_CODE_SESSION_ID` is absent —
nothing else it can do is a safe guess at identity. Every other failure
exits `1` with one line on stderr; **a caller must never fail its own work
because a stamp failed** — treat its exit code as advisory, the same way a
caller of `bin/fleet-record` treats a paged record.

A repeat stamp updates `updated_at` and never lowers `kind`. The three kinds
rank `backfill < pushed < opened`, so a stronger claim (a stamp made from the
session's own environment) is never overwritten by a weaker one (an
inference from printed text) — including the other direction: `backfill`
run after a real `stamp` leaves that row's `kind` alone.

`fleet-sessions` owns this table's schema itself (`CREATE TABLE IF NOT
EXISTS`, run by `stamp`/`backfill` on write); `bin/fleet-collect` is never
touched and never asked to know about it.

## `list`

Scans every top-level session transcript (never a `subagents/` one) under
`~/.claude/projects/<slug>/<uuid>.jsonl`, plus the reviewer transcript root
`bin/fleet-collect` also reads (`FLEET_REVIEWER_TRANSCRIPTS`, default
`/Users/Shared/dispatch-review/transcripts`), whose own mtime falls inside
`--hours` (default 24). For each:

- `session_uuid` — the transcript's filename stem (verified against
  `CLAUDE_CODE_SESSION_ID` live on this host; the same fallback
  `bin/fleet-collect`'s `scan_file` uses when a transcript's own `sessionId`
  field is absent).
- `host_session_id` — from a `session_link` row for this `session_uuid`, or
  `null`. Never read out of the transcript itself; it has no field for it.
- `title`, from the transcript's own `custom-title`/`ai-title` records
  (`custom-title` wins).
- `last_activity` — the transcript's own mtime, UTC ISO-8601.
- `link` — `claude://claude.ai/epitaxy/<host_session_id>`, only when known.
- `kind` — one of:
  - `fleet-orchestrator`, when the project directory slug contains
    `-fleet-work-` and `-branch--` (a dispatch worktree,
    `~/dev/.fleet/work/<repo>/branch--<branch>--<seq>`, after `fleet_slug`
    folds every non-alphanumeric character to `-`). `repo` and `plan` then
    come from `bin/fleet-collect`'s `dispatch`/`dispatch_session` views,
    joined on this session's own `session_uuid` — read-only.
  - `lane`, when the slug instead contains `-lane-read-`
    (`bin/fleet-lane`'s own `read_key = f"lane-read-{plan}-{runner}"`).
  - `review`, for anything found under the reviewer transcript root.
  - `desktop` otherwise.
- `state` — `working`, `waiting`, `idle`, or `unknown`; see "The transcript
  format" below.
- `ask` — the `wrap_up` question, only when `state` is `waiting`.
- `worktrees` — distinct `cwd`s seen in the transcript that look like
  `.../dev/wt/<name>` or `.../dev/<checkout>` (the fleet's own
  `.../dev/.fleet/...` work root is excluded — that is `kind`/`repo`/`plan`'s
  job, not this generic list — and the home directory alone, with no `dev`
  segment reached, yields nothing).
- `repos` — each worktree's `origin` remote, as `owner/name`, read with `git
  remote get-url origin` once per path per `list` run (no network call: this
  reads the configured string, nothing is dialled).
- `prs` — every `session_link` row for this session, plus (for
  `fleet-orchestrator`) the PR `dispatch` names for its lease, if any; each
  carries the forge's current `state` (`open`, `merged`, `closed`, or
  `unknown` when unreadable) and `title`, and — for an `open` one — the
  latest review state per reviewer login and the commit's combined status.
  Read with the implbot token (`bin/fleet-ci`'s own token helper), cached
  60 seconds per `(repo, pr)` in a small JSON file (`--pr-cache`, default
  `~/dev/.fleet/fleet-sessions-pr-cache.json`) — a cache, not data: losing it
  costs one extra read, never a wrong fact.
- `finished` — `true` only when the session has at least one linked PR and
  every one of them is `merged` or `closed`.

## The transcript format, in one place

Read once, in `_state_from_tail`/`_title_of`/`_cwds_of` — this is the Claude
Code CLI's own shape, not this fleet's, and it is read defensively: anything
these functions do not recognise comes back as `unknown`, never a guessed
state (plan 0238 Boundaries).

- A transcript's records carry a `type`: among others, `assistant`, `user`,
  `custom-title`, `ai-title`. Every record that has a working directory
  carries it as `cwd`.
- An assistant record's `message.stop_reason` is `tool_use` while that turn
  is still mid tool-call, and `end_turn` or `stop_sequence` once the turn has
  stopped and is waiting for the next prompt.
- A turn that ends on a question for the owner calls the
  `mcp__ccd_turn__wrap_up` tool earlier in that same turn, with the question
  as its `ask` input.

`state` is derived from the **last `nbytes` bytes of the file only**
(`TAIL_BYTES`, 200 KB), never a full read — some transcripts run to
hundreds of MB and `list` is meant to be run from a live API on every
refresh. `title` and the `cwd` list are read from that same tail plus a
matching bounded read of the file's **head** (`HEAD_BYTES`) — cheap, but a
title or `cwd` set strictly between the two windows on a very large,
long-running transcript is missed. This is the accepted cost of staying
bounded; worktree discovery could instead ride `bin/fleet-collect`'s own
cached pass in a later revision if that limitation ever bites.

Within the tail:

- If the **last** `assistant` record's `stop_reason` is `tool_use`: `working`
  when the file changed in the last 10 minutes, else `idle` (a tool call that
  has gone stale, not a crash this file tries to diagnose).
- If it is `end_turn` or `stop_sequence`: scan backward for the most recent
  `mcp__ccd_turn__wrap_up` call, stopping at the nearest record that is a
  REAL user turn (not a tool result) — a `wrap_up` from an already-answered
  earlier turn must never be read as the session's current question. Found
  with a non-empty `ask`: `waiting`. Otherwise: `idle`.
- Anything else (an unrecognised `stop_reason`, no assistant record at all, a
  file that cannot be opened): `unknown`.

## What never reaches stdout

Only one piece of transcript text is ever printed: the `wrap_up` `ask`,
passed through `bin/fleet-collect`'s own `_redact` (the same credential-shaped
patterns `bin/orchestrator`'s redaction uses) and capped at 300 characters —
redaction runs **before** truncation, so a credential is never left half-cut
and unredacted. Titles are short, operator-chosen labels, not conversation
text, and are not redacted.

## `backfill`

A one-time (and idempotent) catch-up: scans every transcript under
`~/.claude/projects` (never the reviewer root — a reviewer never opens a
pull request) for the exact line `bin/forgejo-open-pr.sh` itself prints on
success, `<owner/repo>#<n> by implbot — <url>`, and writes each distinct
`(repo, pr)` it finds as a `session_link` row with `kind=backfill`. A
transcript that cannot be opened is skipped and counted, never fatal to the
rest of the scan. Because `stamp` and `backfill` share one `kind`-ranking
rule, backfilling after a real `stamp` already landed changes nothing.
