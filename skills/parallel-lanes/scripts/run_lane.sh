#!/bin/sh
""":"
exec "${PYTHON:-python3}" -B "$0" "$@"
":"""
"""Launch one agent with a brief on stdin and explicit reasoning effort.

This file runs with either sh or Python. Agent flags are supplied as argv.
"""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from lane_runner import atomic, identifier, load_config, lock_file


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", required=True)
    ap.add_argument("--lane", required=True)
    ap.add_argument("--run", required=True, help="Unique run ID; never reused")
    ap.add_argument("--round", type=int, required=True)
    ap.add_argument("--brief", required=True)
    ap.add_argument("--effort", required=True, help="Explicit agent-supported reasoning setting")
    ap.add_argument("--agent", required=True, help="Worker identity for attribution")
    ap.add_argument("--dispatched-by", required=True)
    ap.add_argument("--timeout", type=float, default=3600)
    ap.add_argument("command", nargs=argparse.REMAINDER,
                    help="After --, agent argv including {effort}; brief supplied on stdin")
    a = ap.parse_args()
    try:
        identifier(a.run)
        if a.round < 1 or a.timeout <= 0:
            raise ValueError("round and timeout must be positive")
        config = load_config(a.config)
        lane = config["lanes"][a.lane]
        argv = a.command[1:] if a.command[:1] == ["--"] else a.command
        if not argv or not any("{effort}" in word for word in argv):
            raise ValueError("agent argv must explicitly contain {effort}")
        values = {"effort": a.effort, "worktree": lane["worktree"], "lane": a.lane,
                  "port": str(lane["port"])}
        argv = [word.format_map(values) for word in argv]
        base = Path(config["base"])
        logs = base / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        (base / "reports").mkdir(parents=True, exist_ok=True)
        with lock_file(logs / (a.lane + ".launch.lock")):
            meta_path = logs / (a.run + ".json")
            log_path = logs / (a.run + ".out.txt")
            if meta_path.exists() or log_path.exists():
                raise ValueError("run ID already exists; choose a new ID")
            with Path(a.brief).open("rb") as brief, log_path.open("xb") as log:
                meta = {"id": a.run, "lane": a.lane, "round": a.round, "agent": a.agent,
                        "dispatched_by": a.dispatched_by, "effort": a.effort,
                        "started_at": time.time(), "ended_at": None, "exit_code": None,
                        "report": "reports/" + a.run + ".md", "log": "logs/" + log_path.name}
                atomic(meta_path, json.dumps(meta, indent=2) + "\n")
                log.write(("Requested reasoning effort: " + a.effort + "\n").encode())
                log.flush()
                code = 127
                proc = None
                def interrupted(signum, frame):
                    raise KeyboardInterrupt
                signal.signal(signal.SIGTERM, interrupted)
                try:
                    proc = subprocess.Popen(argv, cwd=lane["worktree"], stdin=brief,
                                            stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
                    code = proc.wait(timeout=a.timeout)
                except subprocess.TimeoutExpired:
                    code = 124
                except KeyboardInterrupt:
                    code = 130
                except OSError as exc:
                    log.write(("Launch failed: " + str(exc) + "\n").encode())
                finally:
                    if proc is not None and proc.poll() is None:
                        os.killpg(proc.pid, signal.SIGKILL)
                        proc.wait()
                    meta.update(ended_at=time.time(), exit_code=code)
                    atomic(meta_path, json.dumps(meta, indent=2) + "\n")
                    atomic(logs / (a.run + ".done"), "exit=%d at=%.3f\n" % (code, meta["ended_at"]))
                print("%s exit=%d; log=%s" % (a.run, code, log_path))
                return code if code >= 0 else 128 - code
    except (OSError, ValueError, KeyError) as exc:
        ap.exit(2, "ERROR: %s\n" % exc)


if __name__ == "__main__":
    sys.exit(main())
