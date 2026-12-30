"""Behavior tests for idempotent, locked, crash-safe decision queue.

Exercises scripts/dolios_jev_230.py queue_put / queue_list / queue_process_next
across duplicate submissions, ID conflicts, multi-process contention,
mid-rewrite crashes, and legacy files containing malformed JSONL lines.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import dolios_jev_230 as jev


class DecisionQueueBehaviorTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.state = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_duplicate_put_stores_one_row_and_allows_requeue_after_done(self):
        job_a = {"kind": "route", "path": "cua-s1-forms", "live": {"task": "t1", "n": 1}}
        # Same semantic job with different key order and volatile timestamp field.
        job_a_dup = {"live": {"n": 1, "task": "t1"}, "path": "cua-s1-forms", "kind": "route", "when": "2020-01-01T00:00:00Z"}

        r1 = jev.queue_put(self.state, job_a)
        r2 = jev.queue_put(self.state, job_a_dup)

        self.assertTrue(r1.get("ok"))
        self.assertTrue(r1.get("added"), f"first put should report added=True: {r1}")
        self.assertFalse(r1.get("duplicate"))

        self.assertTrue(r2.get("ok"))
        self.assertFalse(r2.get("added"), f"duplicate put should report added=False: {r2}")
        self.assertTrue(r2.get("duplicate"), f"duplicate put should report duplicate=True: {r2}")

        rows = jev.queue_list(self.state)
        self.assertEqual(len(rows), 1, f"expected 1 row after duplicate put, got {len(rows)}")

        # Process the job, then verify an implicit-key job (like CLI queue put) can be re-queued.
        with mock.patch.object(jev, "route_model_tool", return_value={"ok": True, "choice": "local", "copy": "READY"}):
            nxt = jev.queue_process_next(self.state, ROOT=ROOT)
        self.assertTrue(nxt.get("ok"))
        self.assertEqual(nxt.get("queue_status"), "done")

        r3 = jev.queue_put(self.state, job_a)
        self.assertTrue(r3.get("ok"))
        self.assertTrue(r3.get("added"), f"implicit job should be re-queueable after done: {r3}")
        self.assertEqual(len(jev.queue_list(self.state)), 2)

        # Explicit ID stays idempotent even after completion.
        id_job = {"id": "req-done-1", "kind": "route", "path": "cua-s1-forms", "live": {"x": 1}}
        e1 = jev.queue_put(self.state, id_job)
        self.assertTrue(e1.get("ok") and e1.get("added"))
        with mock.patch.object(jev, "route_model_tool", return_value={"ok": True, "choice": "local", "copy": "READY"}):
            jev.queue_process_next(self.state, ROOT=ROOT)  # drains r3
            jev.queue_process_next(self.state, ROOT=ROOT)  # drains id_job
        e2 = jev.queue_put(self.state, id_job)
        self.assertTrue(e2.get("ok"))
        self.assertFalse(e2.get("added"))
        self.assertTrue(e2.get("duplicate"))
        self.assertEqual(e2.get("job", {}).get("status"), "done")

    def test_same_id_with_different_body_is_refused(self):
        first = {"id": "req-42", "kind": "route", "path": "cua-s1-forms", "live": {"note": "alpha"}}
        conflict_same_field = {"id": "req-42", "kind": "route", "path": "cua-s1-forms", "live": {"note": "beta"}}
        conflict_req_id = {"request_id": "req-42", "kind": "compact", "path": "cua-s1-forms", "messages": []}

        r1 = jev.queue_put(self.state, first)
        self.assertTrue(r1.get("ok") and r1.get("added"))

        r2 = jev.queue_put(self.state, conflict_same_field)
        self.assertFalse(r2.get("ok"), f"conflicting body for same id must be refused: {r2}")
        self.assertTrue(r2.get("conflict"), f"expected conflict=True: {r2}")
        self.assertIn("req-42", str(r2.get("error") or "") + " " + str(r2.get("copy") or ""))

        r3 = jev.queue_put(self.state, conflict_req_id)
        self.assertFalse(r3.get("ok"), f"conflicting body via request_id must be refused: {r3}")
        self.assertTrue(r3.get("conflict"))

        rows = jev.queue_list(self.state)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["live"], {"note": "alpha"})

    def test_concurrent_puts_from_separate_processes_store_one_row(self):
        n_procs = 12
        go_file = self.state / "go.flag"
        worker = (
            "import json, sys, time\n"
            "from pathlib import Path\n"
            f"sys.path.insert(0, {str(ROOT)!r})\n"
            "from scripts import dolios_jev_230 as jev\n"
            "state = Path(sys.argv[1])\n"
            "go = Path(sys.argv[2])\n"
            "while not go.exists():\n"
            "    time.sleep(0.005)\n"
            "rec = jev.queue_put(state, {'kind': 'route', 'path': 'cua-s1-forms', 'live': {'batch': 'race'}})\n"
            "print(json.dumps({'ok': rec.get('ok'), 'added': rec.get('added'), 'duplicate': rec.get('duplicate')}))\n"
        )
        procs = [
            subprocess.Popen(
                [sys.executable, "-c", worker, str(self.state), str(go_file)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            for _ in range(n_procs)
        ]
        time.sleep(0.15)
        go_file.write_text("go\n", encoding="utf-8")

        results = []
        for p in procs:
            out, err = p.communicate(timeout=30)
            self.assertEqual(p.returncode, 0, f"worker failed: {err}")
            results.append(json.loads(out.strip()))

        self.assertTrue(all(r["ok"] for r in results), f"all puts should succeed: {results}")
        added_count = sum(1 for r in results if r["added"] is True)
        dup_count = sum(1 for r in results if r["duplicate"] is True)
        self.assertEqual(added_count, 1, f"exactly 1 process should add the job, got {added_count}: {results}")
        self.assertEqual(dup_count, n_procs - 1, f"other {n_procs - 1} should see duplicate, got {dup_count}")

        raw_lines = [l for l in jev.queue_path(self.state).read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(len(raw_lines), 1, f"expected 1 JSONL line on disk, got {len(raw_lines)}")
        self.assertEqual(len(jev.queue_list(self.state)), 1)

    def test_concurrent_processors_run_each_job_exactly_once(self):
        n_jobs = 6
        n_workers = 8
        for i in range(n_jobs):
            rec = jev.queue_put(
                self.state,
                {"id": f"job-{i}", "kind": "route", "path": "cua-s1-forms", "live": {"job_num": i}},
            )
            self.assertTrue(rec.get("ok"))

        go_file = self.state / "go_proc.flag"
        run_log = self.state / "runs.log"
        worker = (
            "import json, os, sys, time\n"
            "from pathlib import Path\n"
            f"sys.path.insert(0, {str(ROOT)!r})\n"
            "from scripts import dolios_jev_230 as jev\n"
            "state = Path(sys.argv[1])\n"
            "go = Path(sys.argv[2])\n"
            "log = Path(sys.argv[3])\n"
            "def fake_route(live, path='cua-s1-forms'):\n"
            "    time.sleep(0.03)\n"
            "    fd = os.open(str(log), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)\n"
            "    try:\n"
            "        os.write(fd, (json.dumps({'job_num': live.get('job_num'), 'pid': os.getpid()}) + '\\n').encode())\n"
            "    finally:\n"
            "        os.close(fd)\n"
            "    return {'ok': True, 'choice': 'local', 'copy': 'READY'}\n"
            "jev.route_model_tool = fake_route\n"
            "while not go.exists():\n"
            "    time.sleep(0.005)\n"
            "while True:\n"
            "    rec = jev.queue_process_next(state, ROOT=Path(sys.argv[4]))\n"
            "    if not rec.get('ok') and rec.get('error') == 'empty':\n"
            "        break\n"
        )
        procs = [
            subprocess.Popen(
                [sys.executable, "-c", worker, str(self.state), str(go_file), str(run_log), str(ROOT)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            for _ in range(n_workers)
        ]
        time.sleep(0.15)
        go_file.write_text("go\n", encoding="utf-8")

        for p in procs:
            out, err = p.communicate(timeout=30)
            self.assertEqual(p.returncode, 0, f"processor worker failed: {err}")

        executed = [json.loads(line)["job_num"] for line in run_log.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(executed), n_jobs, f"each job must run once; got executions={executed}")
        self.assertEqual(sorted(executed), list(range(n_jobs)))

        rows = jev.queue_list(self.state)
        self.assertEqual(len(rows), n_jobs)
        self.assertTrue(all(r.get("status") == "done" for r in rows), f"all jobs should be done: {rows}")

    def test_crash_mid_rewrite_leaves_queue_file_intact(self):
        jev.queue_put(self.state, {"id": "k1", "kind": "route", "path": "cua-s1-forms", "live": {"v": 1}})
        jev.queue_put(self.state, {"id": "k2", "kind": "route", "path": "cua-s1-forms", "live": {"v": 2}})
        qpath = jev.queue_path(self.state)
        before_bytes = qpath.read_bytes()

        with mock.patch("os.replace", side_effect=RuntimeError("simulated crash mid-rewrite")):
            with self.assertRaises(RuntimeError):
                jev.queue_put(self.state, {"id": "k3", "kind": "route", "path": "cua-s1-forms", "live": {"v": 3}})
            with mock.patch.object(jev, "route_model_tool", return_value={"ok": True, "choice": "local", "copy": "READY"}):
                with self.assertRaises(RuntimeError):
                    jev.queue_process_next(self.state, ROOT=ROOT)

        self.assertEqual(qpath.read_bytes(), before_bytes, "queue file must stay intact after crash mid-rewrite")
        self.assertEqual([r["id"] for r in jev.queue_list(self.state)], ["k1", "k2"])
        # No stray temp files left behind.
        stray = [p.name for p in self.state.iterdir() if ".tmp" in p.name]
        self.assertEqual(stray, [], f"stray temp files left after crash: {stray}")

    def test_existing_queue_file_with_malformed_line_keeps_working(self):
        qpath = jev.queue_path(self.state)
        legacy_row = {"kind": "route", "path": "cua-s1-forms", "when": "2026-01-01T00:00:00Z", "issue": 230, "status": "queued"}
        malformed = "{not valid json at all"
        qpath.write_text(json.dumps(legacy_row) + "\n" + malformed + "\n", encoding="utf-8")

        # Duplicate of the legacy queued row is detected.
        dup = jev.queue_put(self.state, {"kind": "route", "path": "cua-s1-forms"})
        self.assertTrue(dup.get("ok"))
        self.assertFalse(dup.get("added"), f"legacy queued row should dedupe: {dup}")
        self.assertTrue(dup.get("duplicate"))

        # Adding a distinct job works.
        added = jev.queue_put(self.state, {"id": "after-bad", "kind": "route", "path": "cua-s1-forms", "live": {"ok": 1}})
        self.assertTrue(added.get("ok") and added.get("added"))

        # Processing works and does not silently drop the malformed line.
        with mock.patch.object(jev, "route_model_tool", return_value={"ok": True, "choice": "local", "copy": "READY"}):
            nxt = jev.queue_process_next(self.state, ROOT=ROOT)
        self.assertTrue(nxt.get("ok"))
        self.assertEqual(nxt.get("queue_status"), "done")

        raw_lines = qpath.read_text(encoding="utf-8").splitlines()
        self.assertIn(malformed, raw_lines, "malformed line must not be silently dropped on rewrite")

        rows = jev.queue_list(self.state)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].get("status"), "done")
        self.assertEqual(rows[1].get("status"), "queued")


if __name__ == "__main__":
    unittest.main()
