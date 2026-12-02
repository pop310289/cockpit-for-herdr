#!/usr/bin/env python3
"""Run allow-listed argv commands from per-lane request files (POSIX)."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess
import tempfile
import threading
import time


def atomic(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".write-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(text)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def identifier(value):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", value):
        raise ValueError("invalid identifier: " + value)
    return value


def load_config(path):
    path = Path(path).resolve()
    config = json.loads(path.read_text(encoding="utf-8"))
    config["base"] = str((path.parent / config.get("base", ".")).resolve())
    ports, roots = set(), set()
    for name, lane in config["lanes"].items():
        identifier(name)
        root = str((path.parent / lane["worktree"]).resolve())
        if root in roots or not Path(root).is_dir():
            raise ValueError("worktrees must exist and be distinct")
        roots.add(root)
        lane["worktree"] = root
        port = lane["port"]
        if type(port) is not int or not 1024 <= port <= 65535 or port in ports:
            raise ValueError("ports must be distinct integers from 1024 through 65535")
        ports.add(port)
        if not set(lane["commands"]) <= set(config["commands"]):
            raise ValueError("unknown allowed command")
    if not config["lanes"]:
        raise ValueError("at least one lane is required")
    for name, spec in config["commands"].items():
        identifier(name)
        if not spec.get("argv") or not all(isinstance(x, str) for x in spec["argv"]):
            raise ValueError("command argv must be a nonempty string array")
        if not 0 < spec.get("timeout", 300) <= 86400:
            raise ValueError("command timeout must be positive and at most one day")
        for pattern in spec.get("args", []):
            re.compile(pattern)
    return config


def lock_file(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = path.open("a")
    try:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        stream.close()
        raise ValueError("already in use: " + str(path))
    return stream


def execute(argv, cwd, timeout, env=None):
    """Bound captured memory and kill the process group on timeout."""
    with tempfile.TemporaryFile() as output:
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdout=output,
                                stderr=subprocess.STDOUT, start_new_session=True)
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            code = 124
        except BaseException:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            raise
        length = output.tell()
        output.seek(max(0, length - 65536))
        tail = output.read().decode("utf-8", "replace")
        if code == 124:
            tail += "\nTIMEOUT: process group terminated\n"
        return code, tail


def command(config, lane_name, line):
    if "\n" in line or "\r" in line or len(line) > 8192:
        raise ValueError("one command line of at most 8192 characters required")
    words = shlex.split(line)
    lane = config["lanes"][lane_name]
    if not words or words[0] not in lane["commands"]:
        raise ValueError("command is not allowed for this lane")
    spec = config["commands"][words[0]]
    args = words[1:]
    patterns = spec.get("args", [])
    if len(args) != len(patterns) or any(not re.fullmatch(p, a) for p, a in zip(patterns, args)):
        raise ValueError("arguments do not match the allow-list")
    values = {"lane": lane_name, "port": str(lane["port"]), "worktree": lane["worktree"]}
    values.update({"arg" + str(i): arg for i, arg in enumerate(args)})
    argv = [s.format_map(values) for s in spec["argv"]]
    cwd = (Path(lane["worktree"]) / spec.get("cwd", ".")).resolve()
    cwd.relative_to(Path(lane["worktree"]))
    env = dict(os.environ)
    env.update({k: str(v).format_map(values) for k, v in spec.get("env", {}).items()})
    return argv, cwd, spec.get("timeout", 300), env


def serve_lane(config, name, stop, once=False, poll=1):
    folder = Path(config["base"]) / "rq" / name
    folder.mkdir(parents=True, exist_ok=True)
    with lock_file(folder / ".runner.lock"):
        while not stop.is_set():
            for request in sorted(folder.glob("*.cmd")):
                if stop.is_set():
                    break
                if request.is_symlink() or not re.fullmatch(r"[A-Za-z0-9_-]+\.cmd", request.name):
                    continue
                response = request.with_suffix(".out")
                if response.exists():
                    continue
                claim = request.with_suffix(".claim")
                if claim.exists():
                    atomic(response, "exit=125 secs=0\nINDETERMINATE: prior runner stopped; inspect effects before resubmitting.\n")
                    continue
                start = time.time()
                with claim.open("x", encoding="ascii") as out:
                    out.write(str(start))
                active = folder / "active.json"
                try:
                    if request.stat().st_size > 8192:
                        raise ValueError("request too large")
                    line = request.read_text(encoding="utf-8").rstrip("\n")
                    argv, cwd, timeout, env = command(config, name, line)
                    atomic(active, json.dumps({"request": request.name, "started_at": start,
                                              "deadline": start + timeout}))
                    code, output = execute(argv, cwd, timeout, env)
                except Exception as exc:
                    code, output = 2, str(exc)
                finally:
                    if active.exists():
                        active.unlink()
                atomic(response, "exit=%d secs=%.3f\n%s\n" % (code, time.time() - start, output))
                print("%s %s exit=%d" % (name, request.name, code), flush=True)
            if once:
                return
            stop.wait(poll)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", required=True, help="Trusted JSON config; paths relative to its directory")
    ap.add_argument("--lanes", nargs="+", help="Serve only these configured lanes")
    ap.add_argument("--once", action="store_true", help="Process the current queue, then exit")
    ap.add_argument("--poll", type=float, default=1)
    args = ap.parse_args()
    try:
        config = load_config(args.config)
        names = args.lanes or list(config["lanes"])
        if args.poll <= 0 or len(set(names)) != len(names) or any(n not in config["lanes"] for n in names):
            raise ValueError("invalid poll interval or lane selection")
        stop = threading.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: stop.set())
        with ThreadPoolExecutor(max_workers=len(names)) as pool:
            jobs = [pool.submit(serve_lane, config, n, stop, args.once, args.poll) for n in names]
            while not all(job.done() for job in jobs):
                if any(job.done() and job.exception() for job in jobs):
                    stop.set()
                stop.wait(0.1) if not stop.is_set() else time.sleep(0.1)
            for job in jobs:
                job.result()
    except (OSError, ValueError, KeyError) as exc:
        ap.exit(2, "ERROR: %s\n" % exc)


if __name__ == "__main__":
    main()
