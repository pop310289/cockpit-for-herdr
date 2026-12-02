---
name: parallel-lanes
description: Dispatch coding agents into isolated file groups and worktrees with an allow-list runner, stall monitoring, integration gates, and independent verification. Use for "parallel coding lanes", "dispatch many workers", "overnight agent loop", or "keep workers busy safely".
---

# Parallel lanes

A lane is one owned file group, one worktree, and one self-contained brief.
The lead owns contracts, scheduling, integration, and acceptance. Workers own
implementation; a different agent owns verification.

## Rules

- Fix the shared interface before splitting work: exported names, state shape,
  event contracts, CSS ownership, and entrypoint registration. Give each shared
  file one owner. File groups must be disjoint, including tests and generated files.
- Each brief lists exact touch-only files, permitted runner commands, observable
  done-means, and its report destination. Use [brief.md](references/brief.md).
  Tell workers they are not alone and must preserve other lanes' changes.
- Treat self-reported PASS as a claim. Verify with an agent that did not write it.
  Reviewers reproduce behaviour on the integrated revision, record evidence,
  and do not fix the code they are judging. Record the revision being reviewed.
- If a new intended behaviour conflicts with an old test, assign a separate test
  lane. It must map each old assertion to the new assertion and keep every
  property the old test protected. Do not delete the failed check just to pass.
- Set reasoning effort explicitly per launch and inspect the agent's startup log
  to confirm it. In the source overnight run, 238 launches inherited low effort.
  A requested setting in launcher metadata is not proof that the agent honored it.
- Keep the runner config and executable tools outside worker write permissions.
  Limit the runner's OS account, environment, network, and data access. An argv
  allow-list is a command broker, not an OS sandbox: a permitted test can execute
  code edited by a worker. Use fake services and isolated fixtures, never live data.
- Preserve scope and authorization. This workflow does not grant permission to
  push, deploy externally, install software, or message people. Configure a local
  publication step unless a remote destination is already authorized.

## How to run a round

1. Observe the reference screen and interactions, then write contracts and briefs.
   Attach reference screenshots and exact states. A source directory structure
   does not establish what the UI displays; hidden components must stay hidden.
2. Prepare a worktree per lane from the same recorded baseline. Record ownership,
   unique ports, commands, and paths in a private job config based on
   [lanes.example.json](references/lanes.example.json). Paths are relative to the
   config file, except command working directories, which are relative to the lane.
   Worktree creation and agent installation are prerequisites, not script side effects.
3. Start one runner. Launch workers concurrently, with distinct run IDs. The launch
   lock prevents two rounds writing one lane at once. Keep briefs and immutable
   run records so a later round cannot overwrite a prior verdict.
4. Queue the next round's briefs before the current round ends. Start each queued
   round once its dependencies are integrated and its lane is free. Do not make
   all workers wait for unrelated reviews, or let a worker start on stale contracts.
5. Watch the current run IDs. A stalled lane wakes the lead; inspect its log and
   runner state, then fix the cause or record BLOCKED. A quiet log is a heuristic,
   not evidence that the process is dead. All-done means processes ended, not PASS.
6. On the integration worktree, check file ownership and inspect diffs. Merge in
   dependency order, run the copy guard and integration checks, publish the local
   measurement copy, and measure. Run the expensive whole suite once per integrated
   round; workers run targeted checks. Stop on a failed gate.
7. Send the integrated revision to independent behaviour reviewers and component
   verifiers. Compare previous findings as fixed, partly fixed, or not fixed.
   Feed measured gaps and reproduced failures into the next briefs. Stop when the
   agreed acceptance criteria are met, or report the explicit remaining gap.

## Script usage

Python 3.9+ standard library; POSIX (Linux/macOS) for locks and process groups.
The scripts do not install or select an agent. Run `--help` for each command.
In examples, `JOB` and `SCRIPTS` are paths chosen by the operator.

```sh
python3 -B "$SCRIPTS/lane_runner.py" --config "$JOB/lanes.json"
sh "$SCRIPTS/run_lane.sh" --config "$JOB/lanes.json" --lane ui \
  --run ui-r1 --round 1 --brief "$JOB/briefs/ui-r1.md" \
  --agent worker-ui --dispatched-by lead --effort high \
  -- agent-cli run --reasoning '{effort}'
python3 -B "$SCRIPTS/monitor.py" --config "$JOB/lanes.json" \
  --runs ui-r1 tests-r1 --watch 10 --stall 6
python3 -B "$SCRIPTS/integrate.py" --config "$JOB/integration.json"
python3 -B "$SCRIPTS/integrate.py" --config "$JOB/integration.json" --execute
```

