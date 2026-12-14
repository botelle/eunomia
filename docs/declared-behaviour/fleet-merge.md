### bin/fleet-merge

declared

**Purpose.** Merges, as the agent merger account, the pull requests ADR-0019 §4
allows on an autonomous repository: a `src` pull request under a live plan, or
that plan's `tests` pull request. Every other pull request is left alone and
the deciding check is logged. It is mechanical: no model is called. Subcommand:
`once` (one pass).

A pull request touching a `critical: true` repository group's paths in the
model policy (`config/model-policy.json`) is also left alone, at check `4b`
(`t3b` for a `tests` pull request) — the owner's merge under ADR-0031 §6,
left unmerged and logged but, unlike check 4's protected paths, never paged.
A `critical: true` group never makes a repository itself autonomous: check 1
(autonomy) still runs first, and a critical repository is still not touched
at all. An unreadable or unverifiable model policy or vendored catalog is
undecidable, not "no critical paths" — it pages and merges nothing. The
critical-path read is loaded by the check itself, not at start-up: a reader
that will not load makes each pull request that needs check 4b undecidable (a
protected-path pull request keeps its owner-ready page, noting the read
failed) and nothing else stops. Once per episode `bin/fleet-alarm` is run to
send a `fleet-merge hold: critical-path read failed` page, which names only
the exception class and, for a syntax error, its file and line.

