### bin/reviewslots.py

undeclared — library module

Holds the review pools (plan 0320, ADR-0038): one pool per meter account
(`POOLS`: `claude`, `codex`, `gemini`, `muse`, the accounts `bin/fleet-quota`
meters), each as large as the `review_slots` fleet key says (1 to 12 slots, 3
each by default). A slot is a file under `<fleet-dir>/locks/review-slots/`
(`<pool>.<n>.lock`) held by a non-blocking `flock`, so a holder that dies frees
it with its process. `acquire(pools)` takes one slot in every pool named, or
none, and never blocks or sleeps: a miss releases whatever it took and names every
full pool. `free(pool)` counts free slots, as advice only, from the pids each holder records in its slot file: it never locks a slot, so it cannot make a concurrent `acquire` miss. Holders left above a size that was lowered still count toward the pool, so concurrency never exceeds the new size; a sweep or the queue that finds a pool full waits for them to end. `pools_for_seats`
names the pools a review of a position's seats may spend, `pool_for_scope` the
pool a gate probe takes. The module also owns mopsus's "wants a pool" marker
(`<fleet-dir>/locks/review-slot-wanted`, naming the pools mopsus's waiting work
needs, fresh for 660 s) and the reason text a queued job waiting for a slot
carries (`slot_wait_reason`, `parse_slot_wait`; a wait that only reflects an older job's claim on a pool is marked `; behind an older job` and reserves nothing on later passes). Loaded by path by
`bin/mopsus` and `bin/fleet-plan-review` (and so `bin/fleet-depsd`), and by
`bin/fleet-config` for the pool names; not run directly. It loads neither
`bin/orchestrator` nor `bin/fleet-models`: its callers hand in the modules they
already hold.

Deployment: because `bin/fleet-config` loads this file, it is a required
companion of `fleet-config` wherever that is deployed by file list, notably
the forge broker's deployment, whose fleet-watch import of `fleet-config`
fails without it (every repo then reads UNDETERMINED). That deployment's file
list is not in this repository and must gain `bin/reviewslots.py` before it
takes this change.
