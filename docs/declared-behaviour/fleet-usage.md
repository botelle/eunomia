### bin/fleet-usage

declared

**Purpose.** Measures what every fleet job used — the peak memory its process
tree held and the CPU time it consumed — on the host that ran it, and brings
those measurements to the ledger host. Four subcommands: `agent` (each host
measures its own jobs), `pull` (the ledger host takes every host's files),
`install <host>` (puts the agent and its service unit on a host), and `report`
(ranks job types from the database). argparse; an unknown subcommand or option
exits `2`.

**Exit codes.**
- `agent`: runs until stopped; it never exits `0` on its own. A tick that
  raises is reported on stderr and the next tick runs. It re-executes itself
  (same process id) when its own file changes on disk.
- `pull`: `0` after a cycle, whatever each host's outcome — a host's outcome is
  a line in the pull log, not an exit code. A cycle that finds another cycle
  still running exits `0` having done nothing.
- `install`: `0` when the agent and unit were written and the service was
  started; `1` when the remote step failed or gave no usable reply; `2` for a
  host name that is not lower-case letters, digits and `-`.
- `report`: `0` on success; `1` when the database has no usage tables yet; `2`
  for a `--since` that is not a number followed by `d`, `h` or `m`.

**Writes.**
- `agent`, under `~/.local/state/fleet-usage/` on its host:
  - `jobs-YYYYMMDD.jsonl` (UTC date of `last_seen`): one line per finished job.
  - `hosts-YYYYMMDD.jsonl`: one line per minute.
  - `state.json`, rewritten atomically every 10 seconds: the jobs still open.
  - `heartbeat`, rewritten every tick.
  - `pruned.json`: the name and final size of each day file it deleted for age
    (it deletes its own day files older than 14 days). The pull compares the
    size with its mirror's copy, so a file the mirror held only in part is a `gap`.
  - `agent.log`, when run by the service unit.
  It reads only: `ps`, `sysctl` and `vm_stat` (or `/proc/meminfo` on Linux),
  `xcrun simctl list devices booted -j` on macOS, a job's `event.json`, the
  local model server's `/api/ps`, and `nvidia-smi` where it exists. It never
  signals, renices or kills a process, and it stores no command line and no
  environment.
- `pull`, under `~/dev/.fleet/usage/` on the ledger host: an exact,
  append-only copy of each host's day files in `<host>/`; `pull-YYYYMMDD.jsonl`,
  one line per host per cycle; `pull-state.json` (the installed agent's hash
  each host last reported, and the deleted-file names already reported); a lock
  file. One `ssh` per remote host per cycle (`BatchMode=yes`,
  `ControlMaster=no`, `ControlPath=none`); the ledger host itself is read
  without `ssh`. When the installed agent differs from the pinned file the same
  connection carries the new file, which the host checks against its hash
  before replacing the installed copy.
  The same connection carries a host's limits document when the revision the
  host last reported differs from the current one, in a second stdin block
  (`limits <byte count> <sha256>`, then the bytes; `limits 0` otherwise). The
  host checks the hash and the document's revision, then writes
  `~/.local/state/fleet-limits/limits.json` (directory 755, file 644) through a
  temporary file and a rename; the ledger host writes its own the same way. The
  values come only from `bin/fleet-hosts`. A host with no `config/hosts.conf`
  row is given no file, and nothing is sent when the values cannot be read.
  Format: `docs/host-limits-file.md`.
- `install`: on the host, `~/.local/share/fleet-usage/fleet-usage` (mode 755),
  and one unit — `~/Library/LaunchAgents/org.eunomia.fleet-usage-agent.plist`
  started in the user's GUI launchd domain on macOS, or
  `~/.config/systemd/user/fleet-usage-agent.service` enabled and started with
  `systemctl --user` on Linux. It runs no `sudo`; on Linux, when lingering is
  off, it prints the command for the owner to run.
- `report`: nothing; it opens the database read-only. No forge interaction, no
  lease, no event.

**Shape.**
- A job line in `jobs-*.jsonl`: `job_id` (sha256 of `host`, `kind`, `key` and
  `first_seen`), `host`, `kind` (`ci`, `orchestrator`, `review`, `lane`), `key`,
  `identity` (an object), `identity_note`, `first_seen`, `last_seen` (ISO-8601
  UTC), `peak_rss_bytes`, `cpu_seconds`, `ticks`, `gaps`, `agent_version` (the
  agent file's sha256).
  - `ci`: key is the job's working directory; identity is `repository`,
    `head_sha`, `runner_kind` and `job_dir`. `identity_note` is
    `event.json unreadable` when the repository and sha could not be read.
  - `orchestrator`: key is the lease id; identity is `repo`, `plan_id`.
  - `review`: key is repo, pull request, root process id and the time first
    seen; identity is `repo`, `pr`, `model`.
  - `lane`: key is repo, plan id, sha and runner; identity is `repo`,
    `plan_id`, `runner`.
- A host line in `hosts-*.jsonl`: `host`, `minute` (ISO-8601 UTC to the
  minute), `mem_used_bytes`, `mem_free_bytes`, `load1`, `load5`, `load15`,
  `sims_booted`, `colima_vm_rss_bytes`, `models` (name and size of each loaded
  model), `gpu_mem_used_mb`, `probe_status` (per external probe: `ok`,
  `timeout` or `error`). A value that could not be read is `null`, never `0`.
  The `ps` loop and the heartbeat never wait on `sysctl`, `vm_stat`, `simctl`,
  `/api/ps` or `nvidia-smi`: each runs in a worker thread, and a reading that
  has not finished within 5 seconds is `null`.
- A pull line: `host`, `cycle_at`, `limits` (`sent`, `unchanged`, `no-row`
  or `error`), `status` (`ok`; `unreachable`: the `ssh`
  failed or overran 30 seconds; `agent-not-running`: no heartbeat in two
  minutes; `gap`: the host deleted a day file before it was pulled, or a file
  shrank; `update-failed`: the new agent was refused by the host), `detail`.
- `report --json`: `since`, `groups` (kind, group fields, `runs`, median and
  largest peak RSS, median and largest CPU seconds; sorted by largest peak
  RSS), `hosts` (busiest minute and the jobs in it, the Colima VM size and a
  statement that container jobs are not measured job by job, the pull cycles
  that were not `ok`), and a note that every number is a lower bound.
