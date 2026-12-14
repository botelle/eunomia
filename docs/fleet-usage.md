# fleet-usage — what each fleet job used (plan 0269)

*Owner, 2026-12-05: "do we have any quantification on which are the memory and
cpu hogs?" — then widened: "not just CI job, but every seat job".*

`bin/fleet-usage` measures, for every job the fleet runs, the peak memory its
process tree held and the CPU time it used, so that each host's limit for each
kind of job (ADR-0035, `docs/host-limits.md`) can be set from measurements. It
changes no job, workflow, runner or limit.

## The parts

- **`fleet-usage agent`** runs on every host that takes fleet work — opshost,
  cihost, buildhost and gpuhost today — as `operator`, from a service unit. Every
  second it runs `ps` once and attributes every process to a job.
- **`fleet-usage pull`** runs on opshost once a minute and takes each host's new
  bytes over one `ssh` (no master, so it adds no sockets to the August
  budget: three hosts at one dial a minute is 4,320 dials a day).
  The same connection carries each host's limits file when it changed
  (`docs/host-limits-file.md`).
- **`fleet-collect`** reads opshost's mirror, `~/dev/.fleet/usage/<host>/`, into
  `job_usage`, `host_usage` and `usage_pull` (`docs/fleet-db.md`).
- **`fleet-usage report`** ranks job types from those tables.

Each host keeps 14 days of its own files, so an outage of opshost or the network
shorter than that loses nothing; a longer one shows as a `gap` row in
`usage_pull` rather than as a quiet period.

## What a job is

| kind | what the agent looks for | what is kept |
|---|---|---|
| `ci` | every descendant of `forgejo-runner daemon` that names, or sits below a process that names, a job's working directory | the directory, the runner kind, and the repository and head sha from the job's `event.json` |
| `orchestrator` | `bin/orchestrator` with a repo, a plan path and a lease (`--ready` is a probe, not a run) | repo, plan id, keyed by the lease |
| `review` | `dispatch-review.py` | repo, pull request, the reviewer's model |
| `lane` | `bin/fleet-lane` | repo, plan id, runner; keyed by sha too |

A job ends when nothing has belonged to it for 120 seconds, so the pause
between two `run:` steps of one CI job stays one job. When one job runs below
another (a review started by an orchestrator) the inner job's processes are
the inner job's only; no process is counted twice.

Per job it keeps `peak_rss_bytes`, the largest total RSS of the whole tree at
any single tick (not the sum of each process's own peak), and `cpu_seconds`,
the sum over every process seen of that process's largest cumulative CPU time.
Once a minute it records the host: memory, load, booted simulators, Colima's VM,
the models the local model server has loaded, and GPU memory.

Only identity fields are stored. Never a command line and never an
environment, because argv and environments can hold tokens; a value read from
argv is kept only if it has the shape of a repo, a pull request number, a lease,
a sha or a model name and does not look like a credential.

## What the numbers do not mean

Every figure is a **lower bound**.

- A process that lives less than one tick (1 second) can be missed.
- Summed RSS counts shared pages once per process that maps them.
- **A loaded model's memory belongs to the model server, not to a job.** It is
  recorded per host each minute (`host_usage.models`) and never charged to a job.
- **Simulators run outside every job's tree**, under `launchd_sim`, so a job is
  not charged for them. The host's booted-simulator count is recorded instead.
- **Container CI jobs (`cihost-linux`, `ci-linux`) are not measured one by
  one.** Their processes are inside Colima's VM, which macOS `ps` cannot see.
  The VM's own RSS is recorded per host and `report` names the gap. Measuring
  inside the VM is a separate change.
- "Could not tell" is not "nothing ran". An unreachable host, a stopped agent, a
  failed `ps` and a timed-out probe are each recorded as such (`usage_pull`,
  `host_usage.probe_status`); none closes a job or reads as an idle host.

Jobs are not wrapped in `/usr/bin/time -l` and no rusage or dtrace hooks are
added: that would change every workflow in every repo and every seat's launch
path, and the owner asked for a measurement, not a migration.

## Relation to `dispatch_phase.peak_rss_mb`

The orchestrator samples its implementer session's process group every two
seconds and records `peak_rss_mb` in `dispatch_phase`. That is one job kind on
one host and has no CPU time. It is unchanged. `fleet-usage` measures
alongside it and covers every kind on every host; for an orchestrator job the
two are close but not equal, because the sampler follows the implementer's
process group and `fleet-usage` follows the orchestrator's whole tree.

## Reading it

```
fleet-usage report --since 1d            # job types, largest peak RSS first
fleet-usage report --host buildhost --kind ci --json
```

`ci` rows are grouped by repo, workflow and job name, plus the runner kind. The
name comes from the `job_usage_ci` view, which names a job only when exactly one
`ci_task` of that repo and head sha overlaps it in time; otherwise the group is
`unmatched`.

Installing: `docs/operating.md`, "fleet-usage".
