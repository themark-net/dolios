"""Sociable port reclaim: real loopback sockets, real processes, scripted docker.

How this fails and how we recover:
  A foreign listener on the preferred port must stay alive; the caller moves
  to the next free port. An owned orphan is stopped and the preferred port is
  reused. A pid file cannot mark an unrelated cmdline as owned. A deleted
  dolios/tmp script is an orphan; the same path passed only as an argument is
  not. A corrupt runtime-ports file falls through the discovery chain. cage_up
  writes the chosen ports, starts dns before the agent, and does not touch the
  foreign listener.
"""
from __future__ import annotations

import json
import os
import socket
import stat
import subprocess
import textwrap
import time
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
import sys

sys.path.insert(0, str(ROOT))

from dolioslib.dashboard_ports import (  # noqa: E402
    discover_cage_dashboard_port,
    is_port_free,
    reclaim_or_pick_port,
)


LISTEN = textwrap.dedent(
    """\
    import socket, sys, time
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", int(sys.argv[-1])))
    sock.listen(1)
    sys.stdout.write("ready\\n")
    sys.stdout.flush()
    time.sleep(180)
    """
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _executable(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def _quiet_docker(path: Path) -> None:
    _executable(path, "#!/bin/sh\nexit 0\n")


def _state_docker(path: Path, state_path: Path) -> None:
    _executable(path, textwrap.dedent(
        f"""\
        #!/usr/bin/env python3
        import json, sys
        from pathlib import Path
        state_path = Path({str(state_path)!r})
        args = sys.argv[1:]
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state.setdefault("log", []).append(args)
        if args[:1] == ["ps"]:
            state_path.write_text(json.dumps(state), encoding="utf-8")
            for row in state.get("containers", []):
                print(json.dumps(row))
            raise SystemExit(0)
        if args[:2] == ["rm", "-f"] and len(args) >= 3:
            target = args[2]
            state["containers"] = [
                row for row in state.get("containers", [])
                if row.get("ID") != target and row.get("Names") != target
            ]
            state.setdefault("removed", []).append(target)
            state_path.write_text(json.dumps(state), encoding="utf-8")
            print(target)
            raise SystemExit(0)
        state_path.write_text(json.dumps(state), encoding="utf-8")
        sys.stderr.write("unhandled\\n")
        raise SystemExit(2)
        """
    ))


def _container(name: str, port: int, project: str, ident: str) -> dict:
    return {
        "ID": ident,
        "Names": name,
        "Ports": f"127.0.0.1:{port}->9090/tcp",
        "Labels": f"com.docker.compose.project={project},com.docker.compose.service=proxy",
    }


class PortReclaimTest(unittest.TestCase):
    def setUp(self) -> None:
        self.procs: list[subprocess.Popen[str]] = []
        self.addCleanup(self._stop_all)

    def _stop_all(self) -> None:
        for proc in self.procs:
            if proc.poll() is None:
                proc.kill()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)
            for stream in (proc.stdout, proc.stderr):
                if stream is not None and not stream.closed:
                    stream.close()

    def _spawn(self, port: int, *tokens: str, script: Path | None = None) -> subprocess.Popen[str]:
        if script is None:
            argv = [sys.executable, "-c", LISTEN, *tokens, str(port)]
        else:
            argv = [sys.executable, str(script), *tokens, str(port)]
        proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.procs.append(proc)
        assert proc.stdout is not None
        line = proc.stdout.readline()
        if not line.startswith("ready"):
            err = proc.stderr.read() if proc.stderr is not None else ""
            self.fail(f"listener failed to bind {port}: {line!r} {err}")
        return proc

    def _docker(self, directory: Path) -> tuple[Path, Path]:
        state = directory / "docker-state.json"
        state.write_text(json.dumps({"containers": [], "log": [], "removed": []}), encoding="utf-8")
        binary = directory / "docker"
        _state_docker(binary, state)
        return binary, state

    def _pick(self, port: int, docker: Path, **kwargs):
        return reclaim_or_pick_port("127.0.0.1", port, docker_bin=str(docker), **kwargs)

    def test_foreign_listener_stays_up_and_port_falls_forward(self) -> None:
        """A listener we do not own stays up. A full span yields an ephemeral port."""
        with self.subTest("next free port"):
            port = _free_port()
            proc = self._spawn(port, "foreign-hold")
            with tempfile_dir() as directory:
                docker, _state = self._docker(directory)
                pick = self._pick(port, docker)
            self.assertNotEqual(pick.port, port)
            self.assertIn(port, pick.skipped_foreign)
            self.assertTrue(is_port_free("127.0.0.1", pick.port))
            self.assertIsNone(proc.poll())
            with socket.create_connection(("127.0.0.1", port), timeout=2):
                pass

        with self.subTest("span exhausted"):
            port = _free_port()
            proc = self._spawn(port, "foreign-hold")
            with tempfile_dir() as directory:
                docker, _state = self._docker(directory)
                pick = self._pick(port, docker, fallback_span=0)
            self.assertEqual(pick.port, 0)
            self.assertIn(port, pick.skipped_foreign)
            self.assertIsNone(proc.poll())

        with self.subTest("pid file cannot adopt a foreign cmdline"):
            port = _free_port()
            proc = self._spawn(port, "foreign-hold")
            with tempfile_dir() as directory:
                docker, _state = self._docker(directory)
                pid_file = directory / "board.pid"
                pid_file.write_text(f"{proc.pid}\n", encoding="utf-8")
                pick = self._pick(
                    port, docker, pid_file=pid_file, service_markers=("dolios-board.py",),
                )
            self.assertNotEqual(pick.port, port)
            self.assertIsNone(proc.poll())

        with self.subTest("owned container does not excuse a foreign process"):
            port = _free_port()
            proc = self._spawn(port, "foreign-hold")
            with tempfile_dir() as directory:
                docker, state_path = self._docker(directory)
                state = {
                    "containers": [_container("agent-cage-proxy", port, "agent-cage", "owned1")],
                    "log": [],
                    "removed": [],
                }
                state_path.write_text(json.dumps(state), encoding="utf-8")
                pick = self._pick(port, docker)
                after = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertNotEqual(pick.port, port)
            self.assertIsNone(proc.poll())
            self.assertEqual(after.get("removed", []), [])
            self.assertEqual(after["containers"][0]["Names"], "agent-cage-proxy")

        with self.subTest("dual-stack wildcard is busy"):
            try:
                sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
                sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
                sock.bind(("::", 0))
                sock.listen(1)
            except OSError:
                self.skipTest("IPv6 wildcard bind is not available")
            port = int(sock.getsockname()[1])
            try:
                self.assertFalse(is_port_free("127.0.0.1", port))
            finally:
                sock.close()
            self.assertTrue(is_port_free("127.0.0.1", port))

    def test_owned_orphan_is_stopped_and_preferred_port_is_reused(self) -> None:
        """Orphans we can prove we own are stopped. Lookalikes are not."""
        with self.subTest("dolios test orphan"):
            port = _free_port()
            proc = self._spawn(port, f"dolios-tests-{uuid.uuid4().hex}")
            with tempfile_dir() as directory:
                docker, _state = self._docker(directory)
                pick = self._pick(port, docker)
            self.assertEqual(pick.port, port)
            self.assertTrue(pick.reclaimed)
            self.assertEqual(proc.wait(timeout=3), -15)  # SIGTERM
            self.assertTrue(is_port_free("127.0.0.1", port))

        with self.subTest("clean_orphans off leaves the orphan running"):
            port = _free_port()
            proc = self._spawn(port, f"dolios-tests-{uuid.uuid4().hex}")
            with tempfile_dir() as directory:
                docker, _state = self._docker(directory)
                pick = self._pick(port, docker, clean_orphans=False)
            self.assertNotEqual(pick.port, port)
            self.assertIsNone(proc.poll())

        with self.subTest("custom marker needs the pid file"):
            port = _free_port()
            proc = self._spawn(port, "custom-hold-token")
            with tempfile_dir() as directory:
                docker, _state = self._docker(directory)
                pid_file = directory / "board.pid"
                left_alone = self._pick(port, docker, service_markers=("custom-hold-token",))
                self.assertNotEqual(left_alone.port, port)
                self.assertIsNone(proc.poll())
                pid_file.write_text(f"{proc.pid}\n", encoding="utf-8")
                pick = self._pick(
                    port, docker, pid_file=pid_file, service_markers=("custom-hold-token",),
                )
            self.assertEqual(pick.port, port)
            self.assertEqual(proc.wait(timeout=3), -15)

        with self.subTest("deleted dolios tmp script is reclaimed"):
            port = _free_port()
            with tempfile_dir() as directory:
                script = directory / "dolios" / "tmp" / "gone" / "hold.py"
                script.parent.mkdir(parents=True)
                script.write_text(LISTEN, encoding="utf-8")
                proc = self._spawn(port, script=script)
                script.unlink()
                docker, _state = self._docker(directory)
                pick = self._pick(port, docker)
            self.assertEqual(pick.port, port)
            self.assertEqual(proc.wait(timeout=3), -15)

        with self.subTest("deleted path as an argument is not owned"):
            port = _free_port()
            missing = f"/tmp/dolios-port-test-{uuid.uuid4().hex}/dolios/tmp/missing.py"
            proc = self._spawn(port, "foreign-hold", missing)
            with tempfile_dir() as directory:
                docker, _state = self._docker(directory)
                pick = self._pick(port, docker)
            self.assertNotEqual(pick.port, port)
            self.assertIsNone(proc.poll())

        with self.subTest("stale owned container is removed"):
            port = _free_port()
            proc = self._spawn(port, f"dolios-tests-{uuid.uuid4().hex}")
            with tempfile_dir() as directory:
                docker, state_path = self._docker(directory)
                state_path.write_text(json.dumps({
                    "containers": [_container("agent-cage-proxy", port, "agent-cage", "stale1")],
                    "log": [],
                    "removed": [],
                }), encoding="utf-8")
                pick = self._pick(port, docker)
                after = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(pick.port, port)
            self.assertEqual(proc.wait(timeout=3), -15)
            self.assertEqual(after.get("containers"), [])
            self.assertIn("stale1", after.get("removed", []))

    def test_restart_cycles_do_not_leak_children(self) -> None:
        """Three crash-and-start cycles reclaim the orphan and leave no child."""
        token = f"dolios-tests-{uuid.uuid4().hex}"
        port = _free_port()
        with tempfile_dir() as directory:
            docker, _state = self._docker(directory)
            for _cycle in range(3):
                proc = self._spawn(port, token)
                pick = self._pick(port, docker)
                self.assertEqual(pick.port, port)
                self.assertEqual(proc.wait(timeout=3), -15)
                self.assertTrue(is_port_free("127.0.0.1", port))
        leaked = _pids_with(token)
        self.assertEqual(leaked, [])

    def test_corrupt_state_recovers_and_discovery_keeps_precedence(self) -> None:
        """A bad runtime file is skipped. A live proxy publish beats the file."""
        with tempfile_dir() as directory:
            docker = directory / "docker"
            _executable(docker, "#!/bin/sh\nexit 1\n")
            env = {"AGENTCAGE_DIR": str(directory), "PATH": "/usr/bin:/bin"}
            self.assertEqual(
                _discover(directory, docker, env),
                9090,
            )
            (directory / "runtime-ports.json").write_text("{", encoding="utf-8")
            (directory / ".env").write_text(
                "# keep\nDASHBOARD_PORT=19092\nUNRELATED=1\n",
                encoding="utf-8",
            )
            self.assertEqual(_discover(directory, docker, env), 19092)

            (directory / "runtime-ports.json").write_text(
                json.dumps({"dashboard_port": 19093}) + "\n",
                encoding="utf-8",
            )
            self.assertEqual(_discover(directory, docker, env), 19093)

            (directory / "runtime-ports.json").write_text(
                json.dumps({"dashboard_port": "nope"}) + "\n",
                encoding="utf-8",
            )
            self.assertEqual(_discover(directory, docker, env), 19092)

            _executable(docker, textwrap.dedent(
                """\
                #!/usr/bin/env python3
                import json, sys
                fmt = sys.argv[sys.argv.index("--format") + 1] if "--format" in sys.argv else ""
                if "Ports" in fmt:
                    print(json.dumps({"9090/tcp": [{"HostIp": "127.0.0.1", "HostPort": "19094"}]}))
                    raise SystemExit(0)
                sys.stderr.write("no\\n")
                raise SystemExit(1)
                """
            ))
            (directory / "runtime-ports.json").write_text(
                json.dumps({"dashboard_port": 19093}) + "\n",
                encoding="utf-8",
            )
            self.assertEqual(_discover(directory, docker, env), 19094)

            _executable(docker, "#!/bin/sh\nexit 1\n")
            (directory / "runtime-ports.json").write_text(
                json.dumps({"dashboard_port": "nope"}) + "\n",
                encoding="utf-8",
            )
            (directory / ".env").write_text("# keep\nUNRELATED=1\n", encoding="utf-8")
            env_with_port = dict(env)
            env_with_port["DASHBOARD_PORT"] = "19095"
            self.assertEqual(_discover(directory, docker, env_with_port), 19095)

    def test_cage_up_routes_around_a_foreign_listener(self) -> None:
        """cage_up writes state, starts dns before the agent, and leaves the listener."""
        with tempfile_dir() as directory:
            agentcage = directory / "cage"
            compose = agentcage / "docker"
            compose.mkdir(parents=True)
            for name in (
                "docker-compose.yaml",
                "docker-compose.mcp.yaml",
                "docker-compose.override.yaml",
                "docker-compose.local-ollama.yaml",
            ):
                (compose / name).write_text(f"# {name}\n", encoding="utf-8")
            (agentcage / ".env").write_text(
                "# keep this comment\nPOLICY=old-policy\nDEPLOY_PROFILE=local-only\n"
                "UNRELATED=leave-me\nDASHBOARD_PORT=1\n",
                encoding="utf-8",
            )
            log = directory / "docker-log.jsonl"
            docker = directory / "docker"
            _executable(docker, textwrap.dedent(
                f"""\
                #!/usr/bin/env python3
                import json, sys
                from pathlib import Path
                args = sys.argv[1:]
                Path({str(log)!r}).open("a", encoding="utf-8").write(json.dumps(args) + "\\n")
                if args[:1] == ["ps"]:
                    raise SystemExit(0)
                if args[:1] == ["compose"] and "config" in args and "--services" in args:
                    print("dns")
                    print("proxy")
                    print("agent")
                    print("mcp-host")
                    raise SystemExit(0)
                if args[:1] == ["compose"] and "up" in args:
                    raise SystemExit(0)
                sys.stderr.write("unhandled\\n")
                raise SystemExit(2)
                """
            ))
            block = _separated_ports()
            foreign_port, web_port, proxy_port = block
            foreign = self._spawn(foreign_port, "foreign-hold")
            env = os.environ.copy()
            env.update({
                "AGENTCAGE_DIR": str(agentcage),
                "DOLIOS_DOCKER_BIN": str(docker),
                "DASHBOARD_PORT": str(foreign_port),
                "WEB_UI_PORT": str(web_port),
                "PROXY_PORT": str(proxy_port),
            })
            proc = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "cage_up.py"),
                 "--agentcage-dir", str(agentcage),
                 "--policy", "coding-agent-grok", "--json"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr[-2000:] + proc.stdout[-2000:])
            report = json.loads(proc.stdout)
            self.assertNotEqual(report["dashboard_port"], foreign_port)
            self.assertEqual(report["web_ui_port"], web_port)
            self.assertEqual(report["proxy_port"], proxy_port)
            self.assertIn(foreign_port, report["skipped_foreign"]["dashboard"])
            self.assertEqual(report["compose_files"], [
                "docker-compose.yaml",
                "docker-compose.mcp.yaml",
                "docker-compose.override.yaml",
                "docker-compose.local-ollama.yaml",
            ])
            ups = [cmd for cmd in report["commands"] if "up" in cmd]
            self.assertEqual(ups[0][-1], "dns")
            self.assertEqual(ups[1][-1], "proxy")
            self.assertIn("agent", ups[2])
            self.assertNotIn("dns", ups[2])
            executed = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
            executed_ups = [args for args in executed if args[:1] == ["compose"] and "up" in args]
            dns_at = next(i for i, args in enumerate(executed_ups) if "dns" in args)
            agent_at = next(i for i, args in enumerate(executed_ups) if "agent" in args)
            self.assertLess(dns_at, agent_at)
            self.assertTrue(all(not ("dns" in args and "agent" in args) for args in executed_ups))
            state = json.loads((agentcage / "runtime-ports.json").read_text(encoding="utf-8"))
            self.assertEqual(state["dashboard_port"], report["dashboard_port"])
            env_text = (agentcage / ".env").read_text(encoding="utf-8")
            self.assertIn("# keep this comment", env_text)
            self.assertIn("POLICY=coding-agent-grok", env_text)
            self.assertIn("DEPLOY_PROFILE=local-only", env_text)
            self.assertIn("UNRELATED=leave-me", env_text)
            self.assertIn(f"DASHBOARD_PORT={report['dashboard_port']}", env_text)
            self.assertNotIn("DASHBOARD_PORT=1\n", env_text)
            self.assertIsNone(foreign.poll())
            with socket.create_connection(("127.0.0.1", foreign_port), timeout=2):
                pass

            before = log.read_text(encoding="utf-8").count("\n")
            no_mcp = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "cage_up.py"),
                 "--agentcage-dir", str(agentcage), "--no-mcp", "--json"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(no_mcp.returncode, 0, no_mcp.stderr[-1500:])
            second = json.loads(no_mcp.stdout)
            self.assertNotIn("docker-compose.mcp.yaml", second["compose_files"])
            self.assertIn("docker-compose.yaml", second["compose_files"])
            self.assertIsNone(foreign.poll())
            self.assertGreater(log.read_text(encoding="utf-8").count("\n"), before)

            dry_dir = directory / "dry"
            dry_compose = dry_dir / "docker"
            dry_compose.mkdir(parents=True)
            (dry_compose / "docker-compose.yaml").write_text("# base\n", encoding="utf-8")
            dry_env = dict(env)
            dry_env["AGENTCAGE_DIR"] = str(dry_dir)
            dry_env.pop("DASHBOARD_PORT", None)
            dry_env.pop("WEB_UI_PORT", None)
            dry_env.pop("PROXY_PORT", None)
            dry = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "cage_up.py"),
                 "--agentcage-dir", str(dry_dir), "--dry-run", "--json"],
                cwd=ROOT,
                env=dry_env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(dry.returncode, 0, dry.stderr[-1500:])
            self.assertFalse((dry_dir / "runtime-ports.json").exists())
            self.assertFalse((dry_dir / ".env").exists())
            self.assertTrue(json.loads(dry.stdout)["dry_run"])

    def test_cage_health_reports_the_discovered_port(self) -> None:
        """The new flags follow discovery. The default health line stays ok."""
        with tempfile_dir() as directory:
            (directory / "runtime-ports.json").write_text(
                json.dumps({"dashboard_port": 19100}) + "\n",
                encoding="utf-8",
            )
            docker = directory / "docker"
            _executable(docker, textwrap.dedent(
                """\
                #!/usr/bin/env python3
                import json, sys
                args = sys.argv[1:]
                if args[:1] == ["inspect"] and any("Ports" in part for part in args):
                    print(json.dumps({"9090/tcp": [{"HostIp": "127.0.0.1", "HostPort": "19111"}]}))
                    raise SystemExit(0)
                sys.stderr.write("No such object\\n")
                raise SystemExit(1)
                """
            ))
            env = os.environ.copy()
            env["AGENTCAGE_DIR"] = str(directory)
            env["DOLIOS_DOCKER_BIN"] = str(docker)
            env.pop("DASHBOARD_PORT", None)
            port = _health(["--dashboard-port"], env)
            url = _health(["--dashboard-url"], env)
            self.assertEqual(port.stdout, "19111\n")
            self.assertEqual(url.stdout, "http://127.0.0.1:19111\n")
            self.assertNotIn("9090", port.stdout)

            _executable(docker, "#!/bin/sh\nexit 1\n")
            fallback = _health(["--dashboard-port"], env)
            self.assertEqual(fallback.stdout, "19100\n")

            healthy = directory / "healthy-docker"
            _executable(healthy, textwrap.dedent(
                """\
                #!/usr/bin/env python3
                import json, sys
                args = sys.argv[1:]
                if args[:1] == ["inspect"] and any("Status" in part for part in args):
                    print("running")
                    raise SystemExit(0)
                if args[:1] == ["inspect"] and any("Networks" in part for part in args):
                    print(json.dumps({"agent-cage_external": {"Name": "agent-cage_external"}}))
                    raise SystemExit(0)
                if args[:1] == ["exec"]:
                    raise SystemExit(0)
                sys.stderr.write("unhandled\\n")
                raise SystemExit(2)
                """
            ))
            env["DOLIOS_DOCKER_BIN"] = str(healthy)
            report = _health([], env)
            self.assertEqual(report.returncode, 0, report.stdout + report.stderr)
            self.assertEqual(report.stdout, "ok\n")

    def test_board_writes_port_state_and_shell_url_follows_it(self) -> None:
        """The board routes around a foreign bind and drops its state on SIGTERM."""
        with tempfile_dir() as directory:
            port = _free_port()
            foreign = self._spawn(port, "foreign-hold")
            docker = directory / "docker"
            _quiet_docker(docker)
            state = directory / "state"
            state.mkdir()
            env = os.environ.copy()
            env.update({
                "DOLIOS_STATE_DIR": str(state),
                "DOLIOS_BOARD_HOST": "127.0.0.1",
                "DOLIOS_BOARD_PORT": str(port),
                "DOLIOS_DOCKER_BIN": str(docker),
            })
            proc = subprocess.Popen(
                [sys.executable, str(ROOT / "scripts" / "dolios-board.py")],
                cwd=ROOT,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            self.procs.append(proc)
            recorded = _wait_json(state / "board-port.json", proc)
            self.assertNotEqual(recorded["port"], port)
            self.assertTrue((state / "board.pid").is_file())
            self.assertIsNone(foreign.poll())
            url = _board_url(state)
            self.assertEqual(url, f"http://127.0.0.1:{recorded['port']}")
            explicit = _board_url(state, "9999")
            self.assertEqual(explicit, "http://127.0.0.1:9999")
            proc.send_signal(15)
            self.assertEqual(proc.wait(timeout=5), 0)
            self.assertFalse((state / "board.pid").exists())
            self.assertFalse((state / "board-port.json").exists())
            self.assertIsNone(foreign.poll())
            self.assertEqual(_board_url(state), "http://127.0.0.1:8765")


class tempfile_dir:
    def __enter__(self) -> Path:
        import tempfile
        self._cm = tempfile.TemporaryDirectory()
        return Path(self._cm.__enter__())

    def __exit__(self, *exc) -> None:
        self._cm.__exit__(*exc)


def _discover(directory: Path, docker: Path, env: dict[str, str]) -> int:
    saved = os.environ.copy()
    try:
        os.environ.clear()
        os.environ.update(env)
        return discover_cage_dashboard_port(directory, str(docker))
    finally:
        os.environ.clear()
        os.environ.update(saved)


def _separated_ports() -> tuple[int, int, int]:
    for _attempt in range(40):
        base = _free_port()
        if base + 400 > 65535:
            continue
        wanted = (base, base + 200, base + 400)
        socks = []
        try:
            for number in wanted:
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.bind(("127.0.0.1", number))
                socks.append(sock)
            return wanted
        except OSError:
            continue
        finally:
            for sock in socks:
                sock.close()
    raise AssertionError("could not reserve three separated ports")


def _pids_with(token: str) -> list[int]:
    found = []
    proc_root = Path("/proc")
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        if token.encode() in raw:
            found.append(int(entry.name))
    return found


def _health(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "cage_health.py"), *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )


