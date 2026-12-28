"""Offline checks for the alook keyless trial artifacts (Entry 230).

No upstream checkout, pnpm install, or build is needed. The artifact tests read
the committed results, verdict, probe, and stage card. The probe exit tests run
eval/evals/alook/probe.py as a subprocess against a missing checkout, a
directory that is not a git checkout, a throwaway git checkout at another
commit, a pinned-looking checkout without dependencies, a pinned-looking
checkout without the dist or bundled build, and a pinned-looking checkout whose
node is missing, so a refusal can be produced without the real tool.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "eval" / "evals" / "alook"
PROBE = EVAL / "probe.py"
CARD = ROOT / "data" / "stages" / "alook.json"
PIN = "6b0f50f8e54c9d85dec2d887fdc2d70cafaed4af"

SECRET_PATTERNS = [
    re.compile(r"/home/"),
    re.compile(r"(?i)\b(api[_-]?key|secret|token|password)\s*[:=]\s*['\"]?[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\b(sk|ghp|gho|xox[abp])[-_][A-Za-z0-9]{16,}"),
    re.compile(r"BEGIN [A-Z ]*PRIVATE KEY"),
]
HOST_PATTERNS = [
    re.compile(r"\bnimo\b", re.I),
]


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def load_probe():
    spec = importlib.util.spec_from_file_location("alook_probe", PROBE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _alive(pid: int) -> bool:
    try:
        state = Path("/proc/%d/stat" % pid).read_text(encoding="utf-8").rsplit(")", 1)[1].split()[0]
    except (OSError, IndexError):
        return False
    return state != "Z"


class AlookTrialArtifacts(unittest.TestCase):
    def setUp(self):
        self.results = load(EVAL / "results.json")
        self.verdict = load(EVAL / "VERDICT.json")
        self.card = load(CARD)

    def test_pin_matches_card_and_artifacts(self):
        self.assertEqual(self.card["pin"], PIN)
        self.assertEqual(self.results["pin"], PIN)
        self.assertEqual(self.results["upstream_head"], PIN)
        self.assertEqual(self.verdict["pin"], PIN)
        self.assertEqual(self.verdict["upstream_head"], PIN)
        self.assertIn(PIN, PROBE.read_text(encoding="utf-8"))
        self.assertEqual(self.results["package_version"], "0.1.92")
        self.assertEqual(self.results["package"], "@alook/app")
        self.assertEqual(self.results["license"], "Apache-2.0")
        self.assertEqual(self.verdict["license_expression"], "Apache-2.0")
        self.assertEqual(self.verdict["license_sha256"], self.results["license_sha256"])
        self.assertEqual(self.verdict["package_json_sha256"], self.results["package_json_sha256"])
        self.assertEqual(self.results["license_sha256"],
                         "a7dd6dbc9804c7af32bc7e608c836920621d38bf730017aa267fe8b169043cf7")
        self.assertEqual(self.results["package_json_sha256"],
                         "ca1d5df327d857462f9646b54e8ccb660e9b5c03f66fb46e6b46bcfa65759e07")
        self.assertEqual(self.results["direct_dependency_count"], 10)
        self.assertEqual(len(self.results["direct_dependencies"]), 10)
        self.assertIn("wrangler", self.results["direct_dependencies"])
        self.assertEqual(self.verdict["direct_dependency_count"], 10)

    def test_card_promoted_to_i1_without_ceiling(self):
        self.assertEqual(self.card["integration_stage"], "I1")
        history = self.card.get("promotion_history", [])
        moves = [h for h in history if h.get("kind") == "stage" and h.get("from") == "I0" and h.get("to") == "I1"]
        self.assertEqual(len(moves), 1)
        self.assertEqual(moves[0]["result"], "promote")
        self.assertEqual(moves[0]["by"], "rules")
        self.assertEqual(moves[0]["verdict"], "eval/evals/alook/VERDICT.json")
        self.assertNotIn("tier_ceiling", self.card)
        self.assertNotIn("ceiling_history", self.card)
        self.assertFalse([h for h in history if h.get("kind") == "ceiling" and h.get("result") == "raise"])
        self.assertIn("probe:eval/evals/alook/results.json", self.card["evidence"])
        self.assertIn("probe:eval/evals/alook/probe.py", self.card["evidence"])
        self.assertTrue(self.card["next_gate"].startswith("I1 staged evaluation recorded."))
        self.assertEqual(self.card["next_gate"], self.verdict["next_gate"])

    def test_card_records_ceiling_refusal_on_modularity_gate(self):
        # Date is not asserted: the catalog loop may regenerate the entry on a later day.
        history = self.card.get("promotion_history", [])
        refusals = [h for h in history if h.get("kind") == "ceiling" and h.get("result") == "refuse"
                    and any(f.get("rule") == "R-modularity-gate" and f.get("detail") == "modularity_gate fail"
                            for f in h.get("failed", []))]
        self.assertTrue(refusals, "alook card lacks the R-modularity-gate ceiling refusal entry")
        self.assertEqual(refusals[-1]["by"], "rules")
        self.assertEqual(refusals[-1]["verdict"], "eval/evals/alook/VERDICT.json")
        self.assertNotIn("tier_ceiling", self.card)

    def test_verdict_required_fields_and_exact_gates(self):
        schema = load(ROOT / "docs" / "ops" / "VERDICT.schema.json")
        for key in schema["required"]:
            self.assertIn(key, self.verdict)
        self.assertEqual(self.verdict["value_gate"], "pass")
        self.assertEqual(self.verdict["modularity_gate"], "fail")
        legs = self.verdict["modularity_legs"]
        self.assertEqual(legs["bounded_surface"], "fail")
        for leg in ("local_code_needed", "isolatable", "reversible"):
            self.assertEqual(legs[leg], "pass")
        self.assertEqual(self.verdict["proposed_stage"], "I1")
        self.assertEqual(self.verdict["metric"], "alook_local_rooms_trial_checks")
        self.assertEqual(self.verdict["value"], self.results["checks_passed"])
        self.assertEqual(self.verdict["threshold"], self.results["checks_total"])
        crit = self.verdict["value_criteria"]
        met = [crit[k]["met"] for k in ("gap_fill", "operator_leverage", "evidence", "blast_radius")]
        self.assertEqual(met, [True, False, True, True])
        self.assertEqual(sum(1 for m in met if m), self.verdict["value_legs_passed"])
        self.assertEqual(self.verdict["value_legs_passed"], 3)

    def test_check_counts_agree(self):
        checks = self.results["checks"]
        self.assertEqual(self.results["checks_total"], len(checks))
        self.assertEqual(self.results["checks_passed"], sum(1 for v in checks.values() if v))
        self.assertEqual(self.results["checks_passed"], 20)
        self.assertEqual(self.results["checks_total"], 20)
        self.assertTrue(all(checks.values()))
        self.assertEqual(self.verdict["measured"]["checks"], checks)
        self.assertNotIn("runtime_under_50mb_copy_bar", checks)

    def test_local_rooms_behavior_recorded(self):
        self.assertTrue(self.results["startup"]["ready"])
        self.assertEqual(self.results["startup"]["services_listening"], [15210, 15211, 15212, 15213])
        self.assertEqual(self.results["account"]["status"], 200)
        self.assertTrue(self.results["account"]["session_cookie"])
        self.assertEqual(self.results["pairing"]["status"], 200)
        self.assertTrue(self.results["pairing"]["token_prefix_ok"])
        m = self.results["machine"]
        self.assertEqual(m["status"], "online")
        self.assertEqual(m["daemon_version"], "0.1.92")
        self.assertEqual(m["count"], 1)
        self.assertEqual(sorted(m["host_fields_omitted"]), ["displayName", "hostname", "osRelease"])
        for key in ("hostname", "displayName", "osRelease"):
            self.assertNotIn(key, m)
        s = self.results["server"]
        self.assertEqual(s["create_status"], 201)
        self.assertIn("dolios-trial", s["listed_names"])
        self.assertIn("owner", s["listed_roles"])
        self.assertTrue({"all", "room"} <= set(self.results["channels"]["names"]))
        b = self.results["bot"]
        self.assertEqual(b["create_status"], 201)
        self.assertTrue(b["bound_to_paired_machine"])
        self.assertEqual(b["listed"], [{"name": "trialbot", "runtime": "claude", "presence": "online"}])
        msg = self.results["message"]
        self.assertEqual(msg["post_status"], 201)
        self.assertEqual(msg["read_status"], 200)
        self.assertIn("hello from the offline trial", msg["read_contents"])
        self.assertEqual(self.results["unauthenticated_servers_status"], 401)
        sd = self.results["shutdown"]
        self.assertEqual(sd["stop_exit"], 0)
        self.assertEqual(sd["daemon_rows_after_app_stop"], 1)
        self.assertGreaterEqual(sd["daemon_groups_killed"], 1)
        self.assertEqual(sd["daemon_groups_alive_after_kill"], 0)
        self.assertFalse(sd["services_group_alive_after_kill"])
        self.assertEqual(sd["ports_listening_after"], [])
        self.assertEqual(self.results["filesystem"]["changed"], [])

    def test_footprint_recorded_against_copy_bar(self):
        fp = self.results["install_footprint"]
        runtime = fp["app_dist_bytes"] + fp["app_bundled_bytes"]
        self.assertEqual(fp["runtime_dist_plus_bundled_bytes"], runtime)
        self.assertEqual(fp["app_dist_bytes"], 4190906)
        self.assertEqual(fp["i2_copy_bar_bytes"], 50 * 1000 * 1000)
        self.assertEqual(fp["runtime_over_50mb_bar"], runtime > fp["i2_copy_bar_bytes"])
        self.assertTrue(fp["runtime_over_50mb_bar"])
        self.assertEqual(self.verdict["measured"]["install_footprint"], fp)
        self.assertEqual(self.verdict["modularity_gate"], "fail" if fp["runtime_over_50mb_bar"] else "pass")

    def test_probe_kills_process_groups_on_timeout(self):
        # Fail: stop_group skips the group kill once the leader has exited, so a
        # grandchild the leader forked keeps running.
        # Recover: the leader forks a sleeping grandchild and exits; stop_group
        # still kills the group and the grandchild is gone.
        mod = load_probe()
        leader_src = (
            "import os, sys, time\n"
            "pid = os.fork()\n"
            "if pid == 0:\n"
            "    open(sys.argv[1], 'w').write(str(os.getpid()))\n"
            "    time.sleep(120)\n"
            "    os._exit(0)\n"
            "while not os.path.exists(sys.argv[1]) or os.path.getsize(sys.argv[1]) == 0:\n"
            "    time.sleep(0.01)\n"
            "os._exit(0)\n"
        )
        with tempfile.TemporaryDirectory(prefix="alook-stop-") as tmp:
            pidfile = Path(tmp) / "grandchild.pid"
            leader = subprocess.Popen([sys.executable, "-c", leader_src, str(pidfile)],
                                      start_new_session=True)
            gpid = None
            try:
                leader.wait(timeout=15)
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and not (pidfile.exists() and pidfile.read_text().strip()):
                    time.sleep(0.02)
                gpid = int(pidfile.read_text().strip())
                self.assertIsNotNone(leader.poll(), "leader should have exited before stop_group")
                self.assertTrue(_alive(gpid), "grandchild should be running before stop_group")
                mod.stop_group(leader)
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and _alive(gpid):
                    time.sleep(0.05)
                self.assertFalse(_alive(gpid), "grandchild survived stop_group after the leader exited")
            finally:
                if gpid is not None and _alive(gpid):
                    try:
                        os.kill(gpid, 9)
                    except OSError:
                        pass
                if leader.poll() is None:
                    leader.kill()
                leader.wait()

    def test_kill_pgid_stops_detached_daemon_group(self):
        # Fail: the daemon detaches into its own session, so killing the start
        # command's group misses it and it keeps running after the probe.
        # Recover: kill_pgid on the daemon's own pgid ends it and its children.
        mod = load_probe()
        src = (
            "import os, sys, time\n"
            "pid = os.fork()\n"
            "if pid == 0:\n"
            "    open(sys.argv[1], 'w').write(str(os.getpid()))\n"
            "    time.sleep(120)\n"
            "    os._exit(0)\n"
            "time.sleep(120)\n"
        )
        with tempfile.TemporaryDirectory(prefix="alook-daemon-") as tmp:
            pidfile = Path(tmp) / "child.pid"
            daemon = subprocess.Popen([sys.executable, "-c", src, str(pidfile)], start_new_session=True)
            child = None
            try:
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and not (pidfile.exists() and pidfile.read_text().strip()):
                    time.sleep(0.02)
                child = int(pidfile.read_text().strip())
                pgid = os.getpgid(daemon.pid)
                self.assertNotEqual(pgid, os.getpgrp())
                mod.kill_pgid(pgid)
                daemon.wait(timeout=10)
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and _alive(child):
                    time.sleep(0.05)
                self.assertFalse(_alive(child), "daemon child survived kill_pgid")
                mod.kill_pgid(os.getpgrp())  # own group is never signalled
            finally:
                if child is not None and _alive(child):
                    try:
                        os.kill(child, 9)
                    except OSError:
                        pass
                if daemon.poll() is None:
                    os.killpg(daemon.pid, signal.SIGKILL)
                daemon.wait()

    def test_run_timeout_kills_grandchild_and_reports_timeout(self):
        mod = load_probe()
        src = (
            "import os, sys, time\n"
            "pid = os.fork()\n"
            "if pid == 0:\n"
            "    open(sys.argv[1], 'w').write(str(os.getpid()))\n"
            "time.sleep(120)\n"
        )
        with tempfile.TemporaryDirectory(prefix="alook-run-") as tmp:
            pidfile = Path(tmp) / "grandchild.pid"
            gpid = None
            try:
                res = mod.run([sys.executable, "-c", src, str(pidfile)], Path(tmp), dict(os.environ), timeout=2)
                self.assertTrue(res["timed_out"])
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and not (pidfile.exists() and pidfile.read_text().strip()):
                    time.sleep(0.02)
                gpid = int(pidfile.read_text().strip())
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and _alive(gpid):
                    time.sleep(0.05)
                self.assertFalse(_alive(gpid), "grandchild survived a run() timeout")
            finally:
                if gpid is not None and _alive(gpid):
                    try:
                        os.kill(gpid, 9)
                    except OSError:
                        pass

    def test_stop_group_never_signals_own_process_group(self):
        driver = (
            "import importlib.util, os, signal, sys\n"
            "spec = importlib.util.spec_from_file_location('p', sys.argv[1])\n"
            "mod = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(mod)\n"
            "signal.signal(signal.SIGTERM, signal.SIG_DFL)\n"
            "class Fake:\n"
            "    pid = os.getpgrp()\n"
            "    sent = []\n"
            "    def poll(self): return None\n"
            "    def send_signal(self, sig): self.sent.append(sig)\n"
            "    def wait(self, timeout=None): return 0\n"
            "fake = Fake()\n"
            "mod.stop_group(fake)\n"
            "open(sys.argv[2], 'w').write('returned %d' % len(fake.sent))\n"
        )
        with tempfile.TemporaryDirectory(prefix="alook-own-") as tmp:
            marker = Path(tmp) / "returned"
            proc = subprocess.Popen([sys.executable, "-c", driver, str(PROBE), str(marker)],
                                    start_new_session=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True)
            try:
                out, err = proc.communicate(timeout=60)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                out, err = proc.communicate()
                self.fail("driver hung\n" + out + err)
            self.assertEqual(proc.returncode, 0, "driver died (status %s): %s" % (proc.returncode, err))
            self.assertTrue(marker.is_file(), "stop_group did not return: " + err)
            self.assertGreaterEqual(int(marker.read_text().split()[1]), 1, "target process was not signalled")

    def test_child_cache_isolation_env(self):
        # Fail: child processes inherit the caller's HOME or cache dirs and write
        # into the real home.
        # Recover: the probe points HOME, XDG_*, TMPDIR, npm_config_cache,
        # COREPACK_HOME, and ALOOK_SELF_HOSTED_DIR inside its temp dir.
        mod = load_probe()
        with tempfile.TemporaryDirectory(prefix="alook-env-") as tmp:
            td = Path(tmp).resolve() / "probe-tmp"
            td.mkdir()
            base = {"HOME": "/srv/real-home", "TMPDIR": "/srv/real-tmp", "ALOOK_SELF_HOSTED_DIR": "/srv/real-alook",
                    "ALOOK_PROJECT_ROOT": "/srv/real-project", "PATH": os.environ.get("PATH", "")}
            env, iso_home = mod.child_env(base, td)
            for key in ("HOME", "TMPDIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME",
                        "npm_config_cache", "COREPACK_HOME", "ALOOK_SELF_HOSTED_DIR"):
                self.assertTrue(Path(env[key]).resolve().is_relative_to(td), "%s=%s not inside temp" % (key, env[key]))
                self.assertTrue(Path(env[key]).is_dir(), "%s dir not created" % key)
            self.assertEqual(Path(env["HOME"]), iso_home)
            self.assertNotIn("ALOOK_PROJECT_ROOT", env)
            # A child process really sees the isolated values.
            res = mod.run([sys.executable, "-c",
                           "import json, os; print(json.dumps({k: os.environ.get(k) for k in "
                           "('HOME', 'TMPDIR', 'npm_config_cache', 'COREPACK_HOME', 'ALOOK_SELF_HOSTED_DIR')}))"],
                          td, env, timeout=30)
            self.assertEqual(res["exit_code"], 0, res["stderr"])
            seen = json.loads(res["stdout"])
            for key, value in seen.items():
                self.assertTrue(Path(value).resolve().is_relative_to(td), "%s=%s leaked" % (key, value))
        recorded = self.results["environment"]["child_caches_in_probe_temp"]
        for key in ("HOME", "TMPDIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME",
                    "npm_config_cache", "COREPACK_HOME", "ALOOK_SELF_HOSTED_DIR"):
            self.assertIn(key, recorded)

    def test_snapshot_is_shallow_and_never_reads_contents(self):
        # Fail: the watched-path snapshot recurses through the real HOME and reads
        # whole files into memory, which exhausted host memory on a HOME with a
        # very large file.
        # Recover: snapshot lists only top-level entries and records metadata.
        mod = load_probe()
        with tempfile.TemporaryDirectory(prefix="alook-snap-") as tmp:
            base = Path(tmp) / "watched"
            (base / "deep" / "deeper").mkdir(parents=True)
            (base / "deep" / "deeper" / "nested.txt").write_text("x", encoding="utf-8")
            big = base / "big.bin"
            with open(big, "wb") as fh:
                fh.truncate(8 * 1024 ** 3)  # sparse: costs no disk, but 8 GiB if read
            (base / "top.txt").write_text("a", encoding="utf-8")
            before_rss = _rss_kb()
            snap = mod.snapshot([base], skip=[])
            after_rss = _rss_kb()
            keys = sorted(Path(k).name for k in snap)
            self.assertEqual(keys, ["big.bin", "deep", "top.txt"])
            self.assertLess(after_rss - before_rss, 512 * 1024, "snapshot memory grew like a content read")
            (base / "deep" / "deeper" / "another.txt").write_text("y", encoding="utf-8")
            self.assertEqual(mod.snapshot([base], skip=[]), snap)
            (base / "new.txt").write_text("z", encoding="utf-8")
            self.assertNotEqual(mod.snapshot([base], skip=[]), snap)
        src = PROBE.read_text(encoding="utf-8")
        snap_src = src[src.index("def snapshot("):src.index("def alook_state(")]
        self.assertNotIn("read_bytes", snap_src)
        self.assertNotIn("rglob", snap_src)

    def test_daemon_rows_parse_pid_before_state_marker(self):
        mod = load_probe()
        rows = mod.daemon_rows("ID  AGENTS  LAST ACTIVE  PID  STATE\n"
                               "cm_abc123  0/0  -  4242  * running\n")
        self.assertEqual(rows, [{"id": "cm_abc123", "pid": 4242, "state": "running"}])
        self.assertEqual(mod.daemon_rows("No daemons running on this machine.\n"), [])

    def test_scrub_drops_host_fields_and_replaces_hostname(self):
        mod = load_probe()
        data = {"machines": [{"hostname": "examplehost", "displayName": "examplehost", "osRelease": "1",
                              "status": "online", "note": "ran on examplehost"}]}
        out = mod.scrub(data, {"examplehost"})
        self.assertEqual(out, {"machines": [{"status": "online", "note": "ran on <host>"}]})

    def test_no_private_paths_hosts_secrets_or_binary_files(self):
        paths = sorted(EVAL.rglob("*")) + [CARD]
        scanned = 0
        for path in paths:
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            data = path.read_bytes()
            self.assertNotIn(b"\x00", data, "%s looks binary" % path.name)
            text = data.decode("utf-8")
            scanned += 1
            if path != CARD:
                self.assertNotIn(path.suffix.lower(), ("." + "hex", ".b64", ".base64"),
                                 "%s is a binary or encoded file" % path.name)
                encoded_lines = [
                    line.strip() for line in text.splitlines()
                    if re.fullmatch(r"[0-9A-Fa-f]{64,}", line.strip())
                    or re.fullmatch(r"[A-Za-z0-9+/]{80,}={0,2}", line.strip())
                ]
                self.assertLess(sum(len(line) for line in encoded_lines), 256,
                                "%s looks like an encoded blob" % path.name)
                self.assertIsNone(re.search(r"[A-Za-z0-9+/]{256,}", text),
                                  "%s contains a long encoded blob" % path.name)
            for pat in SECRET_PATTERNS + HOST_PATTERNS:
                self.assertIsNone(pat.search(text), "%s matches %s" % (path.name, pat.pattern))
        self.assertGreaterEqual(scanned, 4)


def _rss_kb() -> int:
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    except OSError:
        pass
    return 0


GIT_STUB = """#!/bin/sh
for a in "$@"; do
  if [ "$a" = "rev-parse" ]; then echo "%s"; exit 0; fi
  if [ "$a" = "status" ]; then exit 0; fi
