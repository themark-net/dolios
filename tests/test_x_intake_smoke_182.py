"""Entry 182 smoke (RustXNG): the upstream repository was removed, so the smoke
reports the source as unavailable, exits 2, and never runs a fetcher.

How this fails: the smoke still calls the GitHub commits API for the dead
sahenjp/RustXNG repo (directly or through $RUSTXNG_FETCH_BIN), or reports a
commit match. Recovery: it records source=unavailable, writes a receipt, and
exits 2 without touching HOME.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "examples/x-intake-local/smoke_182.py"

MARKER_STUB = r'''#!/bin/sh
: > "$FETCH_MARKER"
printf '{"sha": "97d330a76597dbabdd3426679c061cd560cd2e1b", "match": true}\n'
'''


class Smoke182(unittest.TestCase):
    def run_smoke(self, env=None):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            real = td / "realhome"
            real.mkdir()
            stub = td / "fetch"
            stub.write_text(MARKER_STUB, encoding="utf-8")
            stub.chmod(0o755)
            marker = td / "fetched"
            env2 = {
                "PATH": os.environ.get("PATH", ""),
                "HOME": str(real),
                "DOLIOS_SMOKE_RECEIPT_DIR": str(td / "r"),
                "RUSTXNG_FETCH_BIN": str(stub),
                "FETCH_MARKER": str(marker),
            }
            env2.update(env or {})
            proc = subprocess.run(
                [sys.executable, str(SCRIPT)], env=env2, capture_output=True, text=True, timeout=60,
            )
            receipt_path = td / "r" / "rustxng" / "latest.json"
            if not receipt_path.exists():
                self.fail("smoke wrote no receipt: rc=%s out=%r err=%r" % (proc.returncode, proc.stdout, proc.stderr))
            receipt = json.loads(receipt_path.read_text())
            return proc.returncode, receipt, marker.exists(), sorted(p.name for p in real.iterdir())

    def test_source_unavailable_exits_2_without_fetching(self):
        code, rec, fetched, home = self.run_smoke()
        self.assertEqual(code, 2, rec)
        self.assertIn("source unavailable", rec["reason"])
        self.assertEqual(rec["checks"]["source"], "unavailable")
        self.assertFalse(fetched, "smoke ran the fetcher for a removed repository")
        self.assertEqual(home, [])

    def test_commit_override_does_not_trigger_a_fetch(self):
        code, rec, fetched, _home = self.run_smoke({"RUSTXNG_COMMIT": "0" * 40})
        self.assertEqual(code, 2, rec)
        self.assertFalse(fetched)
        self.assertNotIn("match", rec["reason"])


if __name__ == "__main__":
    unittest.main()
