# Cockpit for Herdr

A free web page for the coding agents you run in [Herdr](https://github.com/herdrdev/herdr): agent status, the questions agents are waiting on, a Send outbox, conversations, orders, outputs, records and a skill library. Herdr owns the terminals; Cockpit owns its orders and records.

Everything here is a single offline file: no build step, no external requests, plain JavaScript and CSS, a Python (standard library) backend. Desktop layout only.

One file, `herdr-cockpit.sh`, installs everything:

| Part | What it is |
|---|---|
| Core | Page, backend, Herdr plugin, extension point, kit components (AgentLoop, DataTable, ...). Empty data. |
| `hello-block` add-on | Example: a small page registered through the extension point. |
| `task-flow` add-on | **Flows** page: each work lane drawn as an agent loop from local logs and reports. |
| `debug-inspector` add-on | **Debug inspector**: point at any block and see which file and line built it. |
| `tools/lane_flow.py` | Turns a folder of `logs/` and `reports/` into data for the Flows page. |
| `skills/` | Agent skills: `parallel-lanes`, `ui-gap-loop`, `lane-report`, and three third-party `pstack` skills (MIT). Also readable in this repo. |

## Install

Requirements: macOS or Linux, Python 3.9+ (standard library only), git, and Herdr >= 0.9.0.

```sh
sh herdr-cockpit.sh install          # core + all add-ons + skills + tools; verifies checksums, registers with Herdr
sh herdr-cockpit.sh status
sh herdr-cockpit.sh uninstall        # removes only files it installed
```

Already running an older or edited Cockpit? See [Upgrade when you changed Cockpit](#upgrade-when-you-changed-cockpit).

- Core: `~/.local/share/herdr-cockpit-public/<version>` (`--dir DIR` to change; `--no-link` to skip Herdr registration; `--core-only` to skip the rest).
- Add-ons: `~/.config/herdr/plugins/config/herdr-cockpit/extensions/` (`--config-dir` to change).
- Skills and tools: `~/.local/share/herdr-cockpit-public/extras/` (`--extras-dir` to change). To use a skill with Claude Code, copy its folder to `~/.claude/skills/`. Existing files that this installer did not write are never overwritten.
- The installer tries `python3`, then `python3.13` down to `python3.9`; set `COCKPIT_PYTHON` to choose one. On RHEL 8: `sudo dnf install python39 git`.

## Upgrade when you changed Cockpit

If you edited an installed Cockpit (or run your own copy or git checkout of it), a plain `install` of a new version stops and says so. Use `merge`:

```sh
sh herdr-cockpit.sh merge                          # finds the edited Cockpit (installed or linked in Herdr)
sh herdr-cockpit.sh merge --from ~/my-cockpit      # or point at it; for a git checkout add --base-ref <commit>
```

`merge` unpacks the new version into a new folder and compares three copies of every file: the release you started from, your copy, and the new release.

| Your copy vs original | New release vs original | Result in the new folder |
|---|---|---|
| unchanged | changed | new version |
| changed | unchanged | your version |
| changed | changed | combined by `git merge-file`; overlapping edits are left as conflict blocks |
| added by you | - | copied over |
| deleted on one side, changed on the other | | left for a decision |

Your old folder is never touched and nothing is switched. `merge` writes `MERGE.md` beside the new folder: the file lists, the conflicts, the rules (keep the user's changes; move new panels into add-ons so later upgrades need no merging) and the exact commands. Hand it to your coding agent ("follow MERGE.md"). The agent then runs the check printed there:

```sh
sh herdr-cockpit.sh verify --dir <new folder> --work-dir <merge folder>
```

`verify` **fails** if one of your kept or added files no longer matches your copy, a file you deleted is back, an automatically merged file was changed afterwards, a shipped file is missing, a conflict still has markers or is still the plain new version, a delete-vs-change file has no decision, your old copy changed after the merge, a Python / JSON / JavaScript file does not parse, or the backend does not serve. It **warns** when lines you added are not found as-is in a resolved conflict; those need judgement, and the agent must answer each warning. Switch Herdr to the new folder (commands at the end of `MERGE.md`) only after it passes.

The original release is known because every install keeps a pristine copy under `~/.local/share/herdr-cockpit-public/.base/`. Without it (older installs, plain copies) `merge` still separates your edits from upstream edits where it can, but files changed on both sides must be merged by hand; for a git checkout, `--base-ref` names the commit that matched a release.

Add-ons need no merging: they attach through the extension point, and `install --addons-only` refuses a core without one. Skills and tools you edited are never overwritten; the new version is written beside them as `<file>.new`. `uninstall` checks everything first and removes nothing if it cannot remove it all; it never deletes your files.

Known limits: the conflict check reads text, not meaning, so a user change that was commented out instead of kept is not caught (review the warnings and diffs); files ignored by git in a checkout are copied as user files; the merge record lives outside the new folder, and deleting it by hand turns the merge-specific checks off.

## Use

In Herdr the plugin adds **Open Cockpit**, **Open this agent in Cockpit**, **Cockpit status** and **Stop Cockpit**. The page is at `http://127.0.0.1:8830/web/herdr/` (loopback only; on a server use `ssh -L 8830:127.0.0.1:8830 <host>`).

Answers and messages wait in the page's outbox until you press **Send**. Orders need a team: two or more named Herdr agents (`lead` leads), or a `team.json` in the config folder above.

## What the parts look like

**AgentLoop** - one card per step (model, status, summary, tokens, tools), review returns drawn as arcs, artifacts as a grid; click a step, a count or an artifact for details.

![AgentLoop](docs/img/aloop-default.png)
![AgentLoop step card](docs/img/aloop-card-build.png)

**DataTable** - a spreadsheet-like table: sort by column, select a cell or a range, copy and paste (TSV), edit by typing or double-click (Enter / Tab commit, Escape cancels), number parsing and formatting, undo / redo, add and clear rows, a tag picker, full keyboard use and screen-reader labels.

![DataTable](docs/img/dt3-default.png)
![DataTable range selection](docs/img/dt3-range-selected.png)
![DataTable tag picker](docs/img/dt3-tag-picker-open.png)
![DataTable dark](docs/img/dt3-dark.png)

**Flows** (`task-flow` add-on) - every lane as an AgentLoop; self-reports and independent reviews are marked separately; report cards show title, kind, verdict and excerpt. The package ships a two-flow fictional sample; generate your own with `python3 ~/.local/share/herdr-cockpit-public/extras/tools/lane_flow.py <folder> <lane>... --output flows.json` and keep it local.

![Flows](docs/img/flows.png)

**Debug inspector** (`debug-inspector` add-on) - open the page with `?debug=1`, hold Option and click any block: the panel shows the file and line that created it, its outer blocks, the creation call chain, the highlighted source and the rendered HTML. Pick / Escape to select and release. Off unless `debug=1`.

## How it was checked

- AgentLoop and DataTable were compared state by state against a reference implementation: pixel difference per state AgentLoop <= 1.2 % (9 states), DataTable 0.37-0.87 % (10 states), part geometry and computed styles (radius, shadow, font, colour) identical.
- Behaviour checklists written by an independent reviewer, run in a real browser: AgentLoop 80/80, DataTable 98/98 (checks the sample data cannot trigger are reported separately, not counted).
- The one-file installer was trial-installed into an empty home folder: install, status, reinstall and uninstall succeed, the backend lists all three add-ons, and a damaged file is refused by checksum.
- Upgrade and merge were attacked by four independent test rounds; every problem they found became a regression check (51 in all), each confirmed to fail on the code before its fix and to pass after.

## Status

Preview. Tested against a stand-in Herdr and in a browser; terminal key handling on a real Herdr screen is unproven. Reports welcome.

## Licence and third-party code

`skills/pstack/` is copied unmodified from pstack v0.15.48 (MIT, Copyright (c) 2026 Lauren Tan); see `skills/pstack/LICENSE` and `skills/pstack/NOTICE`. Model logos used as agent avatars belong to their owners.
