### bin/fleet-record

declared

**Purpose.** Writes one change record per pull request merged to `main` of
a fleet repository into a local clone of `operator/recordstore`, then
pushes it over ssh. Runs as the recorder account, never the author,
reviewer or merger, and records what the forge shows without judging it.
Subcommands: `once`, `backfill --since DATE`, `publish`.

**Exit codes.**
- `0`: the pass completed; nothing to record is also `0`.
- `1`: an identity failure, a repository the recorder could not read, a
  record that failed schema validation, or a push still rejected after its
  one retry. Each also pages through `fleet-watch notify`.
- `2`: malformed flags.

**Writes.**
- `records/<owner>/<repo>/<YYYY>/<MM>/<merge_sha>.json` in the evidence
  clone: one JSON object per merge, shaped by `config/change-record.schema.json`.
  An existing record is never rewritten.
- `backfill/<owner>/<repo>.json` once a backfill of that repository finishes.
- Under `publish`: files from the attestation spool under `reports/**` and
  `protection/**`, never overwriting an existing path.
- The evidence clone's `origin` URL, set to the configured remote on every pass.
- One git commit per pass, pushed to `origin/main` of the evidence clone.
- Stdout: one line per record written.

