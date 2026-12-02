---
name: lane-report
description: Report a lead agent's parallel work as an offline HTML snapshot. Use for "show lane progress", "who is running now", "report overnight agent rounds", or "show independent review results".
---

# Lane report

Give a human one page showing who is working, which rounds were returned,
which results were independently verified, and what needs their decision.
Generate facts from saved records; keep the lead's explanation visibly separate.

## Rules

- A worker's PASS is a self report. Display it beside independent review and
  component verification results, never as a substitute for them. A review is
  attached to a run only when its target is explicit and its author differs
  from the recorded worker. The lead is responsible for truthful identities.
- Read every count and verdict from files. Do not type totals into the page or
  infer a review from a branch name, filename prefix, or a worker's prose.
  Missing evidence is unknown, not zero failures or PASS.
- Explain timestamps: worker intervals come from explicit launcher records;
  verdict dates are report file modification times. A copied report can have a
  changed modification time. Preserve timestamps or export a fresh record.
- Label the page a snapshot. "Running now" means no end time was recorded when
  the page was built; it does not prove that a process is alive. Rebuild after
  work or review changes. Do not draw intervals for reviewers without run logs.
- Keep every measurement revision discoverable. Repeated runs of one round
  must not silently overwrite each other in the comparison table.
- Publish only evidence the intended audience may see. The HTML embeds report
  text and screenshots. Review them for private data and restricted content
  before sharing. The generator does not publish or make network requests.

## How to report

1. Record each worker run with a unique run ID and a separate JSON file. The
   parallel-lanes launcher already produces this format. Use one stable worker
   identity per agent and a different identity for an independent verifier.
2. Save author reports, behaviour reviews, and component verification reports.
   Require first-line verdicts and explicit metadata below. Preserve the actual
   evidence, including failed tests and partial fixes.
3. Write a short optional lead summary: the current outcome, concrete points,
   and decisions waiting on the human. Keep numerical conclusions in the
   generated tables. The summary's modification time is shown on the page.
4. Run the generator. Read its input diagnostics; use `--strict` for a report
   that must have no missing or malformed inputs.
5. Inspect the result at desktop and phone widths. Confirm the activity
   calendar, dispatch tree, waiting items, per-lane rounds, and running strip
   agree. Check that the red NOW line marks the snapshot time. Check a real
   self-report PASS / independent FAIL pair stays separate.
6. Share the single HTML file when authorized. It needs no server, framework,
   paid components, fonts, or adjacent image files. It works offline.

## Script usage

Run from a directory where the skill is available:

```sh
python3 -B skills/lane-report/scripts/make_report.py --help
python3 -B skills/lane-report/scripts/make_report.py \
  --base work-records --gaps measurements --summary work-records/summary.json \
  --out work-records/lane-report.html --strict
```

`--base` must exist. Missing `logs/`, `reports/`, or measurement files produce
explicit empty states. `--gaps` defaults to `--base` and is searched recursively
for `gap.json`. `--summary` is optional. `--out` names a single HTML file, not a
directory. Exit 0 means a page was written; with `--strict`, exit 1 means the
page was written with input diagnostics. Invalid CLI paths exit 2.

The script requires Python 3.9+ and only its standard library. All HTML, CSS,
report text, and PNG image data are inline. A restrictive Content Security
Policy blocks external resources. Native HTML disclosure controls provide
calendar and evidence expansion without JavaScript.

## Input contracts

### Run records

The generator discovers `logs/*.json` automatically. Each file is one run;
filenames are not parsed for a lane or round. Example `logs/layout-r2.json`:

```json
{
  "id": "layout-r2",
  "lane": "layout",
  "round": 2,
  "agent": "worker-layout",
  "dispatched_by": "lead",
  "started_at": 1800000000,
  "ended_at": 1800000120,
  "exit_code": 0,
  "effort": "high",
  "report": "reports/layout-r2.md",
  "log": "logs/layout-r2.out.txt"
}
```

