# Whether a subscription qualifies for new Auto work

`fleet-quota qualify <repo> <position> <runner> [--json]` (plan 0236) answers
one question: may this SEAT's subscription take new Auto work right now, and
if not, why not? It is read-only — the cached UsageBar snapshot (`latest.json`)
and the gate rows in `fleet.db`, nothing else — and nothing routes on its
answer yet (plan 0237 does). It never probes a model and never moves a gate;
`docs/quota-gate.md` is the gate itself.

Exit `0` qualifies, `75` does not, `1` means it cannot be judged (an unknown
runner, a `SEAT_UNKNOWN` seat, an unreadable `fleet-config`, or an unreadable
`fleet.db`).

## The three window states

A seat that spends no subscription (`needs` is `None` or `api_key`: the
hosted per-token runners and every local epeius runner) always qualifies,
reported as `{"qualifies": true, "billing": "per-use", "next_reset": null}`.
Nothing below applies to it.

Every other seat is judged on a set of **windows** — UsageBar quota keys —
and the existing gates for its scopes: `session`, `weekly`, `model:<bucket>`,
`credential` and `credential:<principal>` for a Claude seat, `vendor:<account>`
(plus `vendor:gemini-argon` for Argon) for a vendor one. `credential` is the
Claude account's own token (`docs/quota-gate.md` D6), so it is never one of a
vendor seat's scopes — a closed Claude credential never holds a Codex,
Gemini or Muse seat. Each window is one of:

- **fresh and below its limit** — counts toward qualifying;
- **fresh and at or above its limit** — disqualifies;
- **unknown** — absent from the snapshot, older than 30 minutes, or
  unreadable. Disqualifies exactly like being at the limit: a missing reading
  says nothing about headroom, and routing on one has sent work into a
  subscription that had already stopped.

**The subscription qualifies only when every one of its windows is fresh and
below its limit, AND the existing gates for this seat's scopes are open.**
One window at or above the limit disqualifies, so does one unknown window, so
does one closed gate — whichever is checked first is the one named in
`reason`.

## Which windows, and whose limit

A seat's windows are its subscription's `expected_windows`
(`fleet-config get expected_windows --subscription <label>`), **plus** the
seat's own model bucket where its model has one: `fable` for a Fable model,
`argon-weekly` for Gemini's Argon model. The bucket is added here and only
here — a seat's own model bucket is never one of the subscription's
`expected_windows` (that key is refused outright, see below).

The limit is `auto_use_limit_percent` for the subscription (default 80), **per
window** — except the seat's own model bucket, which is held to
`model_use_limit_percent`'s entry for that bucket when one is set (amended
2026-11-17: a model may roll off Auto before its whole subscription), and to
`auto_use_limit_percent` otherwise. So with `fable=50` set on `claude`, a
Fable seat (`sub-fable`) stops qualifying once `fable` reads 50%, while a
Sonnet or Opus seat on the same subscription is still judged on `weekly` at
80% — untouched, because `fable` is never one of its windows.

A window UsageBar reports that is **not** one of a seat's windows is always
logged under `inventory_gap` — whether or not it crosses the limit — and
still held to the limit for `qualifies` (disqualifying only when fresh and at
or above it, same as any other window) — UNLESS it is a `3p-*` quota (no
runner spends one) or another model's own bucket (`argon-weekly` reported
alongside a Gemini Flash seat, `fable` alongside a Sonnet or Opus one):
neither of those is a gap, because nothing was ever supposed to account for
them on this seat.

### Measured defaults (UsageBar `latest.json`, 2026-11-16 03:39Z)

| account | reports | `expected_windows` default |
|---|---|---|
| claude | `fable`, `weekly` (**no `session`**) | `weekly` |
| codex | `session`, `weekly` | `session\|weekly` |
| gemini | `session`, `weekly`, `argon-weekly`, `3p-5h`, `3p-weekly` | `session\|weekly` |
| muse | `session`, `weekly` | `session\|weekly` |

Claude reports no `session` today, so its default must not name one — a
default naming a window the account never reports would hold that
subscription forever. `expected_windows` may not be empty, may not name a
`3p-*` key, and may not name any model's own bucket (`fable`, `argon-weekly`):
those belong only to the runners of that model, never to the whole
subscription, and are added in automatically where they apply.

## A venture's own, unmetered subscription

A venture implementer spends its OWN subscription, which UsageBar never
meters (`bin/orchestrator`'s `runner_account` already answers `None` for this
exact seat; `principal_of(repo)` names a principal other than `operator`).
`qualify` never reads that `None` as per-use: it disqualifies with the reason
`"unmetered subscription"`. The same runner reviewing (`code_reviewer`, or
any non-implementer position) is judged normally, on `claude` — reviewer
seats always spend the operator's own subscription, whatever repository they
review.

## `next_reset`: an ordering hint, never part of `qualifies`

The earliest future reset among a seat's own weekly-type windows (a key that
is `weekly` or ends in `-weekly`, never `3p-*`): the owner's configured
`reset_schedule` for that window's next occurrence when one is set, else that
window's own `resetsAt` from the snapshot, else nothing. A reset time has
been wrong by two days before (`docs/quota-gate.md`), so it never decides
`qualifies` — only which of several qualifying runners plan 0237 prefers
(soonest-reset-first, "use it or lose it").

## Per-subscription configuration (`fleet-config ... --subscription <label>`)

`<label>` is one of `claude`, `codex`, `gemini`, `muse`; any other value is
refused.

- `auto_use_limit_percent` — an integer 1-100, default 80.
- `expected_windows` — a `|`-separated, non-empty list of quota keys (see
  above for what is refused).
- `model_use_limit_percent` — optional, `|`-separated `<bucket>=<percent>`
  items. A bucket must be one of THAT subscription's own model buckets
  (`fable` for `claude`, `argon-weekly` for `gemini`); any other key —
  another account's bucket, a subscription window, a duplicate bucket — is
  refused before any write. Default empty (no override anywhere).
- `reset_schedule` — optional, `|`-separated `<window>=<weekday> HH:MM
  <IANA zone>` items. Defaults (the owner's known weekly resets,
  2026-11-03): `claude` Tuesday 11:00, `gemini` Wednesday 17:37, `muse`
  Sunday 18:00, `codex` Wednesday 20:47, all America/New_York, all on
  `weekly`.

Same change rows, `fleet-setting-changed` events (`subscription` in the
detail) and ledger rebuild as `fleet-config`'s repo-scoped keys — see
`docs/declared-behaviour/fleet-config.md`.
