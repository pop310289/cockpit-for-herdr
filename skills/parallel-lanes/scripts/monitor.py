#!/usr/bin/env python3
"""Wake the lead on stalled lanes or completion; calculate file-backed efficiency."""
import argparse
import json
import math
from pathlib import Path
import re
import time
from lane_runner import load_config


def union_seconds(intervals):
    total, end = 0.0, float("-inf")
    for start, finish in sorted(intervals):
        total += max(0, finish - max(start, end))
        end = max(end, finish)
    return total


def snapshot(config, selected=None, stall=360, window=3600, now=None):
    now = time.time() if now is None else now
    base = Path(config["base"])
    history, errors = [], []
    for path in sorted((base / "logs").glob("*.json")):
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(row, dict):
                raise ValueError("run record must be an object")
            if "id" not in row:
                continue
            if row["lane"] not in config["lanes"]:
                continue
            start = row["started_at"]
            end = row.get("ended_at")
            for value in (start, end) if end is not None else (start,):
                if type(value) not in (int, float) or not math.isfinite(value) or value > now:
                    raise ValueError("timestamps must be finite numbers no later than the snapshot")
            if end is not None and end < start:
                raise ValueError("end precedes start")
            for key in ("id", "log", "report"):
                if not isinstance(row.get(key), str) or not row[key]:
                    raise ValueError("run record requires " + key)
            for key in ("log", "report"):
                (base / row[key]).resolve().relative_to(base.resolve())
            history.append(row)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            errors.append(path.name + ": " + str(exc))
    if selected:
        by_id = {r["id"]: r for r in history}
        chosen = [by_id[n] for n in selected if n in by_id]
        missing = sorted(set(selected) - set(by_id))
    else:
        latest = {}
        for row in history:
            if row["lane"] not in latest or row["started_at"] > latest[row["lane"]]["started_at"]:
                latest[row["lane"]] = row
        chosen = list(latest.values())
        missing = sorted(set(config["lanes"]) - set(latest))
    rows = []
    for record in chosen:
        row = dict(record)
        start = row["started_at"]
        end = row.get("ended_at")
        activity = start
        log = base / row["log"]
        if log.is_file():
            activity = max(activity, log.stat().st_mtime)
        requests = failures = 0
        folder = base / "rq" / row["lane"]
        for req in folder.glob("*.cmd"):
            if start <= req.stat().st_mtime <= (end if end is not None else now):
                requests += 1
        for response in folder.glob("*.out"):
            if start <= response.stat().st_mtime <= (end if end is not None else now):
                activity = max(activity, response.stat().st_mtime)
                first = response.read_text(encoding="utf-8", errors="replace").splitlines()
                failures += int(not first or not re.match(r"exit=0(?:\s|$)", first[0]))
        active = None
        try:
            active = json.loads((folder / "active.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        waiting = bool(isinstance(active, dict)
                       and type(active.get("started_at")) in (int, float)
                       and type(active.get("deadline")) in (int, float)
                       and math.isfinite(active["deadline"])
                       and start <= active["started_at"] <= now <= active["deadline"])
        state = ("done" if row.get("exit_code") == 0 else "failed") if end is not None else (
            "waiting-runner" if waiting else ("stalled" if now - activity > stall else "running"))
        report = base / row["report"]
        lines = report.read_text(encoding="utf-8", errors="replace").splitlines() if report.exists() else []
        row.update(state=state, elapsed_s=max(0, (end if end is not None else now) - start),
                   silent_s=max(0, now - activity), requests=requests, failed_requests=failures,
                   claim=lines[0] if lines else "unknown")
        rows.append(row)
    intervals = []
    per_lane = {}
    for record in history:
        start = max(now - window, record["started_at"])
        end = min(now, record["ended_at"] if record.get("ended_at") is not None else now)
        if end > start:
            intervals.append((start, end))
            per_lane.setdefault(record["lane"], []).append((start, end))
    busy = sum(union_seconds(v) for v in per_lane.values())
    capacity = len(config["lanes"]) * window
    return {"at": now, "rows": rows, "missing": missing, "errors": errors,
            "running": sum(r.get("ended_at") is None for r in rows),
            "stalled": [r["id"] for r in rows if r["state"] == "stalled"],
            "worker_minutes": busy / 60, "window_s": window,
            "idle_capacity_minutes": (capacity - busy) / 60,
            "all_idle_seconds": window - union_seconds(intervals),
            "utilization": busy / capacity,
            "all_done": bool(rows) and not missing and not errors and all(r.get("ended_at") is not None for r in rows)}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", required=True)
    ap.add_argument("--runs", nargs="+", help="Exact current-round run IDs; missing IDs are never done")
    ap.add_argument("--watch", type=float, default=0, help="Poll seconds; 0 takes one snapshot")
    ap.add_argument("--stall", type=float, default=6, help="Silent minutes before wake-up")
    ap.add_argument("--window", type=float, default=3600, help="Efficiency window in seconds")
    args = ap.parse_args()
    try:
        config = load_config(args.config)
        if args.watch < 0 or args.stall <= 0 or args.window <= 0:
            raise ValueError("invalid timing argument")
        path = Path(config["base"]) / "monitor.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        while True:
            data = snapshot(config, args.runs, args.stall * 60, args.window)
            with path.open("a", encoding="ascii") as out:
                out.write(json.dumps(data) + "\n")
            print(json.dumps(data), flush=True)
            if data["errors"]:
                print("WAKE: invalid run records", flush=True)
                return 2
            if data["stalled"]:
                print("WAKE: stalled " + ", ".join(data["stalled"]), flush=True)
                return 1
            if data["all_done"]:
                print("WAKE: all done (inspect exit codes and independent verdicts)", flush=True)
                return 0
            if not args.watch:
                return 0
            time.sleep(args.watch)
    except (OSError, ValueError, KeyError) as exc:
        ap.exit(2, "ERROR: %s\n" % exc)


if __name__ == "__main__":
    raise SystemExit(main())
