#!/usr/bin/env python3
"""Build one offline HTML snapshot from run records, reports, and measurements."""
import argparse
import base64
from collections import Counter, defaultdict
from datetime import datetime, timezone
import html
import json
import math
from pathlib import Path
import re
import sys
import time

VERDICTS = {"PASS", "ISSUES", "BLOCKED", "NOTES", "FAIL"}
META = re.compile(r"^(Kind|Lane|Round|Author|Target):\s*(.*?)\s*$", re.M)
COMPONENT = re.compile(r"^##\s+(.+?):\s*(PASS|NOTES|FAIL)\s*$", re.M)
PNG = b"\x89PNG\r\n\x1a\n"


def escape(value):
    return html.escape(str(value), quote=True)


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def stamp(value):
    if not number(value):
        return "unknown"
    try:
        return datetime.fromtimestamp(value, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    except (ValueError, OverflowError, OSError):
        return "unknown"


def contained(root, relative):
    path = Path(str(relative))
    if path.is_absolute():
        raise ValueError("expected a relative file path")
    resolved = (root / path).resolve()
    resolved.relative_to(root.resolve())
    return resolved


def load_json(path, issues):
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            raise ValueError("expected an object")
        return doc
    except (OSError, ValueError) as exc:
        issues.append("Cannot read {}: {}".format(path.name, exc.__class__.__name__))
        return None


def parse_report(path, base):
    text = path.read_text(encoding="utf-8")
    first = text.splitlines()[0].strip() if text.splitlines() else ""
    match = re.match(r"^(PASS|ISSUES|BLOCKED|NOTES|FAIL)(?:\b|$)", first)
    return {
        "file": str(path.relative_to(base)), "text": text,
        "verdict": match.group(1) if match else "UNKNOWN",
        "meta": {key.lower(): value for key, value in META.findall(text)},
        "components": COMPONENT.findall(text), "at": path.stat().st_mtime,
    }


def read_reports(base, issues):
    reports = {}
    for folder in (base / "reports", base / "verdicts"):
        for path in sorted(folder.rglob("*.md")):
            try:
                path.resolve().relative_to(base)
                reports[str(path.relative_to(base))] = parse_report(path, base)
            except (OSError, ValueError) as exc:
                issues.append("Cannot read report {}: {}".format(path.name, exc.__class__.__name__))
    return reports


def read_runs(base, reports, now, issues):
    runs, seen = [], set()
    for path in sorted((base / "logs").glob("*.json")):
        doc = load_json(path, issues)
        if doc is None:
            continue
        if not {"id", "lane", "started_at"}.issubset(doc):
            issues.append("Skipped {}: not a run record".format(path.name))
            continue
        if not isinstance(doc["id"], str) or doc["id"] in seen:
            issues.append("Skipped {}: invalid or duplicate run id".format(path.name))
            continue
        start, end = doc["started_at"], doc.get("ended_at")
        if not number(start) or (end is not None and (not number(end) or end < start)):
            issues.append("Skipped {}: invalid run timestamps".format(path.name))
            continue
        if start > now:
            issues.append("{} starts after the snapshot; check the clock".format(doc["id"]))
        seen.add(doc["id"])
        doc["source"] = str(path.relative_to(base))
        doc["lane"] = str(doc["lane"])
        doc["agent"] = str(doc.get("agent") or "unknown")
        doc["dispatched_by"] = str(doc.get("dispatched_by") or "unknown")
        doc["claim"] = "UNKNOWN"
        doc["author_report"] = None
        if doc.get("report"):
            try:
                report_path = contained(base, doc["report"])
                key = str(report_path.relative_to(base))
                report = reports.get(key)
                if report is None and report_path.is_file():
                    report = parse_report(report_path, base)
                    reports[key] = report
                if report:
                    doc["claim"] = report["verdict"]
                    doc["author_report"] = report
                else:
                    issues.append("{}: author report is missing".format(doc["id"]))
            except (OSError, ValueError):
                issues.append("{}: author report path is invalid".format(doc["id"]))
        doc["minutes"] = max(0, (end if end is not None else now) - start) / 60
        doc["state"] = "running (recorded)" if end is None else (
            "finished" if doc.get("exit_code") == 0 else "ended with error or unknown exit")
        doc["independent"] = []
        runs.append(doc)
    index = {run["id"]: run for run in runs}
    for report in reports.values():
        meta = report["meta"]
        if meta.get("kind") not in ("review", "verification"):
            report["association"] = "author or unclassified report"
            continue
        target = index.get(meta.get("target"))
        author = meta.get("author")
        if target and author and target["agent"] != "unknown" and author != target["agent"]:
            if meta.get("lane") and meta["lane"] != target["lane"]:
                report["association"] = "unlinked: lane does not match target"
            elif meta.get("round") and str(meta["round"]) != str(target.get("round")):
                report["association"] = "unlinked: round does not match target"
            else:
                report["association"] = "independent of recorded author"
                target["independent"].append(report)
        else:
            report["association"] = "unlinked: target or independent author not established"
    for run in runs:
        run["independent"].sort(key=lambda item: (item["at"], item["file"]))
    return sorted(runs, key=lambda item: (item["started_at"], item["id"]))


def read_gaps(root, issues):
    rounds = []
    for path in sorted(root.rglob("gap.json")):
        doc = load_json(path, issues)
        if doc is None:
            continue
        if not isinstance(doc.get("pages"), dict):
            issues.append("Skipped {}: missing pages object".format(path.parent.name))
            continue
        round_number = doc.get("round")
        match = re.search(r"(?:round|gap)[-_]?(\d+)", path.parent.name, re.I)
        if round_number is None and match:
            round_number = int(match.group(1))
        label = "Round {}".format(round_number) if round_number is not None else path.parent.name
        doc.update({"label": label, "root": path.parent.resolve(),
                    "source": str(path.relative_to(root)), "at": path.stat().st_mtime})
        sort_number = int(round_number) if str(round_number).isdigit() else float("inf")
        doc["sort"] = (sort_number, doc["at"], doc["source"])
        rounds.append(doc)
    return sorted(rounds, key=lambda item: item["sort"])


def badge(verdict):
    return '<span class="badge {}">{}</span>'.format(
        verdict.lower() if verdict in VERDICTS else "unknown", escape(verdict))


def table(headers, rows):
    if not rows:
        return '<p class="muted">No records available.</p>'
    return '<div class="scroll"><table><thead><tr>{}</tr></thead><tbody>{}</tbody></table></div>'.format(
        "".join("<th>{}</th>".format(escape(item)) for item in headers),
        "".join("<tr>{}</tr>".format("".join("<td>{}</td>".format(item) for item in row)) for row in rows))


def report_details(report):
    return '<details><summary>{} - {}</summary><pre>{}</pre></details>'.format(
        escape(report["file"]), badge(report["verdict"]), escape(report["text"]))


def calendar(runs, reports):
    days = defaultdict(list)
    for run in runs:
        day = stamp(run["started_at"])[:10]
        days[day].append((run["started_at"], "Started {} / round {}".format(run["lane"], run.get("round", "unknown"))))
    for report in reports.values():
        if report["meta"].get("kind") in ("review", "verification"):
            days[stamp(report["at"])[:10]].append((report["at"], "{}: {} ({})".format(
                report["file"], report["verdict"], report.get("association", "unlinked"))))
    if not days:
        return '<p class="muted">No dated activity recorded.</p>'
    cells = []
    for day, events in sorted(days.items(), reverse=True):
        ordered = sorted(events, reverse=True)
        recent = "".join("<li>{}</li>".format(escape(event)) for _, event in ordered[:3])
        more = ""
        if len(ordered) > 3:
            more = '<details><summary>All events</summary><ul>{}</ul></details>'.format(
                "".join("<li>{}</li>".format(escape(event)) for _, event in ordered))
        cells.append('<details class="day"><summary>{}<br>{} events</summary><ul>{}</ul>{}</details>'.format(
            escape(day), len(events), recent, more))
    return '<p class="muted">Activity = run starts plus saved review and verification reports. Report dates are file modification times.</p><div class="calendar">{}</div>'.format("".join(cells))


def dispatch_tree(runs):
    children = defaultdict(set)
    for run in runs:
        children[run["dispatched_by"]].add(run["agent"])
    agents = {run["agent"] for run in runs}
    roots = sorted(set(children) - agents)
    if not children:
        return '<p class="muted">No dispatch relationships recorded.</p>'
    rendered = set()

    def branch(name, stack):
        if name in stack:
            return "<li>{} (cycle in records)</li>".format(escape(name))
        rendered.add(name)
        owned = [run for run in runs if run["agent"] == name]
        notes = ""
        if owned:
            notes = "<ul>" + "".join("<li>{}: lane {}, round {}</li>".format(
                escape(run["id"]), escape(run["lane"]), escape(run.get("round", "unknown"))) for run in owned) + "</ul>"
        sub = "".join(branch(child, stack | {name}) for child in sorted(children.get(name, [])))
        return "<li><strong>{}</strong>{}{}</li>".format(escape(name), notes, "<ul>" + sub + "</ul>" if sub else "")

    content = "".join(branch(root, set()) for root in roots)
    for name in sorted(set(children) | agents):
        if name not in rendered:
            content += branch(name, set())
    return '<ul class="tree">{}</ul><p class="muted">Edges come from dispatched_by and agent fields. Unknown dispatchers remain unknown.</p>'.format(content)


def timeline(runs, now):
    if not runs:
        return '<p class="muted">No run intervals recorded.</p>'
    start = min(run["started_at"] for run in runs)
    end = max([now] + [run.get("ended_at") or now for run in runs])
    span = max(1, end - start)
    now_pos = max(0, min(100, 100 * (now - start) / span))
    lanes = defaultdict(list)
    for run in runs:
        lanes[run["lane"]].append(run)
    rows = []
    for lane, records in sorted(lanes.items()):
        bars = []
        for run in records:
            left = max(0, min(100, 100 * (run["started_at"] - start) / span))
            width = max(0.2, min(100 - left, 100 * ((run.get("ended_at") or now) - run["started_at"]) / span))
            label = "{}: {} to {}; {}".format(run["id"], stamp(run["started_at"]), stamp(run.get("ended_at")) if run.get("ended_at") is not None else "NOW", run["state"])
            bars.append('<span class="bar {}" style="left:{:.3f}%;width:{:.3f}%" title="{}">{}</span>'.format(
                "active" if run.get("ended_at") is None else "", left, width, escape(label), escape(run.get("round", "?"))))
        rows.append('<div class="time-row"><span>{}</span><div class="track">{}<span class="now" style="left:{:.3f}%"></span></div></div>'.format(
            escape(lane), "".join(bars), now_pos))
    return '<p>{} through {}. NOW marks this snapshot, not a live clock.</p><div class="timeline"><div class="time-row"><span>Lane</span><div class="track"><b class="now-label" style="left:{:.3f}%">NOW</b></div></div>{}</div>'.format(
        stamp(start), stamp(end), now_pos, "".join(rows))


def histories(runs):
    lanes = defaultdict(list)
    for run in runs:
        lanes[run["lane"]].append(run)
    result = []
    for lane, records in sorted(lanes.items()):
        rows = []
        for run in reversed(records):
            checks = "<br>".join('{} {} ({})'.format(badge(item["verdict"]), escape(item["meta"]["kind"]), escape(item["meta"]["author"])) for item in run["independent"]) or "Not independently verified"
            details = report_details(run["author_report"]) if run["author_report"] else "No author report"
            rows.append([escape(run["id"]), escape(run.get("round", "unknown")), escape(run["agent"]),
                         escape(run["state"]), escape(stamp(run["started_at"])),
                         "{:.1f}{}".format(run["minutes"], " elapsed" if run.get("ended_at") is None else ""),
                         badge(run["claim"]), checks, details])
        result.append('<details><summary>{}: {} recorded rounds</summary>{}</details>'.format(
            escape(lane), len(records), table(["Run", "Round", "Agent", "State", "Start", "Minutes", "Self report", "Independent verdicts", "Evidence"], rows)))
    return "".join(result) or '<p class="muted">No lane records available.</p>'


def review_tables(reports):
    reviews, verification = [], []
    for report in sorted(reports.values(), key=lambda item: (item["at"], item["file"]), reverse=True):
        meta = report["meta"]
        if meta.get("kind") not in ("review", "verification"):
            continue
        row = [escape(meta.get("target", "unknown")), escape(meta.get("round", "unknown")),
               escape(meta.get("author", "unknown")), badge(report["verdict"]), escape(report["association"])]
        if meta["kind"] == "verification":
            counts = Counter(verdict for _, verdict in report["components"])
            row += [" / ".join(str(counts[key]) for key in ("PASS", "NOTES", "FAIL")), report_details(report)]
            verification.append(row)
        else:
            reviews.append(row + [report_details(report)])
    common = ["Target", "Round", "Reviewer", "Verdict", "Association"]
    return table(common + ["Evidence"], reviews), table(common + ["Components PASS / NOTES / FAIL", "Evidence"], verification)


def image_data(root, relative, issues):
    try:
        path = contained(root, relative)
        data = path.read_bytes()
        if not data.startswith(PNG):
            raise ValueError("only PNG raster images are accepted")
        if len(data) > 20 * 1024 * 1024:
            raise ValueError("image exceeds 20 MiB")
        return "data:image/png;base64," + base64.b64encode(data).decode("ascii")
    except (OSError, ValueError):
        issues.append("Image unavailable or invalid: {}".format(relative))
        return None


def measurements(rounds, issues):
    if not rounds:
        return '<p class="muted">No measurement rounds available.</p>', '<p class="muted">No comparison images available.</p>'
    pages = sorted({page for doc in rounds for page in doc["pages"]})
    headers = ["Page / viewport"] + [doc["label"] + " (" + doc["source"] + ")" for doc in rounds]
    rows = []
    for page in pages:
        cells = [escape(page)]
        for doc in rounds:
            item = doc["pages"].get(page, {})
            diff = item.get("shotdiff", {}) if isinstance(item, dict) else {}
            ratio = diff.get("ratio") if isinstance(diff, dict) else None
            cells.append("{:.1f}%".format(100 * ratio) if number(ratio) and 0 <= ratio <= 1 and not diff.get("error") else "Unavailable")
        rows.append(cells)
    content = '<p>First-screen pixel difference. Each measurement file stays visible, including repeated measurements of one round.</p>' + table(headers, rows)
    latest = rounds[-1]
    stats_rows, images = [], []
    for page, item in sorted(latest["pages"].items()):
        if not isinstance(item, dict):
            continue
        ref, cand = item.get("ref", {}), item.get("cand", {})
        if isinstance(ref, dict) and isinstance(cand, dict):
            for key in sorted(set(ref) | set(cand)):
                if number(ref.get(key)) or number(cand.get(key)):
                    stats_rows.append([escape(page), escape(key), escape(ref.get(key, "unknown")), escape(cand.get(key, "unknown"))])
        paths = item.get("images", {})
        if isinstance(paths, dict) and paths.get("ref") and paths.get("cand"):
            a = image_data(latest["root"], paths["ref"], issues)
            b = image_data(latest["root"], paths["cand"], issues)
            if a and b:
                images.append('<figure><figcaption>{} - {}</figcaption><div class="pair"><div><p>Reference</p><img src="{}" alt="{} reference first screen"></div><div><p>Candidate</p><img src="{}" alt="{} candidate first screen"></div></div></figure>'.format(
                    escape(latest["label"]), escape(page), a, escape(page), b, escape(page)))
    content += "<h3>Latest recorded style counts</h3>" + table(["Page", "Measure", "Reference", "Candidate"], stats_rows)
    return content, "".join(images) or '<p class="muted">Latest round has no readable first-screen image pair.</p>'


STYLE = """
*{box-sizing:border-box}body{margin:0;background:#f5f7fa;color:#182333;font:15px/1.5 system-ui,sans-serif}
main{max-width:1280px;margin:auto;padding:24px 18px 60px}h1{font-size:28px}h2{font-size:21px;margin-top:32px}
section,.summary{background:white;border:1px solid #d7dfe8;border-radius:12px;padding:18px;margin:16px 0}
.muted{color:#536173}.metrics,.running{display:flex;gap:12px;flex-wrap:wrap}.metrics span,.running span{padding:8px 12px;background:#edf3fc;border-radius:8px}
nav{display:flex;gap:16px;flex-wrap:wrap}a{color:#1959a0}details{margin:8px 0}summary{cursor:pointer;font-weight:600}
.scroll{overflow:auto}table{width:100%;border-collapse:collapse;text-align:left}th,td{padding:9px;border-bottom:1px solid #dce3eb;vertical-align:top;min-width:90px}th{background:#f1f4f8}
.badge{display:inline-block;padding:2px 6px;border-radius:4px;font-size:12px;font-weight:700;background:#e8edf2}.pass{background:#d8f3df;color:#124525}.issues,.notes{background:#fff0c2;color:#604500}.blocked,.fail{background:#fce0de;color:#80201c}
pre{white-space:pre-wrap;overflow-wrap:anywhere;font:13px/1.5 ui-monospace,monospace;max-width:760px}.calendar{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px}.day{border:1px solid #d7dfe8;border-radius:8px;padding:10px;align-self:start}.day li{overflow-wrap:anywhere}
.tree ul{border-left:2px solid #dce3eb;margin-left:8px;padding-left:20px}.tree li{padding:4px;overflow-wrap:anywhere}
.timeline{padding:16px 16px 8px 0}.time-row{display:grid;grid-template-columns:140px 1fr;gap:12px;min-height:38px}.time-row>span{overflow-wrap:anywhere}.track{position:relative;min-width:0}.bar{position:absolute;top:6px;height:23px;background:#cbd5e1;border-radius:4px;overflow:hidden;font-size:12px;text-align:center}.bar.active{background:#3376ca;color:white}.now{position:absolute;top:0;bottom:0;border-left:2px solid #a72133}.now-label{position:absolute;transform:translateX(-100%);color:#a72133;font-size:12px}
.pair{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:10px}.pair img{display:block;width:100%;height:auto;border:1px solid #d7dfe8}figure{margin:20px 0}figcaption{font-weight:700}p,li{overflow-wrap:anywhere}
@media(max-width:600px){main{padding:14px 10px}section,.summary{padding:12px}.time-row{grid-template-columns:90px 1fr}h1{font-size:24px}.calendar{grid-template-columns:1fr}}
"""


def build(base, gaps_root, summary_path, now, issues):
    reports = read_reports(base, issues)
    runs = read_runs(base, reports, now, issues)
    rounds = read_gaps(gaps_root, issues)
    summary = load_json(summary_path, issues) if summary_path else {}
    summary = summary or {}
    headline = summary.get("headline", "Lane progress snapshot")
    points = summary.get("points", [])
    needs = summary.get("needs", [])
    if not isinstance(points, list) or not isinstance(needs, list):
        issues.append("Summary points and needs must be arrays")
        points, needs = [], []
    summary_html = "<p>{}</p><ul>{}</ul>".format(escape(headline), "".join("<li>{}</li>".format(escape(point)) for point in points))
    if summary_path and summary_path.is_file():
        summary_html += '<p class="muted">Lead summary saved {}.</p>'.format(stamp(summary_path.stat().st_mtime))
    waiting = "<ul>{}</ul>".format("".join("<li>{}</li>".format(escape(need)) for need in needs)) if needs else "<p>No waiting-on-you items recorded.</p>"
    running = [run for run in runs if run.get("ended_at") is None]
    running_html = '<div class="running">{}</div>'.format("".join("<span>{} / round {} / {}</span>".format(
        escape(run["lane"]), escape(run.get("round", "unknown")), escape(run["agent"])) for run in running)) if running else "<p>No runs recorded as active.</p>"
    reviews, verification = review_tables(reports)
    measures, images = measurements(rounds, issues)
    finished_minutes = sum(run["minutes"] for run in runs if run.get("ended_at") is not None)
    metrics = '<div class="metrics"><span>{} recorded runs</span><span>{} recorded active</span><span>{:.1f} completed worker-minutes</span><span>{} measurement files</span></div>'.format(len(runs), len(running), finished_minutes, len(rounds))
    issue_html = '<ul>{}</ul>'.format("".join("<li>{}</li>".format(escape(issue)) for issue in issues)) if issues else "<p>No input problems detected.</p>"
    sections = [("waiting", "Waiting on you", waiting), ("running", "Running now", running_html + timeline(runs, now)),
                ("calendar", "Activity calendar", calendar(runs, reports)), ("dispatch", "Who dispatched whom", dispatch_tree(runs)),
                ("lanes", "Lane rounds and verdicts", histories(runs)), ("reviews", "Behaviour reviews", reviews),
                ("verification", "Component verification", verification), ("measurements", "Measurement rounds", measures),
                ("images", "Side-by-side first screens", images), ("inputs", "Input diagnostics", issue_html)]
    nav = "".join('<a href="#{}">{}</a>'.format(key, title) for key, title, _ in sections)
    content = "".join('<section id="{}"><h2>{}</h2>{}</section>'.format(key, title, body) for key, title, body in sections)
    return '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; img-src data:; style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'"><title>Lane progress snapshot</title><style>{}</style></head><body><main><h1>Lane progress snapshot</h1><p class="muted">Generated {}. Read-only file snapshot; no live process check or automatic refresh. All times UTC.</p><nav>{}</nav><div class="summary">{}{}</div>{}</main></body></html>\n'.format(STYLE, stamp(now), nav, summary_html, metrics, content)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, type=Path, help="Directory containing logs, reports, and verdicts")
    parser.add_argument("--gaps", type=Path, help="Root to search recursively for gap.json; defaults to base")
    parser.add_argument("--summary", type=Path, help="Optional JSON with headline, points, and needs")
    parser.add_argument("--out", required=True, type=Path, help="Output HTML file, with embedded images")
    parser.add_argument("--strict", action="store_true", help="Write the report but exit 1 when input diagnostics exist")
    args = parser.parse_args(argv)
    if not args.base.is_dir():
        parser.error("--base must be an existing directory")
    if args.gaps and not args.gaps.is_dir():
        parser.error("--gaps must be an existing directory")
    issues = []
    page = build(args.base.resolve(), (args.gaps or args.base).resolve(), args.summary, time.time(), issues)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(page, encoding="ascii", errors="xmlcharrefreplace")
    print("Wrote {} ({} input diagnostics)".format(args.out, len(issues)))
    return 1 if args.strict and issues else 0


if __name__ == "__main__":
    sys.exit(main())
