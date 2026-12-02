# Lane brief template

Lane: <lane>
Run: <unique-run>
Round: <number>
Worker: <worker-identity>
Dispatched by: <lead-identity>
Worktree: <operator-selected-directory>
Baseline: <recorded-revision>
Report: <job-base>/reports/<unique-run>.md

## Goal

<User-visible outcome, reference state, and why this lane exists.>

## Touch only

- <exact owned file or exclusive directory>
- <owned test file>

You are not alone in this project. Preserve others' changes. Do not edit outside
this list. Report a needed cross-lane change under "Needs from the lead".

## Read and observe first

<Contracts, baseline behaviour, reference screenshot paths, fixture description,
prior gaps with evidence. Distinguish visible UI from hidden source structure.>

## Runner commands

Queue: <job-base>/rq/<lane>/<unique-run>-NNN.cmd
Response: same stem with .out; first line exit=<code> secs=<seconds>.
Write a temporary file, atomically rename, wait for the response, then continue.
<List only commands and arguments permitted to THIS lane. No direct bypass.>

## Done means

- <Observable behaviour and the test that exercises it.>
- <Required targeted checks, screenshots, and copy/privacy guard results.>
- <Independent verifier and exact revision to hand off.>
- If changing a test for intended new behaviour, show old/new assertions and
  how every protected property remains covered.

## Report format

First line exactly PASS, ISSUES, or BLOCKED.

Kind: author
Lane: <lane>
Round: <number>
Author: <worker-identity>
Target: <unique-run>

Then: outcome; changed files; checks actually run with exit codes and evidence;
remaining gaps; revision if available; needs from the lead.
Do not report an unrun check as passed. Do not push or publish from a worker lane.