Timestamps are Unix seconds. Set `ended_at` to `null` while running. Write
records atomically so a reader never sees half a JSON object. `id`, `lane`, and
numeric `started_at` are required. Missing agent, dispatcher, round, or verdict
stays unknown. An invalid end time or duplicate ID is diagnosed and skipped.
The report path is relative to `--base` and must stay inside it. Legacy logs
without these records are not assigned guessed start times.

Completed worker-minutes sum only recorded completed intervals. Running
elapsed minutes use the recorded start and the snapshot time. Calendar event
counts include run starts and saved review/verification files, not commits.
No version-control commands or process inspection run during generation.

### Reports

Author reports begin with `PASS`, `ISSUES`, or `BLOCKED`. The launcher record's
`report` field connects that claim to the run.

The generator recursively reads Markdown files under `reports/` and
`verdicts/`. Independent reports use these literal metadata lines:

```text
FAIL
Kind: verification
Lane: layout
Round: 2
Author: verifier-layout
Target: layout-r2

## Menu: PASS
Keyboard navigation, focus return, and pointer selection checked.

## Dialog: FAIL
Escape closes the overlay but loses the trigger focus. Evidence follows.
```

Use `Kind: review` for a behaviour review, or `Kind: verification` for component
checks. First-line independent verdicts are `PASS`, `NOTES`, or `FAIL`. Each
component heading has the form `## Component name: PASS`, `NOTES`, or `FAIL`.
The script counts these headings and retains the entire report as escaped text.
It does not reinterpret prose or convert "mostly fixed" into PASS.

`Target` must match a run ID. `Author` must exist and differ from that run's
known `agent`. If present, `Lane` and `Round` must also match. An unlinked review
is still shown, but cannot verify a worker. Report-only verifiers appear in the
review tables; only logged dispatches appear in the dispatch tree and timeline.

### Measurements

Every `gap.json` must contain a `pages` object. The optional `round` field labels
the round; otherwise a directory such as `round2` or `gap2b` supplies the number.
Unknown labels stay as directory names. Ordering is by round number, then file
modification time, then path. Every revision remains a separate column.

Each page entry can contain:

```json
{
  "ref": {"nodes": 100, "iconUses": 12},
  "cand": {"nodes": 95, "iconUses": 10},
  "shotdiff": {"ratio": 0.12},
  "images": {"ref": "home.ref.top.png", "cand": "home.cand.top.png"}
}
```

`shotdiff.ratio` is a fraction from 0 to 1. Missing, erroneous, or invalid
values show Unavailable. Style-count rows and the side-by-side images come
from the latest ordered measurement file. Image paths are relative to that
file, must stay inside its directory, and must be PNG files no larger than
20 MiB each. Both images are required for a pair. The ui-gap-loop tool produces
this schema; crop to the first viewport before supplying a comparison pair.

### Lead summary

```json
{
  "headline": "The navigation rebuild is ready for independent review.",
  "points": ["The next round targets keyboard and focus behaviour."],
  "needs": ["Choose whether the compact sidebar should be the default."]
}
```

These fields are explanatory text, not authoritative metrics. Keep the file
current before each report. An empty needs list means no waiting item was
recorded, not that the generator has inferred nothing needs a decision.

## Known pitfalls

- A completed process can leave an unfinished run record after a crash. The
  page truthfully shows recorded activity; the lead must reconcile the log.
- File creation and modification times are not portable worker start times.
  Use the explicit launcher timestamps, especially after copying records.
- Counting author PASS claims as accepted work hides failed independent checks.
  Keep all verdicts visible, including a later review that returns the same run.
- Rendering evidence as raw HTML can execute content from reports. This script
  escapes text and permits only inline PNG images; it does not render Markdown.
- Image-heavy reports can be large because images are embedded. Use cropped
  first-screen images and retain full screenshots in the evidence archive.
- Pixel similarity does not prove working interactions. Read behaviour reviews
  after the side-by-side comparison and preserve their reproduction evidence.
