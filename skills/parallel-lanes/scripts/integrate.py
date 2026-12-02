#!/usr/bin/env python3
"""Merge lanes, narrowly resolve a shared index, then guard, test, publish and measure.

Dry-run by default. Execution requires --execute and a disposable clean integration worktree.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys


def resolve_index(text):
    """Only union conflicting whole script/link lines; reject every other conflict."""
    pattern = re.compile(r"^<<<<<<<[^\n]*\n(.*?)^=======\n(.*?)^>>>>>>>[^\n]*(?:\n|$)", re.M | re.S)
    resource = re.compile(r'\s*(?:<script\b[^>]*\bsrc=["\'][^"\']+["\'][^>]*>\s*</script>|<link\b[^>]*\bhref=["\'][^"\']+["\'][^>]*>)\s*', re.I)
    def merge(match):
        left, right = match.group(1).splitlines(), match.group(2).splitlines()
        rows, sources = [], {}
        for line in left + right:
            if not line.strip():
                continue
            if not resource.fullmatch(line):
                raise ValueError("shared index conflict contains more than external script/link lines")
            source = re.search(r'\b(?:src|href)=["\']([^"\']+)', line, re.I).group(1)
            if source in sources and sources[source] != line.strip():
                raise ValueError("shared resource has conflicting attributes: " + source)
            sources[source] = line.strip()
            if line.strip() not in [r.strip() for r in rows]:
                rows.append(line)
        return "\n".join(rows) + "\n"
    result, count = pattern.subn(merge, text)
    if not count or re.search(r"^(<<<<<<<|=======|>>>>>>>|\|\|\|\|\|\|\|)", result, re.M):
        raise ValueError("unsupported conflict format")
    return result


def run(argv, cwd):
    result = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=900)
    if result.returncode:
        raise RuntimeError("command failed (%d): %s\n%s" % (result.returncode, argv[0], result.stderr[-3000:]))
    return result.stdout


def integrate(config, call=run):
    repo = Path(config["worktree"])
    def git(*args):
        return call(["git"] + list(args), repo)
    if git("status", "--porcelain").strip():
        raise ValueError("integration worktree must be clean, including untracked files")
    merge_head = Path(git("rev-parse", "--git-path", "MERGE_HEAD").strip())
    if (repo / merge_head).exists():
        raise ValueError("a merge is already in progress")
    for branch in config["branches"]:
        try:
            git("merge", "--no-ff", "--no-edit", branch)
        except RuntimeError:
            conflicts = git("diff", "--name-only", "--diff-filter=U").splitlines()
            if conflicts != [config["shared_index"]]:
                raise RuntimeError("merge stopped; inspect conflicts manually: " + repr(conflicts))
            path = repo / config["shared_index"]
            if path.is_symlink():
                raise ValueError("shared index must not be a symlink")
            path.resolve().relative_to(repo.resolve())
            before = path.read_text(encoding="utf-8")
            after = resolve_index(before)
            path.write_text(after, encoding="utf-8")
            git("add", "--", config["shared_index"])
            git("commit", "--no-edit")
    for stage in ("copy_guard", "checks", "publish", "measure"):
        for argv in config.get(stage, []):
            output = call(argv, repo)
            print("%s: %s" % (stage, output[-2000:].strip()), flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", required=True, help="Integration JSON; command stages are arrays of argv arrays")
    ap.add_argument("--execute", action="store_true", help="Execute the reviewed plan within existing authorization")
    a = ap.parse_args()
    try:
        path = Path(a.config).resolve()
        config = json.loads(path.read_text(encoding="utf-8"))
        config["worktree"] = str((path.parent / config["worktree"]).resolve())
        index = Path(config["shared_index"])
        if index.is_absolute() or ".." in index.parts:
            raise ValueError("shared_index must stay inside the worktree")
        (Path(config["worktree"]) / index).resolve().relative_to(Path(config["worktree"]))
        if not config["branches"] or any(not isinstance(b, str) or b.startswith("-") for b in config["branches"]):
            raise ValueError("explicit branch names required")
        for stage in ("copy_guard", "checks", "publish", "measure"):
            commands = config.get(stage)
            if not isinstance(commands, list) or not commands:
                raise ValueError(stage + " requires at least one command")
            if any(not isinstance(cmd, list) or not cmd or not all(isinstance(s, str) for s in cmd) for cmd in commands):
                raise ValueError("commands must be nonempty argv arrays")
        if not a.execute:
            print(json.dumps(config, indent=2))
            print("DRY RUN: no commands executed. Publishing uses only the configured command.")
            return 0
        integrate(config)
        return 0
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.TimeoutExpired) as exc:
        ap.exit(2, "STOPPED: %s\n" % exc)


if __name__ == "__main__":
    sys.exit(main())