A `src` pull request whose only remaining failure at check 9 (integration
tests) is a non-pass test still merges when every such test is discharged
(plan 0231, ADR-0006 §8's amendment) — but only once a non-pass test really
is the only remaining failure: a lane the findings record as `not_run`, or
one whose `run.outcome` is not `"ran"` (timeout, collection-error, refused),
refuses outright before any test is read, since such a lane contributes no
test entries a per-test discharge could ever see. Only then does discharge
read a `triage.json` beside the findings document, for this exact findings
digest, head, plan and repo, with no `failure`, whose `dispositions`
classify every one of those tests `test-harness-gap` for its own lane runner
(never the triager's raw, unverified output), each such disposition closed
(`action: "close"`, `closed: true`) with an integer `pr`, each such lane's
pull request closed and not merged right now on a fresh forge read, and at
least one test in the findings still `pass`. Any other class, a missing or
duplicated test, a disposition with a non-integer `pr`, a stale or
mismatched `triage.json`, a reopened or merged lane pull request, or no
passing test at all refuses there instead, naming the first such condition
that failed. The refusal reads `<n> of <m> tests are not pass; triage: <why>`
(check `9 integration tests`). Logged as
`merged (check 9: <k> lane tests discharged as test-harness-gap)` rather
than `merged (all checks hold)` when it merges this way.

For a `src` pull request, when the repository's own `main_tests_contexts`
setting (read the same way as `autonomy`) names one or more commit-status
context prefixes, every prefix must match at least one status context on the
head and every context any prefix matches must be `success` there (plan 0233
D1) — a cancelled run posts `failure` and is read as `failure` here. A prefix
with no matching context refuses `8 ci: no context for <prefix>`; a matched
context that is not `success` refuses `8 ci: <context> is <state>`. A
repository with no such setting, or whose database does not exist at all,
keeps check 8 exactly as it reads without this rule. A `tests` pull request
never reads this setting.

A `tests` pull request's `Tests-for:` plan may be at any status on `main`
except `abandoned` (plan 0229 D1 relaxes check `t2` from `ready`/`done`); an
`abandoned` plan refuses there and the pull request is closed under D2(b).
Once every other check holds for a `tests` pull request, a title starting
`WIP:` or `[WIP]` (case-insensitive) is PATCHed, unconditionally, to drop the
prefix; the pull request is then re-read, and the merge is refused this pass
— no merge, but the PATCH has already gone out — if that PATCH failed, the
re-read failed, the head had already moved by the time of the re-read, or
the title still reads as WIP after it. Each of those four failures is logged
once per pull request head, never retried and never paged: a failed PATCH is
left for the next pass exactly like a failed merge, since a lane that lands
on a later pass with the prefix already gone needs no title step at all.
Check 11 then runs, same as always, as the last forge read before the merge
call (plan 0229 D1). A pull request landed this way logs
`merged (dropped WIP prefix)`.

A `tests` pull request that can never land is **closed** instead of being
decided at all: either a reviewer account withholds at its current head (the
same test `bin/orchestrator`'s `approval_stands` applies, restated rather
than imported) and the plan's `Plan: <id>` pull request has already merged,
or its `Tests-for:` plan is `abandoned` on `main` (plan 0229 D2). The first
case upserts the lane onto an issue of its own
(`Lane-closed-for: <plan>`, one line per lane, written and read back by the
`agent_merger` account — never `fleet-triage`'s `Lane-defects-for:`), then
both cases post a comment, close the pull request, and post a second,
confirming comment — in that order, so a failed write at any step leaves the
pull request open for the next pass to retry. A
`lane-closed-unlanded-confirmed` marker, or plan 0176's own
`lane-closed-confirmed` marker, already at the current head means a person
reopened it, and it is left alone until the head moves again.

A pull request that passed every other check still merges only while
`bin/fleet-watch`'s record of its repository's `main` test state, read
read-only from its own file once per repository per pass before any pull
request is looked at, is usable (parses as an object,
`written_at` at most ten minutes old) and names `main`'s current tip — read
fresh here, the last forge read before the merge call — with a state of
`green` or `none` (plan 0228 D1), and, when `green`, a `provisional` field
that is not `true` (plan 0230 D2). `red`, `running`, `unknown`, a provisional
`green` and a moved tip all refuse there and page nothing; an unusable record
also refuses there and pages, once per repository per episode, not once per
pull request, and only once a pull request actually reaches this check while
the record stays unusable — never merely because the record is unusable. A
record's own `tip` is null only when `fleet-watch`'s own branch read failed
(its `state` is then `unknown` too), reported as `unknown`, not as a moved
tip. `none` never holds, matching `bin/fleet-watch`'s own "pages nothing,
holds nothing" for it. At most one pull request merges per repository per
pass, since a merge moves `main`'s tip and every other pull request there is
then refused at this check as "main moved" until the next pass re-reads the
record. A `tests` pull request additionally requires the latest
`eunomia/meeting` status on its head to be `success`, created by the
`agent_merger` account (check `t5 meeting`, plan 0228 D4), the same rule
check 7 applies to `eunomia/deps`, AND carry a description starting `met:`
(plan 0249 D1b) — the one description a real meeting result is given;
`fleet-deps` also posts `success` there for a pull request that is not a
lane at all, and a status outlives a body edit at the same head, so the
state alone certifies nothing. It refuses and logs but never pages. The
matching tip alone is not proof the tip's own tests ran: `bin/fleet-watch`'s
walk can record `green` for a tip that itself carries no tests context yet,
inheriting an older commit's result (issue #1182). Plan 0230 closes that gap
in `bin/fleet-watch`, which marks such an inherited `green` (or `red`)
`provisional` while the tip is younger than five minutes and walks `main`
again rather than settling on it; this check reads the `provisional` field
only for `green`, and reads a record with none (every one `fleet-watch`
writes before it restarts itself onto this plan's code) as not provisional.

**Refusal reasons of the two checks above, as logged.**
- `11 main state`:
  - `main is red at <sha8>: <failing contexts>`
  - `main's tests are still running at <sha8>`
  - `main's state is provisional: fleet-watch has not read the new tip's own tests yet`
  - `main's test state is unknown`
  - `main moved to <tip8>; its state is not read yet`
  - `main's test state is not readable (<which>)`, where `<which>` is `no record`,
    `unparseable record` or `record <n> minutes old`. This is the one that pages:
    title `fleet-merge cannot decide`, body `<repo>: main's test state is not
    readable (<which>)`.
- `t5 meeting`:
  - `no eunomia/meeting status on the head`
  - `eunomia/meeting is <state>`
  - `eunomia/meeting was created by <account>`
  - `eunomia/meeting is success but not a meeting result (<description>)`

**Exit codes.**
- `0`: a pass completed, including one where some pull requests were
  undecidable (those page) or the repository list could not be read (paged,
  nothing checked).
- `2`: a refused run (no token from the configured helper, or the token's
  account is not the agent merger; nothing is merged and it pages), or a
  missing or unknown subcommand.

**Writes.**
- A merge of a pull request that passed every check, with the checked head
  commit as the expected head so a later push makes the forge refuse it. Never
  schedules an auto-merge, never rebases, never pushes, never retries a failed
  merge in the same pass.
- One log line per merge and per refusal past the autonomy check, naming the
  pull request, the head commit and the deciding check — a merge where check
  9 discharged one or more non-pass tests as `test-harness-gap` names the
  count instead of saying "all checks hold"; a pull request blocked
  on the same check at the same head is logged once — except check 11 (`main`
  state), where the kind of reason (red, running, unknown, provisional, moved
  tip, not readable) is also part of "the same", so a pull request held first
  by a moved tip and then by a red `main` at the same head logs both. Check 9
  (integration tests, including each of its discharge conditions) carries the
  same per-reason kind, so a pull request held first by, say, a missing
  `triage.json` and then by a test reclassified at the same head logs both.
  A `src` pull
  request touching a protected path (check 4) does not stop there: every
  later check still runs, and the refusal logged is whichever one of those
  fails, or check 4 again if none do.
- A push notification for an undecidable read or an identity failure, through
  the same channel as the other watchers (except the critical-path hold page,
  below), and marker files recording which
  episodes have been paged. The same channel also carries, once per pull
  request head, a page for a `src` pull request refused only at check 4 with
  every later check holding (sent by `bin/fleet-alarm` instead when check 4b
  could not be read, see below): title "Ready for your merge", body naming the
  repository, pull request number, plan, head and protected path, and the
  pull request's web URL. It also carries, once per repository per episode, a
  page for a repository whose `main`-state record (check 11) is unusable:
  title "fleet-merge cannot decide", body naming the repository and the
  reason (no record, an unparseable one, or one too old). A pull request
  refused at any other check, or at check 4 together with a later one, never
  pages — including one refused at check `4b`/`t3b` (critical paths) or at
  check 11 for any reason but an unusable record, which never page even
  alone.
- A model policy or vendored catalog that cannot be read, or whose hash no
  longer matches its pin, pages (as any other undecidable read) and merges
  nothing.
- Never touches a critical repository, not even to comment, including never
  reading its `main`-state record.
- Its only non-merge writes (plan 0229): a title PATCH dropping a `tests`
  pull request's `WIP:`/`[WIP]` prefix once every other check holds (D1);
  and, for a `tests` pull request that can never land, an issue
  (`Lane-closed-for: <plan>`, withheld lanes only), two comments and a close
  PATCH (D2). D1's title PATCH is attempted once, never retried and never
  paged: a failure (the PATCH itself, the re-read, a moved head, or a title
  that still reads as WIP) is logged once per pull request head and left for
  the next pass, exactly like a failed merge. D2's writes are retried up to 3
  times (2s, then 8s) on a transport failure or a 5xx, then page once
  through `fleet-watch notify`; a 4xx or an exhausted retry leaves the pull
  request for the next pass — except the confirming comment, which a closed
  pull request no longer reaches through the open-pull-request list at all,
  so it is retried from a local record instead, kept until that comment is
  confirmed posted.
- Pages that do not go through the watchers' channel (plan 0301): the
  `fleet-merge hold: critical-path read failed` page, once per episode under
  the `critical-read` marker, and the `Ready for your merge` page of a
  protected pull request whose check 4b could not be read, are both sent by
  running `bin/fleet-alarm` as a child process (angelia only), because the
  watchers' channel loads `bin/orchestrator`, which may be what failed. A
  failed hold-page delivery is not retried in the same pass; its one-line
  status goes to the log and the recorded page. Every other page, including
  the per-pull-request `fleet-merge cannot decide`, still goes through the
  watchers' channel.
- Stdout: the log lines.

