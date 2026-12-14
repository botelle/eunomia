## Records

The three record shapes below restate `SPEC.md`'s "Event record", "Lease
record", and "Change-request record" sections for this audience: field
name, type, and meaning, with no example values — `SPEC.md`'s own examples
carry values not appropriate for this document. On any disagreement
between this section and `SPEC.md`, `SPEC.md` is right and this section is
wrong.

### Event record

One JSON object per line, appended to the fleet's event ledger under its
own lock.

| field | type | meaning |
|---|---|---|
| ts | string | UTC timestamp the event was recorded |
| actor | string | the acting session's id, or an attributed killer/actor for a small set of event types that name one explicitly |
| type | string | one of the closed event types listed below |
| repo | string or null | `owner/name` the event concerns, or null for a fleet-scoped event |
| pr | integer or null | the pull request number the event concerns, or null |
| sha | string or null | a commit sha whose meaning depends on the event type (a pull request's head commit for most `pr-*` events; the merge commit on the default branch for a merge or deploy event) |
| lease | string or null | the lease id for a lease-scoped event, else null |
| detail | object | a producer-defined object, shape depends on `type`, defaults to empty |

### Lease record

One JSON file per lease.

| field | type | meaning |
|---|---|---|
| id | string | the lease's own id |
| resource | object | what the lease grants (see the nested fields below) |
| type | string | (inside `resource`) one of `branch`, `paths`, `sim`, `service`, `budget` |
| repo | string | (inside `resource`) `owner/name` — for `branch` and `paths` resources |
| branch | string | (inside `resource`) the branch name — for `branch` resources |
| globs | array of strings | (inside `resource`) path globs the lease covers — for `paths` resources |
| host | string | (inside `resource`) the host the resource is scoped to — for `sim` and `service` resources |
| udid | string | (inside `resource`) a bound simulator's identifier — for `sim` resources, filled at activation |
| service | string | (inside `resource`) the supervised unit's own name — for `service` resources |
| tokens | integer | (inside `resource`) the token allotment — for `budget` resources |
| holder | string or null | the session holding the lease, or null on an unclaimed pool row |
| granted_by | string | the session or process that granted the lease |
| state | string | one of `assigned`, `active`, `released` |
| ttl_minutes | integer | how long the holder's liveness may go stale before the lease is considered orphaned |
| created | string | UTC timestamp the lease was created |
| activated | string or null | UTC timestamp the lease was activated, or null |
| note | string | a free-text note naming the lease's purpose |

### Change-request record

One JSON file per change request.

| field | type | meaning |
|---|---|---|
| id | string | the change request's own id |
| repo | string | `owner/name` the change targets |
| lane | string | the lane that filed the request |
| target | string | the path the change targets |
| intent | string or null | a prose description of the requested change; at least one of `intent`/`patch` is required |
| patch | string or null | a unified diff of the requested change; at least one of `intent`/`patch` is required |
| for_pr | integer or null | the pull request the change supports, if any |
| state | string | one of `filed`, `applied`, `rejected` |
| filed | string | UTC timestamp the request was filed |

### Event types

The closed v0.2 event-type set restated from SPEC.md's Event record
section. Additions require a change to that section.

`session-spawned` `session-stopped` `session-killed` `lease-assigned`
`lease-activated` `lease-released` `lease-orphaned` `lease-takeover`
`cr-filed` `cr-applied` `pr-opened` `pr-pushed` `review-posted` `pr-armed`
`candidate-testing` `pr-merged` `pr-bounced` `token-minted`
`token-revoked` `deploy-started` `deploy-verified` `budget-checkpoint`
`plan-dispatched` `plan-done` `plan-failed` `plan-blocked` `plan-question` `question-answered`
`capability-published` `pin-drift` `repo-model-changed` `seat-access-changed`
`fleet-setting-changed` `plan-requeued` `review-requeued` `followup-triaged`
`followup-closed` `quota-closed` `quota-opened` `lane-dispatched`
`lane-skipped` `lane-ended` `credits-window-opened`
`credits-window-closed` `credits-spent` `credits-cap-reached`
`credits-reservation-expired` `credits-refused` `credits-grant-given`
`credits-grant-revoked` `credits-job-spent` `auto-resolved`.
