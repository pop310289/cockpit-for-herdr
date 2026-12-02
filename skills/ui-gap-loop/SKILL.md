---
name: ui-gap-loop
description: Measure a rebuilt UI against a reference and close gaps in rounds. Use for "compare the rebuild", "measure UI gaps", "match the reference", or "run another improvement round" when visual and behavioral parity need evidence.
---

# UI gap loop

## Rules

- Compare the same page, state, viewport, device scale, and fixture data. Record tool versions and fixture identity with the round. Missing measurements are unavailable, never zero.
- Start from the rendered reference. Attach screenshots of the actual visible states to each brief. Source structure can explain behavior but can also describe things the screen never shows.
- Define shared interfaces before parallel implementation. Give each lane an exclusive file group, its own worktree, and a brief containing measurable acceptance criteria.
- Inspect reference source only when access and use are permitted. Reimplement behavior independently. Do not copy CSS blocks, class lists, SVG paths, keyframes, or expressions into public code. When implementers cannot inspect source, use an authorized reader's source-free specification cards; a reader must not bypass an access restriction either.
- Run the copy guard before accepting public changes. A clean result is a textual screening result, not proof of independent authorship or permission.
- Keep author claims separate from independent verification. An agent that did not write the code reviews behavior and checks prior findings.
- A comparison page is evidence. It does not replace delivering an operational rebuild.

## How to run a round

1. Capture the reference on desktop and phone, including important open drawers, menus, and empty/loading/error states. Write a page-name mapping and fixture manifest. Use the same data quantities and categories on both sides.
2. Measure both pages with `scripts/ui_gap.py`. Keep every measurement in a new directory. It emits `gap.json`, `gap.md`, cropped images when available, and a self-contained `comparison.html` with reference on the left.
3. Turn each count deficit into a concrete task: "candidate has 0 icons, reference 58" is actionable; "make it richer" is not. Rank by missing proportion, then prioritize by user impact. Counts above the reference are not automatically improvements.
4. Dispatch disjoint lanes with reference images, the current gap list, shared interface contracts, and explicit reasoning effort. Prepare the next round while workers finish; release it only when its dependencies and worktree are ready.
5. Integrate the lanes, run the copy guard and relevant tests, publish only to an already authorized preview target, and remeasure. Investigate regressions before accepting the round. Keep demo fixtures in measurement-only copies; an empty production package should stay empty.
6. Once structural omissions shrink, make first-screen side-by-side images the main visual brief. Counts remain regression signals. Compare spacing, hierarchy, colors, type, icons, and motion in actual rendered states.
7. Switch to independent behavior review: clicks, keyboard, focus, filters, search, tabs, folds, drag, open/close, counts, empty states, refresh continuity, and error handling. Check desktop and phone. Each finding needs reproduction steps and evidence; rank the next ten by user impact.
8. Recheck every previous finding as fixed, partly fixed, or not fixed. For components, report behavior coverage and a PASS/NOTES/FAIL verdict per component. Missing core behavior, a console error, a failing test, copying, or a disproven author claim blocks acceptance. Stop when the agreed visual and behavior criteria pass, or report the remaining blockers and budget limit explicitly.

If a deliberate behavior change conflicts with an old test, assign a separate test lane. It must map each old assertion to the property it protected and retain coverage for every property in the new flow.

## Script usage

Python 3.9+ is sufficient for the wrappers and copy guard. Pillow is optional for cropping and comparison images. Browser measurement tools are external and are not installed by these scripts.

```sh
python3 -B skills/ui-gap-loop/scripts/ui_gap.py --help
python3 -B skills/ui-gap-loop/scripts/kit_similarity.py --help

python3 -B skills/ui-gap-loop/scripts/ui_gap.py \
  --ref 'http://127.0.0.1:8100/reference/' \
  --cand 'http://127.0.0.1:8200/rebuild/' \
  --pages home,out:outputs,rec:records \
  --anatomy tools/anatomy.js --diff tools/shot_diff.js \
  --harmony tools/harmony.py --round 3 --out measurements/round3

python3 -B skills/ui-gap-loop/scripts/kit_similarity.py web \
  --src reference-source --src reference-components --n 80
```

Tool paths can also come from `UI_GAP_ANATOMY`, `UI_GAP_DIFF`, and `UI_GAP_HARMONY`. Flags override environment values. Runtime executables default to `node`, `node`, and the current Python; override with `--anatomy-runtime`, `--diff-runtime`, `--harmony-runtime` or the corresponding `UI_GAP_*_RUNTIME` variables. Paths are resolved from the invoking directory. No shell command strings are evaluated.

