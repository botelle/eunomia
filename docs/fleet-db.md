# fleet.db

`bin/fleet-collect` derives most of `fleet.db` from four sources — three on disk
and one on the forge (CI results, plan 0045) — and
that derived slice is a read-only *view* over history that already exists —
nothing here is authoritative for any decision an automated process makes
about what already happened. The ledger is awareness, not authority; a
queryable copy of it does not change that. If `fleet-collect` is stale or was
never installed on a host, that host's slice of history is simply invisible
here — it is not deleted, disproven, or contradicted anywhere else.

**That is no longer the whole file.** `fleet.db` also holds a second tier of
tables that are not derived from anything and do not go stale: `review` /
`model_price`, written directly from Forgejo by `bin/fleet-reviews`,
`repo_model` / `repo_model_change` (plan 0048), written directly by
`bin/fleet-models`, and `fleet_setting` / `fleet_setting_change` (plan 0068),
written directly by `bin/fleet-config`. Nothing about the DERIVED tier changed
— it is still a
view over history nothing writes back to — but "nothing writes back" stopped
being true of the file as a whole the day `bin/fleet-reviews` shipped, and a
session reading the old sentence designed around a constraint that no longer
held (plan 0048, ADR-0010 §3). See "Two tiers" below for exactly which table
is which, and why it matters on a schema bump.

## Schema

Every durable table is created by `CREATE TABLE IF NOT EXISTS` from its owner's
own `SCHEMA` constant:

- `bin/fleet-config` — `fleet_setting`, `repo_setting`, `host_setting` and their `*_change` tables;
- `bin/fleet-models` — `repo_model`, `repo_model_change`;
- `bin/fleet-reviews` — `review`, `model_price`, plus its `_migrate()`;
- `bin/fleet-lane` — `lane_run`, one row per test-lane run (plan 0100);
- `bin/fleet-depsd` — `dependency_attestation`, `dependency_attestation_change`
  (plan 0180): an owner attestation of an `external:<slug>` dependency, and
  its history. This program has no write path of its own in plan 0180; plan
  0181's `serve`, through its authenticated POST/DELETE, is the only writer.
  Plan 0181 also adds `dependency_hold` (one row per unmet `depends_on` entry
  of a `ready` plan, PK `(repo, plan, dep)`) and `dependency_scan` (one row
  per repository, PK `repo`, recording when it was last scanned and whether
  the read succeeded) — both rebuilt whole, one repository at a time, by
  `serve`'s own `recompute()`, and written by nothing else;
- `bin/fleet-plan-review` — `plan_review_job`, `plan_review_job_change` (plan
  0188): the durable queue for a plan-filing PR's review, keyed by (repo, pr,
  head_sha), and its history;
- `bin/fleet-followups` — `followup_item` (plan 0241, PK `(repo, issue,
  item_key)`: a triage finding's severity, verdict and evidence, with a
  `current` flag so a finding a later triage drops is never acted on again),
  `followup_issue` (PK `(repo, issue)`: the pull request it reviews and its
  `open`/`closed` forge state), `followup_decision` (PK `(repo, issue)`: the
  CURRENT decision — `decision`/`source`/`source_ref`/`decided_at`,
  `acted_at` null until carried out, `act_attempts`) and
  `followup_decision_change` (the append-only history, UNIQUE on `(source,
  source_ref)` — a decision's identity is the EVENT, never the row's prior
  state). `bin/fleet-depsd`'s `/api/v1/followups*` routes (`docs/depsd.md`)
  read and write these same four tables through `bin/fleet-followups`'s own
  functions, never a restated query;
- `bin/fleet-families` — `claude_family` (plan 0261, PK `family`: which full
  Claude version — `cli_model`, from the installed CLI's own answer, or
  `bridge_model` when the owner has set one — is currently IN FORCE for
  `fable`/`opus`/`sonnet`/`haiku`, plus the CLI path and `--version` string
  that answer came from) and `claude_family_change` (the append-only
  history of every move of the version in force, `source` `cli` / `bridge`
  / `bridge-expired`, `paged_at` null until the one page it owes is sent).
  `refresh` is the only writer of `cli_model`/`cli_version`/`cli_path`;
  `bridge`/`unbridge` (owner only) are the only writers of
  `bridge_model`/`bridge_cli_model`. Nothing here is read by anything that
  spawns a model yet — plan 0262 wires that;
- `bin/fleet-watch` — `plan_merge_proof` (plan 0268, PK `(repo, path)`: the
  merge commit that brought a plan file's newest commit into `main`, or that
  none did; `created_at`/`updated_at` REAL `NOT NULL`), created inline with
  `CREATE TABLE IF NOT EXISTS`. It is a pointer, never a proof: every dispatch
  decision re-verifies the merge from the forge. No actor column — fleet-watch
  is the only writer. A missing or unwritable database falls back to walking
  `main`;
- `bin/fleet-collect` — its derived tables, under `PRAGMA user_version`; it
  rebuilds them itself on every sweep, and `fleet-db-migrate` never touches them;
- `bin/mopsus` — `review_probe` and `resume_request`, created inline at write
  time (not yet in a `SCHEMA` constant, so not covered by the migrate);
- talos creates its own tables (`review_attempt`, its `review` writes).