def _wait_json(path: Path, proc: subprocess.Popen[str]) -> dict:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                time.sleep(0.05)
                continue
            if isinstance(data, dict) and isinstance(data.get("port"), int):
                return data
        if proc.poll() is not None:
            err = proc.stderr.read() if proc.stderr is not None else ""
            out = proc.stdout.read() if proc.stdout is not None else ""
            raise AssertionError(f"board exited {proc.returncode}\n{out}\n{err}")
        time.sleep(0.05)
    err = ""
    if proc.stderr is not None:
        try:
            err = proc.stderr.read()
        except Exception:
            err = ""
    raise AssertionError(f"board did not write {path.name}\n{err}")


def _board_url(state: Path, explicit: str | None = None) -> str:
    shell = ROOT / "scripts" / "dolios"
    preamble = f'export DOLIOS_BOARD_PORT={explicit}\n' if explicit is not None else "unset DOLIOS_BOARD_PORT\n"
    script = preamble + textwrap.dedent(
        f"""\
        set -euo pipefail
        STATE_DIR={_shell_quote(str(state))}
        eval "$(awk '/^board_url\\(\\)/{{p=1}} p{{print}} p && /^}}$/{{exit}}' {_shell_quote(str(shell))})"
        board_url
        """
    )
    proc = subprocess.run(
        ["bash", "-c", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(proc.stderr or proc.stdout)
    return proc.stdout.strip()


def _shell_quote(text: str) -> str:
    return "'" + text.replace("'", "'\\''") + "'"


if __name__ == "__main__":
    unittest.main()