Default viewports are `desk:1440x900` and `phone:390x844`. Repeat `--viewport LABEL:WIDTHxHEIGHT` to replace them. Screenshots must use device scale 1. `--fragment 'view={page}'` replaces the existing URL fragment and preserves the query string. Use a site-specific adapter if routing or state setup requires more than a hash. `--root`, `--wait-ms`, and `--timeout` control capture.

### External measuring contracts

All tools must exit zero on success. Nonzero exit, timeout, missing output, or malformed JSON produces an explicit error. Write progress to stderr when stdout is reserved for JSON.

- **Anatomy:** invoked as `RUNTIME SCRIPT URL --root SELECTOR --width W --height H --wait-ms MS --max-nodes 3000 --depth 40 --shot IMAGE.png --out DATA.json`. It must write a PNG of viewport width and at least viewport height and a UTF-8 JSON object with `counts` and `hist`. `counts` requires nonnegative numeric `nodes`, `svgs`, and `canvases`. `hist` requires arrays named `type`, `text`, `bg`, `border`, `radius`, `shadow`, `transition`, and `icon`; every row needs a nonnegative numeric `n` usage count. An empty array is a measured zero. A missing array is unavailable. Other fields are retained in the raw JSON, but ignored by summary counts.
- **Pixel diff:** invoked as `RUNTIME SCRIPT REF.top.png CAND.top.png --block 4 --heat HEAT.png --json`. Stdout must be a JSON object with numeric `ratio` between 0 and 1 (fraction of differing pixels). Optional fields include `mean` and `hot` block records. The wrapper crops both inputs to the exact first viewport before calling it; it never pads or rescales mismatched screenshots.
- **Harmony:** invoked as `RUNTIME SCRIPT ref=REF.top.png cand=CAND.top.png --json`. Stdout must be a JSON object without an `error` field. Its tool-specific layer/color measurements are retained under `harmony`; they do not become a universal quality score.

With no external tools or Pillow, the wrapper still writes an incomplete report, lists unavailable measurements, and exits 1. It never claims an empty measurement is a match. Exit 0 means measurement completed, not that the UI passed acceptance; invalid command-line configuration exits 2. The output directory must be new or empty to prevent stale evidence.

The `gap.json` schema includes `schema_version`, optional numeric `round`, `measured_at`, `status`, `warnings`, and `pages`. Each page key is `REFERENCEPAGE-VIEWPORTLABEL`; its value contains `ref`/`cand` numeric statistics, `shotdiff`, `harmony`, `gaps`, `errors`, `viewport`, and `images`. The image mapping uses `ref` and `cand` filenames relative to the measurement directory. A failed metric is an object with `error`, not a numeric zero. `lane-report` can discover these files across rounds.

### Copy guard behavior

Pass every reference root explicitly with repeated `--src`. Supported extensions are `.js`, `.jsx`, `.ts`, `.tsx`, `.css`, `.html`, `.mjs`, and `.cjs`. There are no automatic filename exemptions. It strips common comment forms, collapses whitespace, and lowercases both sides, then indexes every run of `--n` normalized characters (80 by default). Unlike sampling, every offset is checked. Hit output contains file locations and normalized offsets, never reference snippets. Keep reports private if input paths are private.

Exit 0 means no matching runs; 1 means matches; 2 means an input/configuration error. Missing, empty, unsupported, unreadable, or overlapping input sets fail explicitly. `--json` prints all hits; text output shows at most 50. Check the guard with a synthetic copied sample and a distinct sample before relying on it. It consumes memory proportional to reference text times the shingle width; split very large source collections into explicit batches and require all batches to pass.

## Known pitfalls

- Different route names can silently capture the default page repeatedly. Use mappings such as `out:outputs`; identical counts across pages trigger a warning but still require checking screenshots and active navigation.
- Different data amounts change element counts. Match both quantity and state distribution before drawing conclusions. A measurement copy needs fixtures even when the public build correctly ships none.
- Full-page scrolling and fixed-height internal scrolling produce different image sizes. Crop the first screen before pixel diff. First-screen results say nothing about content below the fold.
- A small pixel difference can coexist with broken interactions. A diagram error may still render an SVG. Test diagrams with their parser and interactions with actual inputs.
- The original dispatch loop accidentally used low reasoning effort for 238 runs. Set effort per invocation and verify the worker's startup log; do not depend on a global default.
- Normalization is a text heuristic, not a language parser: comment-like strings and common boilerplate can produce false positives or false negatives. Review matches; never weaken the threshold merely to make a run pass.
- Screenshot evidence may contain private content even when the wrapper itself is clean. Use synthetic data, inspect images, and apply the project's publication rules to generated artifacts.