Only a write path used to create a table, so a strict reader on a host that had
never written there refused the store (`no such table: repo_setting`, 2026-09-28).
`bin/fleet-db-migrate` closes that: it applies the `SCHEMA` of `fleet-config`,
`fleet-models`, `fleet-reviews`, `fleet-lane`, `fleet-depsd`,
`fleet-plan-review`, `fleet-followups` and `fleet-families` (and
`fleet-reviews`'s `_migrate`) in one connection, prints `ok <owner> (<n> tables)`
or `FAILED <owner>: <error>`, and exits 0 only if every owner succeeded.
`--dry-run` lists what would be created. Additive DDL only; `FLEET_DB` is respected.

- It is the install step on a new host.
- `fleet-pin-advance` runs the pin's own copy after a verified advance of the
  eunomia pin (never the advancer's). A failure pages once and does not
  un-advance the pin.
- An owner that adds a table to its `SCHEMA` needs nothing else, UNLESS the
  addition is a column on a table `CREATE TABLE IF NOT EXISTS` has already
  created elsewhere — that statement adds no column to a table that already
  exists, so the owner also needs an idempotent `_migrate(con)` (the same
  shape `fleet-reviews`'s own `_migrate` uses for `review.dismissed`/`stale`,
  and `fleet-lane`'s own uses for `lane_run.requested_model`/`model_source`
  below): `_apply` in `bin/fleet-db-migrate` calls it if present, on both the
  real connection and the scratch one `_owner_tables` builds.

### `lane_run.model`, `requested_model` and `model_source` (plan 0190)

A test-lane run's model identity is two separate facts, not one:

- **`requested_model`** — the model `bin/fleet-lane` PINNED before anything
  was spawned (`orchestrator.RUNNERS[runner].model`, the same registry value
  `fleet-models` reads). Known at reservation time, before the vendor CLI
  ever runs, and never overwritten afterwards.
- **`model`** — the model this program BELIEVES actually answered. It starts
  equal to `requested_model`, and is overwritten only when the vendor's own
  result metadata explicitly names a served model (Claude's `modelUsage`,
  muse's `run.usage` event) — never inferred from free-form stdout text,
  which no adapter trusts for this.
- **`model_source`** — which of the two above `model` currently holds:
  `launch-config` (the pin, untouched) or `cli-report` (a vendor's own
  trusted metadata overwrote it). `NULL` on a row written before this column
  existed — an **unknown** attribution, never backfilled from a runner's
  CURRENT registry pin, which can move after the row was written and would
  misattribute history if it were used to guess the row's past.

### `lane_run.second_turn` (plan 0277)

`INTEGER`: `1` when the run sent the vendor a second turn (the antigravity
`ANTIGRAVITY_SECOND_TURN` line, which is outside the hashed `prompt.txt`), `0`
when none was, including every adapter with no second turn. Every run recorded
after the column existed writes one of the two, so `NULL` means only "recorded
before this column", which says nothing about what that lane was sent.
`fleet-meet` reads it from the same row as `prompt_sha256` and treats `1` and
`NULL` as not comparable. `_migrate` adds it with the plan 0190 columns, and
reads `table_info` and runs every `ALTER` inside one `BEGIN IMMEDIATE`, so two
lanes meeting one pre-upgrade database do not race (a `duplicate column name`
is met by re-reading and carrying on).

Codex and antigravity are measured to never report a served model in their
usage metadata, so their rows carry `model_source = 'launch-config'` — the
registry pin, correctly labelled as unconfirmed rather than left `NULL` (the
original gap this plan closes) or claimed as served when it was not.

```sql
-- how often a reported served model differs from what was launched
SELECT runner, requested_model, model, model_source
  FROM lane_run WHERE model_source = 'cli-report' AND model != requested_model;
```

### Tokens, findings and cost, for every model (plan 0197)

**`session` rows for a non-Claude writer (D1).** `fleet-collect` also reads
`~/dev/.orchestrator-transcripts/*.log` — the orchestrator's own writer
output, `bin/orchestrator`'s `transcript_dir()` — and, for a Codex, antigravity
or Muse writer only, writes one `session` row per transcript, `kind` =
`writer-codex` / `writer-antigravity` / `writer-muse`, `id` = `writer/<the
transcript's filename>`, `session_uuid` = the lease it ran under. A Claude
writer transcript is skipped (never a row): that writer is already counted
from `~/.claude/projects`, and `turns`/`tool_calls` stay `NULL` on every
writer row — there is no per-turn breakdown to give them, and `NULL` says so,
where `0` would claim one. The runner and model come from the matching run
log's `writer-start` (or, for an older run or an epeius/hosted writer that
logs no such phase, `routed`) line, found by an exact string match on
`implementer-exit`'s own `transcript` fact — not by parsing the filename, which
cannot safely separate a lease id from an appended fix-round tag. A transcript
this cannot yet correlate (the run log has not landed this sweep) is retried
next sweep, recorded in `ingest.error`, never silently dropped. The runner →
family map comes from `bin/orchestrator`'s own `RUNNERS` registry, loaded
fresh each sweep; if that load fails, the **whole** writer-transcript sweep
is skipped for this run rather than falling back to an empty map — an empty
map would miss every transcript the same way an out-of-scope family does,
and (wrongly) mark each one seen with no error, excluding it from every
future sweep even once the load succeeds again.

**`review.usage_*` and `review.findings_*` (D2/D3).** `fleet-reviews
--backfill` now also reads, from each review's own body:
- `usage_in`, `usage_cached`, `usage_cache_write`, `usage_out`,
  `usage_seconds`, from talos plan 0042's `Review-provenance-usage:` line
  (not yet shipped there as of 2026-11-08, so every column is `NULL` against
  today's reviews). A key the harness wrote `unknown` for is `NULL`, same as
  a body with no such line at all — never a guessed `0`.
- `findings_high`, `findings_medium`, `findings_low`, by the same two rules
  talos `file-followups.py` uses: its ```findings fenced block, exact; its
  `_HEADING`/`_BOLD_SECTION` prose tiers otherwise. A severity a clean read
  never mentions is `0` (a review that states no findings) **only once the
  body opens at least one severity section** — otherwise it never engaged
  the findings format at all, and there is no "states no findings" to read;
  every severity is `NULL`. A block or section this cannot trust —
  malformed, truncated, or prose in a shape neither tier reads — is also
  `NULL`.

The usage columns fill once, like `session_uuid`: `COALESCE(review.col,
excluded.col)` on every re-backfill, because the source is the review's own
posted (immutable) body. `findings_*` does NOT: it is read by this module's
own `count_findings()`, not a fixed-format provenance line, so a bug in it
can write a wrong value, and COALESCE would make that value permanent (`0`
is not `NULL`). `findings_*` always takes the freshly computed value instead
— exactly as idempotent when the parser is right, and the only way a parser
fix ever reaches a row already written.

**`config/model-prices.json` and the API-equivalent cost (D4).** An
owner-maintained, dated, sourced price sheet — never fetched, never derived —
read fresh by `bin/fleet-reviews`' `load_prices()` on every `--report` (a
price correction takes effect on the next run, not the next deploy) and
validated on every read (a missing `checked_on`/`source`, a negative price, or
two rows for one model at the same `effective_from` is a `PriceFileError`, not
a silently mispriced run). `cost_for()` picks the row whose `effective_from`
is the latest on or before the review's own date, prices the run's four token
buckets at that row's per-million-token rates, and returns `None` — never `0`
— for a model with no row at all, or a review with no usage recorded. A
`cache_write` count prices at the row's `cache_write_short` rate: every usage
source this plan reads reports one undifferentiated cache-write count, never
split by TTL, and 5-minute ephemeral caching is every harness's default.
`--report`'s per-model and per-PR sections both show it, labelled
"API-equivalent" even for a subscription run, with a count of how many runs a
missing price or a missing usage record excluded from the total.

## Two tiers, and why the difference is load-bearing

| tier | tables | who writes it | survives a schema-version bump? |
|---|---|---|---|
| derived | `session`, `turn`, `tool_use`, `ingest`, `event`, `dispatch_phase` | `bin/fleet-collect`, from transcripts/ledger/run logs | **No** — dropped and rebuilt from source (see `SCHEMA_VERSION` below) |
| derived from a source that prunes | `ci_task`, `ci_log`, `ci_sync` | `bin/fleet-collect` (through `bin/fleet-ci`), from Forgejo's task list and cihost's `actions_log` | **Yes** — deliberately absent from the drop tuple; see "CI results" below |
| derived, additive | `pull_request`, `pull_request_sync` | `bin/fleet-collect` (through `bin/fleet-pulls`), from Forgejo's cross-repository pull-request search | **Yes** — absent from the drop tuple; adding them needed no bump either (`CREATE TABLE IF NOT EXISTS`), so there is no reason to ever drop them on one — see "Pull requests" below |
| durable | `review`, `model_price`, `repo_model`, `repo_model_change`, `fleet_setting`, `fleet_setting_change`, `repo_setting`, `repo_setting_change`, `host_setting`, `host_setting_change`, `lane_run`, `seat_access`, `seat_access_change`, `followup_item`, `followup_issue`, `followup_decision`, `followup_decision_change` | `bin/fleet-reviews`, `bin/fleet-models`, `bin/fleet-config`, `bin/fleet-lane`, `bin/fleet-followups` | **Yes** — `fleet-collect` never names them, so its `DROP TABLE` sweep cannot reach them |

`DERIVED_TABLES` (the six in the first row, the three `ci_*`, and the two
`pull_request*`) and `DURABLE_TABLES` (the last row) are both **named in
`bin/fleet-collect`**, disjoint, and a completeness test in
`tests/test_config_durability.py` fails when a table in `sqlite_master` is
in neither, so a new table owned by one of THOSE SIX WRITERS
(`fleet-collect`, `fleet-models`, `fleet-config`, `fleet-reviews`,
`fleet-lane`, `fleet-followups`) is unclassified until someone decides. The
views (`dispatch`, `ci_task_dispatch`, `dispatch_session`, `dispatch_cost`)
hold no data and belong to neither set.

**`bin/fleet-depsd`'s four tables are outside both sets, and outside that
test**, because `tests/test_config_durability.py`'s own `_full_schema` builds
its test database from exactly those five writers' `SCHEMA` constants — it
never executes `fleet-depsd`'s. Classified here instead, by what each one
actually is:

- `dependency_attestation`, `dependency_attestation_change` (plan 0180) ARE
  durable in the sense this page means — an owner's decision, recorded
  nowhere else `fleet-collect`'s three sources could re-derive it from — but
  that classification lives in this paragraph, not in `DURABLE_TABLES`.
- `dependency_hold`, `dependency_scan` (plan 0181) are **derived**, not
  durable: `serve`'s own `recompute()` rebuilds both whole, one repository at
  a time, from `plan_files()` + `_plan_dependency_blocks()` — a source that
  survives — every pass. Losing the file costs nothing a later pass does not
  simply recompute. Dropping them on a schema bump would not erase a
  decision; `fleet-collect`'s `SCHEMA_VERSION` bump never reaches them either
  way, since its drop tuple, like its two named sets, only ever names tables
  from the five writers above.

All four are created by `fleet-depsd`'s own `SCHEMA` (`CREATE TABLE IF NOT
EXISTS`, the same idiom every writer here uses) and migrated by
`fleet-db-migrate` alongside the five writers' tables — that part of "Schema",
above, is accurate for all four. What is classified above is only the
derived/durable distinction and `fleet-collect`'s own sets, which do not
reach `fleet-depsd` at all.

**`bin/fleet-families`'s two tables (plan 0261) are outside both sets, and
outside that test, for the same reason.** Both are durable: the CLI's own
answer and any owner bridge are decisions recorded nowhere `fleet-collect`'s
three sources could re-derive them from — a build the CLI is later upgraded
past has no other record of what `fable` used to mean. They are migrated by
`fleet-db-migrate` alongside every other owner's, same as `fleet-depsd`'s four.

The derived tier can always be thrown away and rebuilt, because everything in
it is a re-read of a source that still exists on disk. The durable tier
**cannot** be rebuilt that way — a review's `Review-provenance` line or a
`repo_model` row is a decision someone made, recorded nowhere else in a form
`fleet-collect`'s three sources could re-derive it from. (`repo_model` has since
been given a second copy of its own — see below — but the second copy is the
ledger's *events* and a snapshot, not a re-read of those sources.) Dropping either durable table on a
schema bump would not "rebuild" it; it would erase it. `bin/fleet-collect`'s
drop sweep is a literal, hand-maintained tuple for exactly this reason: on a
`SCHEMA_VERSION` bump it runs `DROP TABLE IF EXISTS` over `("session", "turn",
"tool_use", "ingest", "event", "dispatch_phase")` and nothing else — `review`,
`model_price`, `repo_model`, `repo_model_change`, `fleet_setting` and
`fleet_setting_change` are absent from that tuple on purpose, and
`tests/test_repo_models.py` / `tests/test_fleet_config.py` each assert the
absence of their own tables against the source rather than trusting the
current value.

### The durable tier's second copy (plan 0063)

The two tiers differ in what losing the *file* costs, not only a schema bump.
Everything derived is re-read from a source that survives; a durable table is
the only copy of a decision unless something else holds one. Which "something
else" exists, per table:

| durable table | second copy | recovery |
|---|---|---|
| `repo_model`, `repo_model_change` | the ledger: one `repo-model-changed` event per write (SPEC.md), and the daily snapshot below | `reconstruct_repo_model` in `bin/fleet-models` replays the events into an **absent or empty** `repo_model`; otherwise restore the newest snapshot |
| `fleet_setting`, `fleet_setting_change` | the ledger: one `fleet-setting-changed` event per write (SPEC.md), and the daily snapshot below | `reconstruct_fleet_setting` in `bin/fleet-config`, replayed the same way — and, unlike `repo_model`'s, **wired into `fleet-collect`'s own sweep** (plan 0068 D4), so it runs on every 120-second tick, not only under test |
| `repo_setting`, `repo_setting_change` | the ledger: one `fleet-setting-changed` event per write, carrying `repo` in `detail` and `new: null` for an `unset` (plan 0085) | `reconstruct_repo_setting` in `bin/fleet-config`, wired into `fleet-collect` beside `reconstruct_fleet_setting`; replays the events in order into an **absent or empty** `repo_setting` — never from `repo_setting_change`, which lives in the same file. `reconstruct_fleet_setting` skips these events |
| `host_setting`, `host_setting_change` | the ledger: one `fleet-setting-changed` event per write, carrying `host` in `detail` and `new: null` for an `unset` (plan 0286) | `reconstruct_host_setting` in `bin/fleet-config`, wired into `fleet-collect` after the events sweep (`_reconstruct_host_setting`); replays the events in order into an **absent or empty** `host_setting` — never from `host_setting_change`. The fleet, repo and subscription reconstructions skip these events. Additive tables: no `SCHEMA_VERSION` change |
| `lane_run` | the daily snapshot only (plan 0100): a lane run is a fact no source on this host can re-derive, and no event carries it (`lane-*` events are plan 0104's) | restore the newest snapshot |
| `review`, `model_price` | the forge — the authority for both | `bin/fleet-reviews --backfill` |

**`repo_model` was the only durable state with no second copy** (`fleet.db` had
no backup at all, and `infra`'s `backup/dr-snapshot.sh` does not name it). The
history half of the file is rebuilt by `fleet-collect`; the configuration half is
derivable from nothing but the ledger events and the snapshot. Per plan 0048's
precedence chain a missing `default` row makes a dispatch *stop* rather than
guess — loud, but stopped.

**A restore, never an edit.** `reconstruct_repo_model` writes only into a
`repo_model` that is absent or holds no rows (rows are never deleted — removal is
`disabled = 1` — so an empty table has never carried a decision). If the table
survived, it wins whatever the ledger says, and any row the ledger would have
changed is *reported*: a ledger can be incomplete (a write from before the event
type existed, an events file rotated away), and replaying it over a surviving
table would silently revert configuration. It also refuses to build a table from
a ledger that failed to ingest, and creates nothing when there are no events, so
a fleet that never adopted `repo_model` still sees `NotConfigured`.

**Wired into `fleet-collect`.** After the event sync, each sweep calls
`reconstruct_repo_model(con, ledger_complete=…)` (plan 0063 D2, wired by plan
0076) and prints `describe_reconstruction(report)`: a dropped `repo_model` is
rebuilt on the next tick, and a surviving one that the ledger disagrees with is
*reported and left unchanged*. `reconstruct_fleet_setting` (plan 0068 D4) runs in
the same place, for the same reason.

**What the ledger cannot recover.** Rows written before `repo-model-changed`
existed have no event, and `fleet-models set` to a value already in force writes
nothing, so there is no way to backfill them by re-running it. Until each such row
is next changed, the snapshot is the only copy of it. `repo_model_change` is not
rebuilt from the ledger; its history stays queryable in `event`.

**The snapshot.** `bin/fleet-db-snapshot`, run daily by
`launchd/org.eunomia.fleet-db-snapshot.plist`, writes

```
~/dev/.fleet/snapshots/fleetdb-<UTC stamp>.db      # newest 7 kept
~/dev/.fleet/snapshots/fleetdb-<UTC stamp>.dump/   # the logical dump beside it
```

using SQLite's online backup API and never a file copy: the collector writes
every 120 seconds, and a copied file can open fine while missing rows. Each file
is a single, integrity-checked database (no `-wal` sidecar) built under a
`.partial` name and renamed only when whole, so a name matching `fleetdb-*.db` is
always complete. **This path is what the offline tier should collect.** Staging it
in `operator/infra`'s `backup/dr-snapshot.sh` is a separate change in that
repository and is not made here. (`bin/fleet-snapshot`, which uses `VACUUM INTO`
and writes `fleet-*.db` to the same directory, is unrelated and does not prune
these.)

**The logical dump** (plan 0063 D4a). Each `.dump/` directory holds one
`<table>.jsonl` per durable table: one row per line, keys sorted, rows in
primary-key order, so a durable row changed between two days is a one-line diff
between two dumps (`diff -r` the two directories). It is small, readable when you
want to know what the configuration used to say, and independent of SQLite. It is
**not the restore path**: it holds the durable tier only, so a database built
from it alone has configuration and no history, and looks healthy while missing
everything `fleet-collect` would have rebuilt from transcripts a lost machine no
longer has. The physical snapshot restores; the dump is for reading, diffing and
porting. Rotation removes a dump with its snapshot.

**WAL.** `fleet.db` runs in `journal_mode=WAL` so a writer no longer blocks
readers (`collect.log` had recorded `database is locked`, and the lynceus API
reads the same file the collector writes). It is set by each writer *at open*,
not by a one-off pragma: journal mode is persistent, so a hand-run pragma looks
fixed until a copy restored in `delete` mode arrives with nothing to set it
again. `bin/fleet-models`, `bin/fleet-config`, `bin/fleet-collect`,
`bin/fleet-reviews` and `bin/fleet-depsd` each do this at open.

## `dispatch_session` and `dispatch_cost`: what a run and its reviews cost (plan 0076)

Two more views, **DERIVED** like `dispatch`, computed at query time from rows
that already exist — so they link every run already on disk, with no re-ingest.

**`dispatch_session`** — one row (`lease`, `seq`, `session_uuid`) per implementer
run that links to exactly one session. A *pair* is an `implementer-start` and the
`implementer-exit` after it in `dispatch_phase`; the initial run and each `-r<n>`
fix round is its own pair. The pair's `cwd=` becomes a project slug the way the
CLI derives it — **every character outside `[A-Za-z0-9]` becomes `-`**, so `/`,
`.` **and `_`** fold (`…/work/operator_s_eunomia/…` is
`…-work-operator-s-eunomia-…`) — and it matches the **top-level** `session` row
(`parent_uuid IS NULL`) of that project whose `first_ts` lies in the pair's window
widened by one second each side. **One match links; none or several yield no
row.** A join is unique or it is absent: a time-window guess is a derived number
standing in for a measured one, and it is wrong silently when reviews run in
parallel. `fleet-collect` prints `dispatch_session: N of M implementer pair(s)
linked, K unlinked` on every sweep. The slug function, `fleet_slug`, is defined in
`bin/fleet-collect` and **must be registered on a connection** (`register_functions`)
before either view is queried — `sqlite3` on the command line cannot see it.

**`dispatch_cost`** — per linked implementer session (`kind='implementer'`) and per
linked review round (`kind='review'`, joined through `review.session_uuid`):
`processed` (`in_tok + cache_read_tok + cache_write_tok`), `output` (`out_tok`),
`turns`, and `minutes` (`julianday(last_ts) - julianday(first_ts)` × 1440, one
decimal). An unlinked run or round has **no row**. `review.session_uuid` is filled
from the `session=` field of a `Review-provenance` line (talos plan 0007); the
reviews before that field existed stay NULL and are never backfilled by window.
The view reads `review`, which `bin/fleet-reviews` creates, so it can only be
queried once that table exists. Tokens are the unit; **no dollars** — every
session here runs on a subscription, and an API-equivalent figure would read as
a bill. `fleet-plan ledger` prints it; see `docs/plan-ledger.md`.

## The five sources, and what each can and cannot answer

| source | table(s) | can answer | cannot answer |
|---|---|---|---|
| `~/.claude/projects/**/*.jsonl` (Claude Code transcripts) | `session`, `turn`, `tool_use` | what a session/subagent did, when, at what token cost | which plan or lease it was working, or whether its PR merged |
| `~/dev/.fleet/events*.jsonl` (the ledger, SPEC.md "Event record") | `event` | that a lease/PR/plan transition happened, at what timestamp, with what `detail` | *why* an implementer session behaved as it did, or the phases inside a run — the ledger is nearly all point-in-time transitions, not a stream |
| `~/dev/.fleet/work/logs/<lease>.log` (orchestrator `RunLog`) | `dispatch_phase` | the phase-by-phase story of one dispatch: routed, ran, verified, reviewed, stewarded, and the exact fact set `log.note()` recorded at each step | the ledger's cross-repo, cross-lease view, or anything from before D2 shipped (older runs have no run log to ingest) |
| Forgejo's `/actions/tasks` and cihost's `actions_log` (plan 0045) | `ci_task`, `ci_log`, `ci_sync`, view `ci_task_dispatch` | what every CI task was and how it ended; **why** a task that did not succeed failed (its redacted log); which dispatch a task belongs to | why a **green** task did anything (no body is kept for one); a failed task whose log is over the cap, pruned, or unreadable (each says so on its row); tasks of a repo the collector's token cannot see |
| Forgejo's cross-repository pull-request search (plan 0223) | `pull_request`, `pull_request_sync` | a pull request's current state and when it opened/closed/merged; who opened it; whether its description names a plan; whether a trusted filing tool filed it, and under what name, if any | current review state, comment threads, or anything about a pull request of a repository that was never in `config/repos.conf` — this is a point-in-time index of the forge, never the forge itself. **It does not answer "is this repository still tracked"**: a repository removed from `repos.conf` stops gaining new rows, but rows indexed while it was tracked are never deleted and stay queryable (see "Pull requests" below) |

Questions that need the **forge**, not this DB: current PR review state,
whether a PR is still open, comment threads, and whether a CI task is
running *right now* — `fleet.db` freezes
whatever `pr`/`sha`/`detail` a ledger event carried at emit time; it does not
poll Forgejo. `dispatch.pr` and `dispatch.outcome` are exactly as fresh as
the last `fleet-collect` sweep and the last thing the orchestrator logged,
never fresher.

## Schema

```
session(id, session_uuid, project, parent_uuid, kind, first_ts, last_ts,
        turns, tool_calls, in_tok, out_tok, cache_read_tok, cache_write_tok,
        models, title, first_prompt)
turn(session_id, seq, message_id, ts, model, in_tok, out_tok,
     cache_read_tok, cache_write_tok)
tool_use(session_id, ts, name, target)

event(ts, actor, type, repo, pr, sha, lease, detail_json, source, line)
dispatch_phase(lease, seq, ts, phase, pr,
                rc, timed_out, seconds, peak_rss_mb, orch_rss_mb, rss_samples,
                detail_json, source, line)

ingest(path, size, mtime, ingested_at, error)   -- shared by the three file sources

ci_task(repo, id, name, run_number, head_branch, head_sha, event, display_title,
        status, workflow_id, url, created_at, updated_at, run_started_at,
        log_state, log_detail, log_zbytes, log_checked_at, fetched_at)
ci_log(repo, task_id, body_z, raw_bytes, cap_bytes, redactions, captured_at)
ci_sync(repo, attempted_at, succeeded_at, error)

pull_request(repo, number, state, opened_at, closed_at, merged_at, author,
              plan_marker, intakebot_marker, filed_by_user, filed_by_name,
              forge_updated_at, created_at, updated_at)
pull_request_sync(id, attempted_at, succeeded_at, error, complete_through,
                    backfill_page, walk_started_at, repos_digest,
                    window_since, window_page, created_at, updated_at)
```

`ingest.path` is a namespaced key so the three file sources can never collide
(the CI source keeps its own keys — `(repo, id)` — and never touches `ingest`):
a transcript's key is its path relative to `PROJECTS`; an event file's key is
`events/<filename>` (`events.jsonl` or an `events-<stamp>.jsonl` archive); a
run log's key is `logs/<lease-id>.log`. All three are re-scanned only when
`(size, mtime)` changes since the last successful ingest, and a changed file
has ALL of its previous rows for that key deleted and replaced — never
appended to — which is what makes replaying an already-ingested archive, or
re-running against a file that grew, produce identical row counts.

### `event`

One row per ledger line (SPEC.md "Event record"). `lease` mirrors the
record's top-level field, which SPEC requires **null** on `plan-*` events —
their lease id instead rides inside `detail_json.lease`, so a query that
needs it does `json_extract(detail_json, '$.lease')` (the `dispatch` view
below does this for you).

### `dispatch_phase`

One row per `RunLog.note()` call, parsed from `<ts> <phase> k1=v1 k2=v2 ...`
lines. `seq` is 1-based and monotonic per lease, independent of any gaps a
skipped or malformed line might leave in the source file's line numbers
(`line`, alongside `source`, is the file-position identity used for
idempotent re-ingest; `seq` is the ordering identity a query wants). Every
fact the phase carried lands in `detail_json`; `rc`, `timed_out`, `seconds`,
`peak_rss_mb`, `orch_rss_mb`, and `rss_samples` are additionally lifted into
their own columns, but **only** on the `implementer-exit` row that carries
them (D4) — every other phase leaves them `NULL`.

## `dispatch`: a view, not a table

Every column `dispatch` reports is fully derivable from `event` and
`dispatch_phase`. A table would be a second copy of the same facts that a
collector bug could let drift out of sync with its own source rows; a view
costs nothing to keep correct because it has no state of its own to migrate.
It is dropped and recreated on every run (not gated behind `SCHEMA_VERSION`,
unlike the tables) — a view carries no data, so changing its definition
never needs a rebuild-from-source, and gating it behind the schema version
would mean a query fix sits inert until an unrelated version bump ships it.

One row per **lease** — not per plan, and not per repo. A plan retried after
a stranded run (`--001` died, `--002` resumed) produces two leases and two
`dispatch` rows, each with its own phase history; nothing here merges them,
because the orchestrator itself never merges them (a `--002` resume attaches
to a fresh branch history and gets its own `RunLog`).

Columns: `lease`, `repo`, `plan_id`, `session`, `started_ts`, `log_path` (all
from the `start` phase — absent if the run's log never reached that line, in
which case they are `NULL`, not blank strings, so a consumer can tell
"unknown" from "empty"), `current_phase` / `current_phase_ts` (the
highest-`seq` phase row for the lease), `pr` (the most recent phase row that
carried one — `verified`, `review-approved`, `steward-start`/`-end` all do),
`outcome`, `terminal`, `failure_reason` / `failure_log` / `failure_transcript`
(from a matching `plan-failed` ledger event, D7), and `rc` / `timed_out` /
`seconds` / `peak_rss_mb` / `orch_rss_mb` / `rss_samples` (from the lease's
`implementer-exit` phase, D4).

A lease can appear in `dispatch` from the ledger alone, with every
phase-sourced column `NULL`: if `RunLog` itself never opened (a full disk —
see `bin/orchestrator`'s own docstring on `RunLog`), the run still emits
`plan-failed`, and that lease must still be a row here rather than silently
missing. This is the same "absent must not look like zero" discipline
`operator/lynceus` documents for its own sources: a lease with no phase
history reads as "no phase data available", never as "zero phases happened".

### The terminal-phase rule

A lease is **terminal** iff:

- the ledger carries a `plan-failed` or `plan-done` event naming it (`outcome`
  is `'failed'` or `'done'` respectively), **or**
- its phase stream reached `steward-end` (`outcome` is whatever `state` that
  phase recorded — typically `merged` or `closed`).

**`review-approved` is deliberately NOT terminal.** The gap between
`review-approved` and `steward-end` is exactly the window where an approved
PR is sitting open, waiting on a human to merge it — `bin/orchestrator`
stewards it the whole time rather than releasing the lease. A dispatch whose
`current_phase` is `review-approved` and has sat there for an hour is not
stuck; it is doing precisely what it should. Folding that gap into
"terminal" (or, symmetrically, alerting on it as "stalled") would manufacture
exactly the false signal Boundary 3 warns about: nothing here gates on
`dispatch`, but a human reading a dashboard built on it would.

## The stuck-dispatch query (Definition of Done)

Dispatches whose latest phase is more than N minutes old and are not
terminal:

```sql
SELECT lease, repo, plan_id, current_phase, current_phase_ts
FROM dispatch
WHERE NOT terminal
  AND current_phase_ts < strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-30 minutes');
```

## The "why did this run die" query (D7)

```sql
SELECT lease, repo, plan_id, failure_reason, failure_log, failure_transcript,
       rc, timed_out, seconds
FROM dispatch
WHERE repo = 'operator/ares' AND plan_id = '0001-ranged-standoff-core'
  AND outcome = 'failed';
```

Answers "why did this die, and where is its log/transcript" without opening
either file — every field it returns was already written by the run itself
(`plan-failed`'s `detail.reason`/`detail.log`/`detail.transcript`, and
`implementer-exit`'s `rc`/`timed_out`/`seconds`); the query only spares a
human from re-deriving them by hand.

## CI results (plan 0045)

"Why is this build red" is a query, the way "what is this dispatch doing" is.

```
fleet-ci failures lynceus            # the failing tasks, newest first, with body state
fleet-ci show lynceus 2825           # one task's stored body (redacted)
fleet-ci missing lynceus             # tasks with no body, and why
```

These read `fleet.db` read-only; there is no `ingest` command, because
`bin/fleet-ci` is a **source inside `fleet-collect`, not a second writer**. The
collector loads it every sweep; the tables above are created by
`fleet-collect`'s own `SCHEMA`, so there is one owner of the schema and of
`PRAGMA user_version`. A standalone writer that stamped its own version would stop
every existing source from ingesting on every 120-second tick, with one line in
`collect.log` to show for it.

### What is stored, and why not everything

- **`ci_task`** — every task, from `/api/v1/repos/{owner}/{repo}/actions/tasks`:
  the columns the API returns, plus `repo` (which is in the request path, not the
  response). `name` matters: this repo's own CI is a two-label matrix, `tests (cihost)` and
  `tests (cihost-linux)`, and without it two tasks per push are indistinguishable.
  There is **no `conclusion`** and no completion timestamp; `status` carries the
  result and `updated_at` is the nearest thing to when.
- **`ci_log`** — a body, and only for a task whose `status` is not a success
  (`failure`, `cancelled`, or any other terminal status). zlib over the *redacted*
  text; the original is never stored. On the day this was designed the host held
  2,679 logs, 27 MB compressed, against a 54 MB `fleet.db`: storing every body
  would roughly double it to carry output for runs nobody reads.
- **`ci_sync`** — per repo, when it was last tried, when it last succeeded, and
  the error if the last try failed. This is what separates "no failing tasks" from
  "the collector could not ask".

**Measured 2026-09-20 (36 repos visible to the collector's token, 3,132 tasks):**
2,729 `success`, 224 `skipped`, 148 `failure`, 31 `cancelled`. So **179 bodies, 5.7%**
of tasks, `1.5 MB` stored (`10.8 MB` before compression; the largest, `operator/ares`
task 467, is 1.5 MB decompressed / 155 KB compressed, and ingests under the cap). The
CI tables came to 3.6 MB in a scratch database, against the 54 MB `fleet.db`. A
first full backfill took 12 s; a steady sweep with nothing new takes ~2 s and makes
no ssh connection at all. If the failure fraction ever stops being a small fraction,
the cap and the retention are the two things to revisit.

### Configuration

Everything has a default that works on opshost, so the launchd unit needs no edit.

| variable | default | what it does |
|---|---|---|
| `FLEET_CI_SOURCE` | on for `~/dev/.fleet`, off for any other tree | `0` turns the source off (a host that cannot reach cihost); `1` turns it on for a relocated tree. Off by default off the real tree because this source reads the real forge and cihost, which a relocated tree cannot redirect |
| `FLEET_CI_REPOS` | every repo with Actions the token can list | comma-separated `owner/name` list instead |
| `FLEET_CI_LOG_HOST` | `forgehost` | ssh alias for the machine Forgejo runs on, which holds `actions_log` (cihost until 2026-11-29); `local` reads this machine's own tree and dials nothing |
| `FLEET_CI_LOG_ROOT` | `/opt/homebrew/var/forgejo/data/actions_log` | the tree on that host |
| `FLEET_CI_LOG_CAP` | `2097152` | decompressed bytes above which a log is recorded `over-cap` |
| `FLEET_CI_BUDGET` | `90` | seconds a sweep may spend on this source, under the 120 s cycle |
| `FLEET_CI_TOKEN_CMD` | `~/bin/fetch-forgejo-token.sh` | command printing the Forgejo token |
| `FLEET_FORGEJO_URL` | `http://forge.example:3000` | the forge |

### `log_state`: absent must not look like zero

A failed task with no `ci_log` row is never ambiguous, because its `ci_task` row
says which of these it is (and `log_detail` says more):

| `log_state` | meaning |
|---|---|
| `not-failed` | `success` or `skipped`: no body by design |
| `in-progress` | not finished, so its log is not final; re-read until it ends |
| `pending` | failed, body not fetched yet — or the last attempt failed (`log_detail` says why) |
| `stored` | a `ci_log` row exists |
| `over-cap` | read, but decompresses past the cap (2 MiB); **not stored, not truncated** — its compressed size is in `log_zbytes` and `log_detail` |
| `absent` | no file at the path `log_detail` names |
| `unreadable` | the file exists and could not be fully read (bad zstd, a stat error, no zstd); nothing partial is kept |

A truncated capture is never stored: a log that could not be read whole is
recorded as such, and `ci_log.cap_bytes` records the cap in force so a later
change of cap is visible. An `absent` or `unreadable` log is retried while the task is
under a day old (Forgejo finishes a task and archives its log a moment apart) and is
final after that, so a log pruned upstream is not asked for every two minutes forever.

On a host whose pin has not advanced, `fleet.db` has **no `ci_*` tables at all**, which
is normal. `fleet-ci` says so and exits 2 — *"has no ci_task table … This is NOT 'no
failing builds'"* — rather than answering an empty list.

### Where the logs come from, and the limits of that

`/opt/homebrew/var/forgejo/data/actions_log/<owner>/<repo>/<id % 256 as %02x>/<id>.log.zst`
on the machine Forgejo runs on (`forgehost`). The ledger is on opshost, so:

- **One ssh per sweep, no master.** All the bodies a sweep wants travel over one
  connection (`ControlMaster=no`, `ControlPath=none`, `BatchMode=yes`), and a sweep
  that owes none dials nothing. macOS's TIME_WAIT is 30 s against a 120 s cycle, so
  one dial per cycle is 720 a day and 0.25 sockets in TIME_WAIT on average; the
  2026-08 incident was ~90,000. Needing more than one connection per cycle is a
  different change, not a stretch of this one. The paths go on **stdin**, never in the
  command, so nothing derived from a task reaches a shell.
- **Decompression is on that machine, by absolute path** (`/opt/homebrew/bin/zstd`, run by
  `/usr/bin/python3`). launchd and ssh both hand a process a PATH with no brew, so
  `command -v zstd` reports an installed tool missing; and the pinned interpreter has
  no `zstandard` module (it reaches the stdlib in 3.14). The remote reads at most
  cap+1 bytes of output, so a log that expands enormously is refused there, not after
  it fills a disk.
- **It reads files and the normal API only.** It does not read Forgejo's database
  (coupling to an internal schema that upgrades without warning) and does not use the
  admin token, which is retired from fleet processes: the token is the implbot
  helper's, via `FLEET_CI_TOKEN_CMD` — *not* `FLEET_TOKEN_CMD`, which on this fleet can
  name the admin helper — and a command naming an admin helper is refused.
- **Retention is not established.** As of 2026-09-20 cihost holds 3,135 log files and
  the oldest is task 1, written 2026-06-02 — 110 days, nothing pruned yet. No
  retention key is set in cihost's Forgejo config, so Forgejo's default applies, and
  what that default is was not confirmed here. If Forgejo does prune, this data has
  the same floor problem the transcript data has: history before the floor is
  unrecoverable from this source, which is why `ci_*` are not dropped on a schema bump.
- **Coverage is what the collector's token can see.** cihost holds logs for repos the
  implbot account cannot list (a few `bakeoff-*` repos among them); their tasks are
  not in `ci_task`, and the missing repos do not appear as failures.

### `ci_task_dispatch`: the join to a dispatch

The `dispatch` view has no sha column, and `event.sha` is only ever filled by hand.
The orchestrator writes the **8-character** head sha into the run-log facts of
`ci-bound`, `ci-waiting`, `ci-slow`, `ci-resolved`, `ci-none`, `ci-timeout`, `ci-unreadable`,
`review-dispatch` and `review-round`, so that is the key that exists:

```sql
substr(ci_task.head_sha, 1, 8) = json_extract(dispatch_phase.detail_json, '$.sha')
```

then lease → `dispatch`, **qualified by repo** (two repos can share a prefix). It is
a view, dropped and recreated each run, like `dispatch`. One row per
*(task, lease)*: two leases that both looked at one sha are both listed. A task with
no matching dispatch is still a row, with `lease` NULL.

```sql
SELECT task_id, name, status, lease, plan_id, dispatch_outcome
FROM ci_task_dispatch WHERE repo = 'operator/lynceus' AND status = 'failure';
```

It cannot say *which* CI run a dispatch's verdict came from when the branch was
pushed more than once between two `ci-*` facts — only which tasks ran at a sha the
dispatch named.

### Redaction

A build log is the fleet artifact most likely to contain a credential, and this file is
read by atlas and by lynceus, which is published. Text is redacted **before** it is
stored, and the stored text carries the **rule name, never the matched span**
(`[redacted:aws-key-id]`); `ci_log.redactions` holds counts by rule name and nothing
else. The contract is a table of credential shapes in plan 0045, each proven by its own
test in `tests/test_fleet_ci.py`. None of the fleet's three older definitions
(`_SECRETISH` in `bin/fleet-collect`, `config/secret-patterns.conf`,
`bin/fleet-leak-watch`'s `FINDINGS`) is a superset of the others — the conf omits 40-hex
deliberately, `_SECRETISH` omits `AKIA`, the PEM header and `hvs.`, and its keyword
branch fires only when a name *ends in* a keyword, so `AWS_SECRET_ACCESS_KEY=` passes
all of them — so `bin/fleet-ci` has its own, and **two of its choices are deliberate and
cost something**:

- **Every standalone run of 40+ hex digits is redacted, git shas included.** A Forgejo
  PAT is 40 hex and looks exactly like a sha. The task's `head_sha` is a column, outside
  the redacted text, so the cost is shas *inside a log line*.
- **An assignment is redacted up to whitespace, not end of line**, so
  `TOKEN=x npm test` loses `TOKEN=x`, not the command; the price is that
  `password: two words` keeps its second word.

Storing failures only shrinks this surface; it does not remove it. The free-text
columns of `ci_task` (`name`, `head_branch`, `display_title`) get the shape rules only,
not the keyword or hex rules, which would mistake a commit title for a credential.

**Nothing automated may gate on these tables** (SPEC Principle 3). They are as fresh as
the last sweep — `fleet-ci` prints `synced <time>` or a `WARNING` naming the failed
sync above every answer — and a collector that is behind must not become an input to
control flow.

## Pull requests (plan 0223)

One row per pull request of every repository `config/repos.conf` names, so a
reader can answer "which pull request landed this plan, and what state is
this plan's work pull request in" without asking the forge for it. Filled
by `bin/fleet-pulls`, a source inside `fleet-collect` in exactly the shape
`bin/fleet-ci` is: no `ingest` subcommand, no separate schema, one
`sync(con)` the collector calls every sweep.

```
fleet-pulls status             # the sync row, counts by state, plan-marked rows
fleet-pulls show lynceus 42    # one row, as JSON
```

### What is stored, and why not the title or the body

- **`pull_request`** — one row per `(repo, number)`: its state (`open`,
  `closed`, or `merged`), when it opened/closed/merged, the forge login that
  opened it, a `Plan: <id>` marker read from its description if the first
  matching line has one, whether its description opens with the exact text
  a specific filing tool writes, and — only when that marker is set **and**
  the opener is that tool's own forge account — a filer's forge user id and
  display name, read from one specific hidden HTML-comment line in the
  description and nowhere else.
- **Never the title. Never the body.** A pull request's description is free
  text a partner or a session wrote, and this file is read by Lynceus,
  which is published. The description is read once, used to derive the
  facts above, and discarded; none of it is a column.
- **`pull_request_sync`** — one row, always `id=1`: when the index was last
  swept, when it last succeeded, the error if the last sweep failed, how
  far a full backfill walk has gotten (`backfill_page`, `walk_started_at`,
  `NULL` when none is running), the instant the index is complete through,
  the repository list the running walk covers, or (once it finishes) the
  one the last finished walk covered (as a digest, never the list itself —
  it is already in `config/repos.conf`), and the window of an incremental
  sweep cut short before it finished (`window_since`/`window_page`, `NULL`
  otherwise). This is what separates "the index has not caught up yet"
  from "nothing changed". The digest is checked on every resume, not only
  when a walk is not running: a repository added to or removed from
  `repos.conf` while a full walk is between sweeps restarts that walk from
  page 1 under the new scope, rather than finishing under a scope some of
  its already-read pages never saw.
- **Rows are never deleted.** A repository removed from `repos.conf` stops
  gaining new rows on the next sweep, but the rows this source already
  wrote for it while it was tracked stay in `pull_request` and stay
  queryable — the index is additive only. A reader that needs "is this
  still a tracked repository" asks `config/repos.conf` (through
  `bin/fleet-models`' `_conf_repos()`), never this table.

### Trust, and what it does not cover

The hidden `intakebot-filed-by` comment is read **only** from a pull request
whose forge author is the `intakebot` account and whose description starts
with that tool's own filing marker — never from the visible "Submitted
by ..." sentence, which is prose for people and the filing tool may reword
it. This is a necessary check, not a sufficient one: **anyone with write
access to a repository can edit the description of a pull request after
it is opened**, Forgejo's pull-request API does not record who last edited
a description, and this source has no way to tell an edited description
from the one the filing tool wrote. The name this writes to
`filed_by_name` is a label shown on the owner's own console. **It is never
evidence of who did something** — only evidence of what the description
said the last time this source read it.

The name rule is deliberately narrow and is never widened or repaired on
read: at most 40 characters, at least one letter, and every character a
Unicode letter, a combining mark, a space, or one of `. ' -`. A name typed
by a partner and shown in an app is exactly the kind of text where a
reader looser than the writer is how markup reaches a screen; a name that
fails the rule stores the filer's user id with no name, never a repaired
or truncated one.

### Where a name ends up, in full

**`filed_by_name` is not kept out of backups.** `bin/fleet-db-snapshot`
copies the whole database file every day with SQLite's online backup API
(the newest seven `fleetdb-*.db` kept, the path the offline tier is meant
to collect), and `bin/fleet-snapshot` copies the whole file too. Only the
logical `.dump/` — the durable tier's JSON mirror — excludes it, because
`pull_request` is not in `DURABLE_TABLES`. So a name that reaches this
column is in `fleet.db`, in every physical snapshot of it, and in whatever
the offline tier keeps of those. This was asked and settled during this
plan's own review (#1525): an earlier draft said the opposite, the owner
was told the true position, and the answer on 2026-11-14 was "Keep it in."
Neither snapshot program is changed by this plan.

### Configuration

| variable | default | what it does |
|---|---|---|
| `FLEET_PULLS_SOURCE` | on for `~/dev/.fleet`, off for any other tree | `0` turns the source off; `1` turns it on for a relocated tree — the same rule `FLEET_CI_SOURCE` follows, and for the same reason: this source reads the real forge, which a relocated tree cannot redirect |
| `FLEET_PULLS_BUDGET` | `15` | seconds one sweep may spend on this source; a request already in flight may run past it — the budget bounds what this source STARTS, not the sweep |
| `FLEET_CI_TOKEN_CMD` | `~/bin/fetch-forgejo-token.sh` | the same token-helper variable `bin/fleet-ci` reads — shared on purpose, so both forge sources hold one rule and one refusal of an admin helper |
| `FLEET_FORGEJO_URL` | `http://forge.example:3000` | the forge |
| `FLEET_FORGE_OWNER` | `operator` | the owner every repository in `config/repos.conf` is scoped under |

### How a sweep stays small

The first sweep (or a sweep after a repository is added to or removed from
`config/repos.conf`) is a **full walk**: every page of the forge's
cross-repository pull-request search, oldest reach not required, newest
page first, resumable at the stored `backfill_page` if a budget runs out
partway. Every later sweep is a **window**: one request asking only for
pull requests updated since 300 seconds before the index's last complete
instant, which on a quiet repository set is a single page holding fewer
than the page size — one request, not one per repository. A window cut
short by the budget resumes at its own stored page before a new window
starts; `pull_request_sync.complete_through` never moves until whichever
sweep finishes draining it.

**Nothing automated may gate on this table either** (SPEC Principle 3). It
is as fresh as the last sweep, never fresher — this is a point-in-time
index of the forge, not the forge itself, and plans 0224/0226 that read it
for a filing or a work pull request's state read it with exactly that
understanding.

## Usage tables (plan 0269)

`job_usage`, `host_usage` and `usage_pull` hold what `fleet-usage` measured
(`docs/fleet-usage.md`). They are **derived**: `fleet-collect` fills them from
the mirror of each host's files under `~/dev/.fleet/usage/` and re-reads any
file whose size or modification time changed. They are in `DERIVED_TABLES` but
not in the rebuild-drop tuple, and they needed no `SCHEMA_VERSION` change
(`CREATE TABLE IF NOT EXISTS`, as for `ci_*`); `PRAGMA user_version` stays 3.

Every table has `created_at` and `updated_at` and no actor columns, since no
user writes them. `source` is the mirror path relative to `usage/`, **including
the host directory** (`buildhost/jobs-20261206.jsonl`), and is what a re-read
deletes by, so re-reading one host's day file never touches another host's rows
for that day. `created_at` is the file's own `first_seen`, `minute` or
`cycle_at`; `updated_at` is when this row was written. Rows go in with
`INSERT OR IGNORE`, so a `job_id` written twice by an agent that restarted is
kept once.

| table | key | holds |
|---|---|---|
| `job_usage` | `job_id` | `host`, `kind`, `key`, `repo`, `identity` (JSON), `identity_note`, `first_seen`, `last_seen`, `peak_rss_bytes`, `cpu_seconds`, `ticks`, `gaps`, `agent_version` |
| `host_usage` | `(host, minute)` | `mem_used_bytes`, `mem_free_bytes`, `load1/5/15`, `sims_booted`, `colima_vm_rss_bytes`, `models` (JSON), `gpu_mem_used_mb`, `probe_status` (JSON) |
| `usage_pull` | `(host, cycle_at)` | `status` (`ok`, `unreachable`, `agent-not-running`, `gap`, `update-failed`), `detail` |

`NULL` in `host_usage` means that value could not be read, never zero.

### `job_usage_ci`: a view that names a CI job when it can

CI job names are matched when a report runs, not stored. The view joins each
`ci` row of `job_usage` to `ci_task` on repo and head sha, keeping tasks whose
`run_started_at`..`updated_at` window overlaps the job's
`first_seen`..`last_seen`. With exactly one such task the row takes its `name`
and `workflow_id` (`ci_name`, `ci_workflow_id`); with none or several they are
`NULL` and `ci_candidates` is the number found. Nothing is guessed, and a
`ci_task` row that arrives later is used on the next read.

## What this collector must never become

Nothing in `bin/fleet-watch` or `bin/orchestrator` reads `fleet-collect`'s
**derived** tables to decide anything, and this plan does not change that.
The moment a dispatcher consults `session`, `event`, `dispatch_phase`, `ci_task` or the
rest of the derived tier, a collector that is behind — or a host where it was
never installed — becomes a silent input to control flow, which is exactly
the failure mode Principle 3 (the log is awareness, not authority) exists to
prevent. `fleet-collect` also never creates, moves, truncates, or rotates
anything under `~/dev/.fleet/` other than `fleet.db` itself: it reads the
live tree other processes depend on, and never writes to it.

**`bin/orchestrator` reading `repo_model` is not that failure mode.**
Plan 0048 has it read that one durable table to route the implementer
(`resolved_implementer_env`, replacing `DEFAULT_RUNNER` as the first choice).
The risk this section guards against is specifically *staleness* — a
dispatcher trusting a fact `fleet-collect` has not gotten around to refreshing
yet — and `repo_model` cannot be stale in that sense: `bin/fleet-models`
writes it directly, `fleet-collect` never touches it, and uninstalling
`fleet-collect` entirely would not change what it resolves to. Consulting a
directly-written, always-current config table is an ordinary read of
configuration; consulting the derived history tier to decide anything remains
the thing this collector must never become.

**`bin/fleet-watch` reading `fleet_setting` (plan 0068) is the same case,
read-only and direct.** `cycle()` resolves `dispatch_cap` every poll via
`fleetconfig.resolve_setting`, opened `mode=ro` against `fleet.db` itself —
never through `fleet-collect`'s derived tables, and never cached beyond one
cycle. A `fleet.db` that is absent, locked, or lacks the table falls back to
`FLEET_WATCH_CAP`/the built-in default rather than stopping dispatch, which is
the one deliberate difference from `repo_model`'s missing-`default`-row
*stop*: a per-repo runner choice with no answer is a routing decision with
nothing safe to guess, where the dispatch cap is a throttle whose failure mode
is the old value.

## Plan 0278: `pull_request_sync.window_started_at`

`pull_request_sync` gains `window_started_at` (TEXT, NULL when no incremental window is
pending). It is set when a window starts and cleared when it finishes; a finished window
sets `complete_through` to it. `fleet-collect` adds the column to an existing database
with an idempotent `ALTER TABLE ... ADD COLUMN`; `SCHEMA_VERSION` does not move.