`agent-cli` is an illustrative executable, not a bundled tool. Replace the argv
after `--` with your agent's real flags, including `{effort}` in its supported
reasoning option. For an agent using a configuration override, the argv can
contain `-c` and `model_reasoning_effort={effort}`. Image flags and file paths can
be included as separate argv items. The brief arrives on stdin. Arguments support
`{effort}`, `{worktree}`, `{lane}`, `{port}`; escape literal braces as `{{` and `}}`.
`run_lane.sh` is a shell/Python polyglot, so `python3 -B run_lane.sh --help` works too.

The launcher saves `logs/<run>.out.txt`, `logs/<run>.json`, and a completion
marker `logs/<run>.done`. It returns the agent's exit code (124 on timeout, 130 on
interruption). JSON records contain explicit epoch timestamps, lane, round, worker,
dispatcher, requested effort, log and report paths. The report itself is written
by the worker at `reports/<run>.md`. Files are never reused for a new run.

### Runner protocol

Write one UTF-8 command line to a temporary file in `base/rq/<lane>/`, then
atomically rename it to `<run>-001.cmd`. Wait for `<run>-001.out` before submitting
that lane's next request. Use a new run prefix and monotonically increasing number.
Never overwrite a request or response. Reviewers use their own request prefix.

The response's first line is `exit=<integer> secs=<seconds>`, followed by the last
64 KiB of output. The runner parses quoting with `shlex`, checks the exact argument
count and each regex with `fullmatch`, and executes an argv array without a shell.
Commands may substitute `{arg0}`, `{arg1}`, `{lane}`, `{worktree}`, and `{port}`.
One thread per lane prevents a long test from blocking other lanes. Per-lane
locks prevent duplicate runners. `--once` drains the current queue for testing.

Exit 2 in a response means an invalid request or launch error; 124 means timeout;
125 means an earlier attempt has an unresolved claim after runner interruption.
Inspect side effects before assigning a new request ID. Do not clear claims and
blindly retry commits, publishing, or other mutations. Responses are atomic;
exactly-once execution across a crash is not promised. On runner shutdown, current
commands finish or reach their configured timeout, and new requests stop.

Command specs contain `argv`, `args` (one regex per argument), optional `cwd`,
`timeout` in seconds, and `env`. Relative command `cwd` cannot leave the worktree.
Prefer exact commands and narrowly constrained file arguments. A safe regex alone
does not stop an allowed path from being a symlink; trusted setup and sandboxing
must constrain all files and executables the command can access.

### Monitor and efficiency

The monitor reads run records, log mtimes, requests, responses, and bounded runner
activity. An active request suppresses a false stall only until its timeout deadline.
Use `--runs` to select the actual round: without it, the most recent run per
configured lane is selected. Missing records never count as all-done. Monitoring
appends snapshots to `base/monitor.jsonl`; it never runs repository commands.

Worker-minutes are the sum of per-lane interval unions clipped to `--window`.
Utilization divides that by configured lane count times window length. Idle
capacity is the difference; all-idle seconds are time with no recorded lane active.
These measure scheduling occupancy, not CPU use, tokens, or useful output. A
crashed launcher with no end record can overstate occupancy; investigate stalls.

### Integration config

`integrate.py` prints its resolved plan by default and executes only with
`--execute`. The private JSON needs `worktree`, `branches` (ordered strings),
`shared_index` (one relative file), and four nonempty arrays of argv arrays:
`copy_guard`, `checks`, `publish`, `measure`. Commands run in the integration
worktree; use explicit executable paths or installed commands as appropriate.

Use the sibling UI gap skill's copy guard with explicit reference sources.
The publication command should make the demo copy, rewrite resource paths if
needed, and inject matched fixture data there. Keep fixtures out of the public
runtime bundle. The measurement command writes a fresh round directory.

Only whole external `<script src=...></script>` and `<link href=...>` lines in
the designated shared index can be combined automatically. Duplicate identical
lines are removed, left-side order is retained, and conflicting attributes stop
the merge. Review resource ordering and run a browser smoke check afterward.
Every other conflict stops immediately for manual resolution. Earlier successful
merges remain; there is no silent skip, automatic abort, rollback, or push.
Integration, guard, check, publish, and measurement failures all stop later stages.

## Known pitfalls

- zsh does not split an unquoted variable into argv. Store commands in arrays,
  preserve each argument, and never use `eval` to compensate. These helpers use
  Python argv arrays instead of shell command strings.
- Briefs derived only from source structure made workers draw things absent from
  the reference screen. Require the observed state and screenshot before dispatch.
- Do not inherit global reasoning defaults or treat requested effort as verified.
- Do not overlap writers, including test maintenance and shared index ownership.
- A passed test with a missing required report is still an acceptance gap.
- Same-size screenshots with different datasets measure fixture differences.
  Use the UI gap loop for matched data, first-screen crops, and behaviour review.
- A copy guard is a heuristic, not license clearance. Never package paid code,
  private machine identifiers, or live transcripts in the public output.
