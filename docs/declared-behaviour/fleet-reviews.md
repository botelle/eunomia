### bin/fleet-reviews

declared

**Purpose.** Builds and reports a table of code reviews in the fleet's
history database, backfilled read-only from the forge for a configured
reviewer identity — because the history database's own session records
can't reconstruct which pull request or repository a review was about.

**Exit codes.**
- `0`: success, whether run with `--backfill`, `--report`, both, or
  neither (neither defaults to `--report`).
- `1`, grouped: no history database exists yet at the configured path; the
  configured token-helper command failed, timed out, or produced no
  usable token; one or more paginated forge requests failed partway
  through a backfill (reported with a count and a sample of the failing
  requests, so a partial run is never silently reported as complete).
- argparse's own exit 2 on malformed CLI arguments.

**Pricing.** `cost_for` applies a model's `long_context` tier only to one
request's token counts. The `review` table holds whole-run totals, so the
report prices every review at base rates (plan 0270; the 2026-09-02
single-prompt-versus-multi-turn error) and adds a footer line counting the
priced reviews whose total input passed their model's threshold, whose cost
may therefore be understated.

**Writes.**
- Database: creates (if absent) a review table and migrates in any
  missing columns on an older one; rows are upserted keyed on the forge's
  own review id, so a review's state can be corrected on re-run without
  duplicating rows. Plan 0197: `--backfill` now also reads each review's
  own body for talos plan 0042's `Review-provenance-usage:` line (tokens
  and seconds a reviewer's harness reported) and for its HIGH/MEDIUM/LOW
  finding counts, by the same two rules talos `file-followups.py` uses
  (its ```findings fenced block, exact, and its heading/bold-section prose
  tiers otherwise); both sets of columns fill once and are never
  overwritten on a later backfill, the same rule the session-id column
  already followed. A body that cannot be read this way stores every such
  column `NULL`, never `0`.
- No write back to the forge — every call is a read; no forge object is
  created or modified.
- Reads `config/model-prices.json`, an owner-maintained price sheet (plan
  0197), fresh on every `--report` call; a malformed file (missing
  `checked_on`/`source`, a negative price, or two rows for one model at
  the same `effective_from`) is caught and reported to stderr rather than
  raised, and the report continues with every cost shown as `—`. Plan
  0263: a model with no price row of its own is priced instead at the
  rate of the Claude version it replaced, read from `bin/fleet-families
  previous` and walked back up to five hops; the figure that comes out is
  marked `~` everywhere it is shown, never silently presented as exact.
  A model of another vendor, or a chain that never reaches a priced id
  within five hops, still shows `—`.
- Stdout: `--backfill` prints a one-line count summary; `--report` prints
  a fixed-width table (repository, pull-request number, review rounds,
  approval count, finding counts by severity, an API-equivalent cost, and
  review time span), a totals line naming how many of the underlying
  reviews that cost excludes, a second fixed-width table of the same
  facts grouped by model, one `estimated: <model> priced as <predecessor>`
  line per model priced this way, and a standing caveat about a field
  this table cannot reliably report. Every cost figure that includes an
  estimated one — the model's own, the pull request's, and the grand
  total — carries a leading `~`; a report with no estimated cost carries
  none.

`UNDECIDED:` a second table for pricing data (`model_price`) is created by
every run but nothing in this file ever reads or writes to it — plan 0197
answered the same need with a file instead (`config/model-prices.json`,
above), and this table remains declared as future-use schema only, now
with no plan expected to claim it.