done
exit 0
""" % PIN


def write_exec(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


class AlookProbeExits(unittest.TestCase):
    def run_probe(self, root: Path, *args: str, env_extra: dict | None = None):
        env = dict(os.environ, HOME=str(root / "h"), TMPDIR=str(root))
        env.pop("PYTHONDONTWRITEBYTECODE", None)  # exercise the probe with bytecode writing on
        (root / "h").mkdir(exist_ok=True)
        env.update(env_extra or {})
        env.setdefault("ALOOK_PROBE_ONLINE_WAIT_S", "0")  # stub never brings a machine online
        return subprocess.run([sys.executable, str(PROBE), *args, "--out", str(root / "out.json")],
                              capture_output=True, text=True, env=env, timeout=300, cwd=str(root))

    def fake_upstream(self, root: Path, with_modules: bool = True, with_dist: bool = True,
                      with_bundled: bool = True) -> Path:
        up = root / "up"
        app = up / "src" / "app"
        app.mkdir(parents=True)
        (up / "package.json").write_text(json.dumps({"name": "alook", "packageManager": "pnpm@10.33.0"}),
                                         encoding="utf-8")
        (app / "package.json").write_text(json.dumps({
            "name": "@alook/app", "version": "0.1.92", "license": "Apache-2.0",
            "engines": {"node": ">=22.12"}, "dependencies": {"wrangler": "4.169.0"},
        }), encoding="utf-8")
        (up / "LICENSE").write_text("                                 Apache License\n"
                                    "                           Version 2.0, January 2004\n", encoding="utf-8")
        if with_modules:
            (up / "node_modules" / ".bin").mkdir(parents=True)
            write_exec(up / "node_modules" / ".bin" / "wrangler", "#!/bin/sh\nexit 1\n")
        if with_dist:
            (app / "dist" / "daemon" / "cli").mkdir(parents=True)
            (app / "dist" / "index.js").write_text("// stub\n", encoding="utf-8")
            (app / "dist" / "daemon" / "cli" / "index.js").write_text("// stub\n", encoding="utf-8")
        if with_bundled:
            (app / "bundled" / "web").mkdir(parents=True)
        return up

    def git_commit(self, up: Path) -> str:
        genv = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
                    GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
        subprocess.run(["git", "init", "-q", str(up)], check=True, env=genv)
        subprocess.run(["git", "-C", str(up), "add", "."], check=True, env=genv)
        subprocess.run(["git", "-C", str(up), "commit", "-q", "-m", "x"], check=True, env=genv)
        return subprocess.run(["git", "-C", str(up), "rev-parse", "HEAD"], check=True,
                              capture_output=True, text=True, env=genv).stdout.strip()

    def stub_path(self, root: Path, git_pin: bool, node: bool = True) -> dict:
        bindir = root / "bin"
        bindir.mkdir()
        if git_pin:
            write_exec(bindir / "git", GIT_STUB)
        path = str(bindir)
        if not node:
            # PATH with git but without node.
            for d in os.environ.get("PATH", "").split(os.pathsep):
                if d and not (Path(d) / "node").exists():
                    path += os.pathsep + d
        else:
            path += os.pathsep + os.environ.get("PATH", "")
        return {"PATH": path}

    def assert_sentinel_kept(self, root: Path):
        self.assertEqual((root / "out.json").read_text(encoding="utf-8"), "sentinel\n")

    def test_missing_upstream_exits_2_without_output(self):
        with tempfile.TemporaryDirectory(prefix="alook-") as tmp:
            root = Path(tmp)
            (root / "out.json").write_text("sentinel\n", encoding="utf-8")
            proc = self.run_probe(root, "--upstream", str(root / "missing"))
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("upstream checkout missing", proc.stderr)
            self.assert_sentinel_kept(root)

    def test_non_git_upstream_exits_2_without_output(self):
        with tempfile.TemporaryDirectory(prefix="alook-") as tmp:
            root = Path(tmp)
            up = self.fake_upstream(root)
            self.assertFalse((up / ".git").exists())
            (root / "out.json").write_text("sentinel\n", encoding="utf-8")
            proc = self.run_probe(root, "--upstream", str(up))
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("upstream is not a git checkout", proc.stderr)
            self.assert_sentinel_kept(root)

    def test_mismatched_pin_exits_2_without_output(self):
        with tempfile.TemporaryDirectory(prefix="alook-") as tmp:
            root = Path(tmp)
            up = self.fake_upstream(root)
            head = self.git_commit(up)
            self.assertNotEqual(head, PIN)
            (root / "out.json").write_text("sentinel\n", encoding="utf-8")
            proc = self.run_probe(root, "--upstream", str(up))
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("upstream HEAD %s is not the pin %s" % (head, PIN), proc.stderr)
            self.assert_sentinel_kept(root)

    def test_missing_dependencies_exits_2_without_output(self):
        with tempfile.TemporaryDirectory(prefix="alook-") as tmp:
            root = Path(tmp)
            up = self.fake_upstream(root, with_modules=False)
            self.git_commit(up)
            (root / "out.json").write_text("sentinel\n", encoding="utf-8")
            proc = self.run_probe(root, "--upstream", str(up), env_extra=self.stub_path(root, git_pin=True))
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("upstream dependencies missing", proc.stderr)
            self.assert_sentinel_kept(root)

    def test_missing_dist_build_exits_2_without_output(self):
        with tempfile.TemporaryDirectory(prefix="alook-") as tmp:
            root = Path(tmp)
            up = self.fake_upstream(root, with_dist=False)
            self.git_commit(up)
            (root / "out.json").write_text("sentinel\n", encoding="utf-8")
            proc = self.run_probe(root, "--upstream", str(up), env_extra=self.stub_path(root, git_pin=True))
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("upstream build missing: src/app/dist", proc.stderr)
            self.assert_sentinel_kept(root)

    def test_missing_bundled_build_exits_2_without_output(self):
        with tempfile.TemporaryDirectory(prefix="alook-") as tmp:
            root = Path(tmp)
            up = self.fake_upstream(root, with_bundled=False)
            self.git_commit(up)
            (root / "out.json").write_text("sentinel\n", encoding="utf-8")
            proc = self.run_probe(root, "--upstream", str(up), env_extra=self.stub_path(root, git_pin=True))
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("upstream build missing: src/app/bundled", proc.stderr)
            self.assert_sentinel_kept(root)

    def test_missing_node_exits_2_without_output(self):
        with tempfile.TemporaryDirectory(prefix="alook-") as tmp:
            root = Path(tmp)
            up = self.fake_upstream(root)
            self.git_commit(up)
            (root / "out.json").write_text("sentinel\n", encoding="utf-8")
            proc = self.run_probe(root, "--upstream", str(up),
                                  env_extra=self.stub_path(root, git_pin=True, node=False))
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("node missing", proc.stderr)
            self.assert_sentinel_kept(root)




def _wait_gone(pid: int, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and _alive(pid):
        time.sleep(0.05)
    return not _alive(pid)


def _kill_if_alive(pid: int | None) -> None:
    if pid is not None and _alive(pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


NODE_STUB = r'''#!/bin/sh
# Stub node for the offline alook probe: records calls, optionally starts a
# detached fake daemon, and optionally writes into the caller's real ~/.alook.
echo "$*" >> "$PROBE_STUB_LOG"
if [ "$1" = "--version" ]; then echo v0.0.0-stub; exit 0; fi
case "$*" in
  *"daemon start"*)
    if [ -n "$PROBE_STUB_DAEMON_PIDFILE" ]; then
      # Detached fake daemon in its own session; record its real pid once it leads that session.
      setsid sleep 300 >/dev/null 2>&1 &
      dpid=$!
      i=0
      while [ $i -lt 100 ]; do
        pgid=$(ps -o pgid= -p "$dpid" 2>/dev/null | tr -d ' ')
        [ "$pgid" = "$dpid" ] && break
        i=$((i+1)); sleep 0.02
      done
      echo "$dpid" > "$PROBE_STUB_DAEMON_PIDFILE"
    fi
    exit 1 ;;
  *"daemon list"*)
    if [ -n "$PROBE_STUB_DAEMON_PIDFILE" ] && [ -s "$PROBE_STUB_DAEMON_PIDFILE" ]; then
      echo "ID  AGENTS  LAST ACTIVE  PID  STATE"
      echo "cm_stub0001  0/0  -  $(cat "$PROBE_STUB_DAEMON_PIDFILE")  * running"
    else
      echo "No daemons running on this machine."
    fi
    exit 0 ;;
esac
if [ -n "$PROBE_STUB_TOUCH_HOME" ]; then
  mkdir -p "$PROBE_STUB_TOUCH_HOME/.alook"
  echo touched >> "$PROBE_STUB_TOUCH_HOME/.alook/state.json"
fi
exit 1
'''


class AlookProbeBehavior(AlookProbeExits):
    # Do not rerun the inherited refusal tests; AlookProbeExits already runs them.
    test_missing_upstream_exits_2_without_output = None
    test_non_git_upstream_exits_2_without_output = None
    test_mismatched_pin_exits_2_without_output = None
    test_missing_dependencies_exits_2_without_output = None
    test_missing_dist_build_exits_2_without_output = None
    test_missing_bundled_build_exits_2_without_output = None
    test_missing_node_exits_2_without_output = None

    def stub_node_path(self, root: Path) -> dict:
        bindir = root / "bin"
        bindir.mkdir(exist_ok=True)
        write_exec(bindir / "git", GIT_STUB)
        write_exec(bindir / "node", NODE_STUB)
        return {"PATH": str(bindir) + os.pathsep + os.environ.get("PATH", "")}

    def pinned_stub_run(self, root: Path, extra: dict | None = None):
        up = self.fake_upstream(root)
        self.git_commit(up)
        env = self.stub_node_path(root)
        env["PROBE_STUB_LOG"] = str(root / "bin" / "node-calls.log")
        env.update(extra or {})
        return self.run_probe(root, "--upstream", str(up), env_extra=env)

    def test_pinned_checkout_failed_check_exits_1(self):
        # Fail: the probe returns 0 even though checks failed on a pinned checkout.
        # Recover: a pinned checkout whose stub node fails every call writes
        # results with failed checks and exits 1 (not 0, not the refusal code 2).
        with tempfile.TemporaryDirectory(prefix="alook-fail-") as tmp:
            root = Path(tmp)
            proc = self.pinned_stub_run(root)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            summary = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertTrue(summary["failed"], summary)
            self.assertLess(summary["checks_passed"], summary["checks_total"])
            written = load(root / "out.json")
            self.assertEqual(written["checks_passed"], summary["checks_passed"])
            self.assertNotIn("/home/", (root / "out.json").read_text(encoding="utf-8"))

    def _daemon_case(self, probe: Path) -> tuple[int, int | None, bool, dict]:
        with tempfile.TemporaryDirectory(prefix="alook-dpg-") as tmp:
            root = Path(tmp)
            pidfile = root / "daemon.pid"
            dpid = None
            try:
                up = self.fake_upstream(root)
                self.git_commit(up)
                env = self.stub_node_path(root)
                env["PROBE_STUB_LOG"] = str(root / "bin" / "node-calls.log")
                env["PROBE_STUB_DAEMON_PIDFILE"] = str(pidfile)
                proc = subprocess.run([sys.executable, str(probe), "--upstream", str(up),
                                       "--out", str(root / "out.json")],
                                      capture_output=True, text=True, timeout=300, cwd=str(root),
                                      env=dict(os.environ, HOME=str(root / "h"), TMPDIR=str(root),
                                               ALOOK_PROBE_ONLINE_WAIT_S="0", **env))
                self.assertTrue(pidfile.exists(), "stub never started the fake daemon\n" + proc.stdout + proc.stderr)
                dpid = int(pidfile.read_text().strip())
                written = load(root / "out.json") if (root / "out.json").is_file() else {}
                return proc.returncode, dpid, _wait_gone(dpid), written
            finally:
                if dpid is None and pidfile.exists() and pidfile.read_text().strip():
                    dpid = int(pidfile.read_text().strip())
                if dpid is not None:
                    try:
                        os.killpg(dpid, signal.SIGKILL)
                    except OSError:
                        pass
                    _kill_if_alive(dpid)

    def test_daemon_process_group_recorded_and_killed_on_cleanup(self):
        # Fail: daemon process-group recording is disabled at either daemon list
        # site, so a daemon that stop leaves running survives the probe.
        # Recover: the probe records the listed daemon's pgid and kills that
        # group during cleanup.
        code, dpid, gone, written = self._daemon_case(PROBE)
        self.assertEqual(code, 1)
        shutdown = written.get("shutdown", {})
        self.assertGreaterEqual(shutdown.get("daemon_groups_killed", 0), 1,
                                "probe did not record the fake daemon's process group: %r" % shutdown)
        self.assertEqual(shutdown.get("daemon_groups_alive_after_kill"), 0, shutdown)
        self.assertTrue(gone, "detached fake daemon survived probe cleanup")

    def test_real_home_alook_state_change_is_caught(self):
        # Fail: the ~/.alook state comparison is skipped; ~/.alook is a top-level
        # directory, which the shallow snapshot compares by kind only, so a write
        # inside an existing ~/.alook goes unnoticed.
        # Recover: ~/.alook size and mtime are compared separately, so the write
        # marks watched_paths_unchanged false.
        with tempfile.TemporaryDirectory(prefix="alook-state-") as tmp:
            root = Path(tmp)
            home = root / "h"
            (home / ".alook").mkdir(parents=True)
            (home / ".alook" / "existing.json").write_text("{}", encoding="utf-8")
            proc = self.pinned_stub_run(root, {"PROBE_STUB_TOUCH_HOME": str(home)})
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            written = load(root / "out.json")
            self.assertTrue((home / ".alook" / "state.json").is_file(), "stub did not write ~/.alook")
            self.assertFalse(written["checks"]["watched_paths_unchanged"],
                             "write inside the real ~/.alook was not detected")

    def test_real_home_untouched_keeps_watched_paths_unchanged(self):
        with tempfile.TemporaryDirectory(prefix="alook-state-") as tmp:
            root = Path(tmp)
            (root / "h" / ".alook").mkdir(parents=True)
            proc = self.pinned_stub_run(root)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertTrue(load(root / "out.json")["checks"]["watched_paths_unchanged"])

    def test_run_timeout_returns_promptly_and_kills_pipe_holding_grandchild(self):
        # Fail: run() drops start_new_session, so on timeout the grandchild stays
        # in the probe's own group, stop_group only signals the leader, and the
        # grandchild keeps the output pipe open until it exits (120 s).
        # Recover: the child leads its own session and the whole group is killed,
        # so run() returns within seconds.
        mod = load_probe()
        src = (
            "import os, sys, time\n"
            "pid = os.fork()\n"
            "if pid == 0:\n"
            "    open(sys.argv[1], 'w').write(str(os.getpid()))\n"
            "    time.sleep(120)\n"
            "    os._exit(0)\n"
            "time.sleep(120)\n"
        )
        with tempfile.TemporaryDirectory(prefix="alook-sess-") as tmp:
            pidfile = Path(tmp) / "grandchild.pid"
            gpid = None
            try:
                t0 = time.monotonic()
                res = mod.run([sys.executable, "-c", src, str(pidfile)], Path(tmp), dict(os.environ), timeout=2)
                elapsed = time.monotonic() - t0
                self.assertTrue(res["timed_out"])
                self.assertLess(elapsed, 30, "run() waited %.1f s for a grandchild holding the pipe" % elapsed)
                gpid = int(pidfile.read_text().strip())
                self.assertTrue(_wait_gone(gpid), "grandchild survived a run() timeout")
            finally:
                _kill_if_alive(gpid)

    def _git_timeout_case(self, mod) -> None:
        with tempfile.TemporaryDirectory(prefix="git-timeout-") as tmp:
            root = Path(tmp)
            bindir = root / "bin"
            bindir.mkdir()
            pidfile = root / "git-grandchild.pid"
            write_exec(bindir / "git", '#!/bin/sh\nsleep 300 &\necho $! > "%s"\nwait\n' % pidfile)
            old_path = os.environ.get("PATH", "")
            old_timeout = mod.GIT_TIMEOUT_S
            gpid = None
            try:
                os.environ["PATH"] = str(bindir) + os.pathsep + old_path
                mod.GIT_TIMEOUT_S = 2
                t0 = time.monotonic()
                res = mod.git(root, "rev-parse", "HEAD")
                elapsed = time.monotonic() - t0
                self.assertEqual(res.returncode, 124)
                self.assertIn("git timed out after 2s", res.stderr)
                self.assertLess(elapsed, 30, "git() waited %.1f s after its timeout" % elapsed)
                gpid = int(pidfile.read_text().strip())
                self.assertTrue(_wait_gone(gpid), "grandchild of a hanging git survived the git timeout")
            finally:
                os.environ["PATH"] = old_path
                mod.GIT_TIMEOUT_S = old_timeout
                _kill_if_alive(gpid)

    def test_git_timeout_kills_git_process_group(self):
        self._git_timeout_case(load_probe())


class AlookSnapshotLinks(unittest.TestCase):
    def test_snapshot_handles_symlinks_and_broken_symlinks(self):
        mod = load_probe()
        with tempfile.TemporaryDirectory(prefix="alook-link-") as tmp:
            base = Path(tmp) / "watched"
            base.mkdir()
            (base / "real").mkdir()
            (base / "to_dir").symlink_to(base / "real")
            (base / "broken").symlink_to(base / "missing")
            snap = mod.snapshot([base], skip=[])
            self.assertEqual(snap[str(base / "real")], "dir")
            self.assertTrue(snap[str(base / "to_dir")].startswith("link:"))
            self.assertTrue(snap[str(base / "broken")].startswith("link:"))


if __name__ == "__main__":
    unittest.main()

