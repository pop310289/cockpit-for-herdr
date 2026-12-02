#!/usr/bin/env python3
"""Local behavior checks. Integration commands are simulated, never executed."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import integrate
import lane_runner as runner
import monitor


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=str(Path(__file__).parent))
        self.root = Path(self.temp.name)
        self.old_tempdir = tempfile.tempdir
        tempfile.tempdir = str(self.root)
        self.addCleanup(self.cleanup)
        (self.root / "tree").mkdir()
        self.config = {"base": "job", "lanes": {"ui": {"worktree": "tree", "port": 8101,
                       "commands": ["echo", "slow", "count"]}}, "commands": {
            "echo": {"argv": [sys.executable, "-B", "-c", "import sys; print(sys.argv[1])", "{arg0}"],
                     "args": ["[a-z ]+"]},
            "slow": {"argv": [sys.executable, "-B", "-c", "import time; time.sleep(5)"], "timeout": 0.05},
            "count": {"argv": [sys.executable, "-B", "-c", "from pathlib import Path; p=Path('count'); p.write_text(p.read_text()+'x' if p.exists() else 'x')"]}}}
        self.path = self.root / "lanes.json"
        self.path.write_text(json.dumps(self.config))
        self.loaded = runner.load_config(self.path)
        self.queue = self.root / "job/rq/ui"
        self.queue.mkdir(parents=True)

    def cleanup(self):
        tempfile.tempdir = self.old_tempdir
        self.temp.cleanup()

    def drain(self):
        runner.serve_lane(self.loaded, "ui", threading.Event(), once=True)

    def test_allowlist_rejects_extra_arguments_and_shell_payload(self):
        for line in ("unknown", "echo okay extra", "echo 'x; echo bad'", "echo okay\necho bad"):
            with self.assertRaises(ValueError):
                runner.command(self.loaded, "ui", line)
        argv, _, _, _ = runner.command(self.loaded, "ui", "echo 'two words'")
        self.assertEqual(argv[-1], "two words")

    def test_completed_and_indeterminate_requests_are_not_replayed(self):
        (self.queue / "run-001.cmd").write_text("count\n")
        self.drain()
        self.drain()
        self.assertEqual((self.root / "tree/count").read_text(), "x")
        (self.queue / "run-002.cmd").write_text("count\n")
        (self.queue / "run-002.claim").write_text("previous attempt")
        self.drain()
        self.assertTrue((self.queue / "run-002.out").read_text().startswith("exit=125"))
        self.assertEqual((self.root / "tree/count").read_text(), "x")

    def test_timeout_does_not_block_next_request(self):
        (self.queue / "run-001.cmd").write_text("slow\n")
        (self.queue / "run-002.cmd").write_text("echo okay\n")
        self.drain()
        self.assertTrue((self.queue / "run-001.out").read_text().startswith("exit=124"))
        self.assertIn("okay", (self.queue / "run-002.out").read_text())

    def test_lock_and_symlink_request(self):
        with runner.lock_file(self.queue / ".runner.lock"):
            with self.assertRaises(ValueError):
                self.drain()
        (self.root / "outside.cmd").write_text("count\n")
        (self.queue / "bad.cmd").symlink_to(self.root / "outside.cmd")
        self.drain()
        self.assertFalse((self.root / "tree/count").exists())

    def test_launcher_effort_stdin_exit_and_immutable_ids(self):
        brief = self.root / "brief.md"
        brief.write_text("Test brief")
        argv = [sys.executable, "-B", str(SCRIPTS / "run_lane.sh"), "--config", str(self.path),
                "--lane", "ui", "--run", "ui-r1", "--round", "1", "--brief", str(brief),
                "--effort", "high", "--agent", "worker", "--dispatched-by", "lead", "--",
                sys.executable, "-B", "-c", "import sys; print(sys.argv[1], sys.stdin.read()); sys.exit(7)", "{effort}"]
        result = subprocess.run(argv, capture_output=True, text=True)
        self.assertEqual(result.returncode, 7, result.stderr)
        record = json.loads((self.root / "job/logs/ui-r1.json").read_text())
        self.assertEqual(record["exit_code"], 7)
        self.assertGreaterEqual(record["ended_at"], record["started_at"])
        self.assertIn("high Test brief", (self.root / "job/logs/ui-r1.out.txt").read_text())
        self.assertEqual(subprocess.run(argv, capture_output=True).returncode, 2)

    def test_monitor_no_false_empty_completion_and_interval_math(self):
        self.assertFalse(monitor.snapshot(self.loaded, now=4000)["all_done"])
        logs = self.root / "job/logs"
        logs.mkdir()
        records = [dict(id="r1", lane="ui", started_at=1000, ended_at=1600, exit_code=0,
                        log="logs/r1.out.txt", report="reports/r1.md"),
                   dict(id="r2", lane="ui", started_at=1500, ended_at=2200, exit_code=0,
                        log="logs/r2.out.txt", report="reports/r2.md")]
        for row in records:
            (logs / (row["id"] + ".json")).write_text(json.dumps(row))
        data = monitor.snapshot(self.loaded, now=4000)
        self.assertTrue(data["all_done"])
        self.assertEqual(data["worker_minutes"], 20)
        self.assertEqual(data["all_idle_seconds"], 2400)
        self.assertFalse(monitor.snapshot(self.loaded, ["missing"], now=4000)["all_done"])
        records[1].update(ended_at=None, exit_code=None)
        (logs / "r2.json").write_text(json.dumps(records[1]))
        data = monitor.snapshot(self.loaded, now=4000)
        self.assertEqual(data["stalled"], ["r2"])
        (self.queue / "active.json").write_text(json.dumps({"started_at": 3900, "deadline": 4100}))
        self.assertEqual(monitor.snapshot(self.loaded, now=4000)["rows"][0]["state"], "waiting-runner")

    def test_shared_index_resolution_is_narrow(self):
        source = '<head>\n<<<<<<< ours\n<script src="a.js"></script>\n=======\n<script src="b.js"></script>\n>>>>>>> theirs\n</head>\n'
        merged = integrate.resolve_index(source)
        self.assertIn('src="a.js"', merged)
        self.assertIn('src="b.js"', merged)
        for bad in (source.replace('<script src="b.js"></script>', '<main>new page</main>'),
                    source.replace('src="b.js"', 'defer src="a.js"')):
            with self.assertRaises(ValueError):
                integrate.resolve_index(bad)

    def test_monitor_rejects_malformed_timestamps(self):
        logs = self.root / "job/logs"
        logs.mkdir()
        for start, end in (("10", 20), (10, float("nan")), (True, 20), (10, 5000)):
            row = dict(id="r1", lane="ui", started_at=start, ended_at=end,
                       log="logs/r1.out.txt", report="reports/r1.md")
            (logs / "r1.json").write_text(json.dumps(row))
            data = monitor.snapshot(self.loaded, now=4000)
            self.assertTrue(data["errors"])
            self.assertFalse(data["all_done"])

    def test_integration_rejects_index_symlink_introduced_by_merge(self):
        repo = self.root / "tree"
        outside = self.root / "outside.html"
        outside.write_text("must stay unchanged")
        config = {"worktree": str(repo), "branches": ["lane/ui"], "shared_index": "index.html"}
        def fake(argv, cwd):
            if argv[1] == "rev-parse":
                return "missing-merge-head"
            if argv[1] == "merge":
                (repo / "index.html").symlink_to(outside)
                raise RuntimeError("conflict")
            if argv[1] == "diff":
                return "index.html\n"
            return ""
        with self.assertRaises(ValueError):
            integrate.integrate(config, call=fake)
        self.assertEqual(outside.read_text(), "must stay unchanged")

    def test_integration_stops_before_publish_on_failed_guard(self):
        calls = []
        config = {"worktree": str(self.root / "tree"), "branches": ["lane/ui"], "shared_index": "index.html",
                  "copy_guard": [["guard"]], "checks": [["test"]], "publish": [["publish"]], "measure": [["measure"]]}
        def fake(argv, cwd):
            calls.append(argv)
            if argv[0] == "guard":
                raise RuntimeError("copy found")
            return "missing-merge-head" if argv[1:2] == ["rev-parse"] else ""
        with self.assertRaises(RuntimeError):
            integrate.integrate(config, call=fake)
        self.assertNotIn(["publish"], calls)
        self.assertNotIn(["measure"], calls)


if __name__ == "__main__":
    unittest.main()
