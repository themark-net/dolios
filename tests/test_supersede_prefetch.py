"""Host prefetch for the supersede recheck. No network: http_get is patched.

How this fails: a private or redirected fetch is saved, a 404 aborts the
other projects, or a long README is stored whole. Recover: that project is
failed or marked truncated, and a total failure leaves no tree.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import quarantine_clone as qc  # noqa: E402
import supersede_prefetch as sp  # noqa: E402

PUBLIC_IP = "140.82.112.3"


def _watch(projects: list[dict]) -> dict:
    return {"version": 1, "projects": projects}


def _project(name: str, url: str) -> dict:
    return {"name": name, "url": url}


class PrefetchTest(unittest.TestCase):
    def setUp(self) -> None:
        self._http = sp.http_get
        self._resolve = sp.resolve_host
        self._env = {
            name: os.environ.get(name)
            for name in (
                "DOLIOS_SUPERSEDE_README_CAP",
                "DOLIOS_SUPERSEDE_CHANGELOG_CAP",
                "DOLIOS_SUPERSEDE_RELEASES_CAP",
                "DOLIOS_SUPERSEDE_PAGE_CAP",
            )
        }
        def boom(url, headers, max_bytes=0):
            raise AssertionError(f"http_get was not patched: {url}")
        sp.http_get = boom
        sp.resolve_host = lambda host: [PUBLIC_IP]

    def tearDown(self) -> None:
        sp.http_get = self._http
        sp.resolve_host = self._resolve
        for name, value in self._env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def _root(self, td: Path) -> Path:
        root = td / "quarantine"
        root.mkdir()
        self.assertEqual(qc.root_refusal(root), "")
        return root

    def _run(self, root: Path, projects: list[dict], stale: str, slug: str = "supersede-recheck"):
        watch = root.parent / "watch.json"
        stale_path = root.parent / "stale.txt"
        watch.write_text(json.dumps(_watch(projects)), encoding="utf-8")
        stale_path.write_text(stale, encoding="utf-8")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = sp.main([
                "--watchlist", str(watch),
                "--stale-file", str(stale_path),
                "--root", str(root),
                "--slug", slug,
            ])
        return rc, buf.getvalue().strip(), root / slug

    def _patch(self, dispatch, resolve=None):
        calls = []

        def http_get(url, headers, max_bytes=10**9):
            calls.append(url)
            if headers.get("User-Agent") != sp.USER_AGENT:
                raise AssertionError(headers)
            if any(key.lower() == "authorization" for key in headers):
                raise AssertionError("token header")
            return dispatch(url, headers, max_bytes)

        sp.http_get = http_get
        if resolve is not None:
            sp.resolve_host = resolve
        return calls

    def _agree(self, tree: Path) -> dict:
        manifest = json.loads((tree / "MANIFEST.json").read_text(encoding="utf-8"))
        rows = []
        for line in (tree / "INDEX.md").read_text(encoding="utf-8").splitlines():
            if not line.startswith("|"):
                continue
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if not cells or cells[0] == "project" or set(cells[0]) <= {"-"}:
                continue
            rows.append(cells)
        by_name = {row[0]: row for row in rows if len(row) > 2 and row[2] != "unmatched"}
        unmatched = [row[0] for row in rows if len(row) > 2 and row[2] == "unmatched"]
        self.assertEqual(unmatched, manifest["unmatched"])
        self.assertEqual(set(by_name), {item["name"] for item in manifest["projects"]})
        for item in manifest["projects"]:
            row = by_name[item["name"]]
            self.assertEqual(row[1], item["dir"])
            self.assertEqual(row[2], item["status"])
            self.assertEqual(row[4], item["reason"])
            self.assertEqual(row[5], item["url"])
            listed = [part.strip() for part in row[3].split(",") if part.strip()]
            self.assertEqual(listed, [entry["name"] for entry in item["files"]])
            for entry in item["files"]:
                path = tree / item["dir"] / entry["name"]
                data = path.read_bytes()
                self.assertEqual(len(data), entry["bytes"])
                self.assertEqual(hashlib.sha256(data).hexdigest(), entry["sha256"])
                last = data.splitlines()[-1] if data else b""
                marked = last.startswith(b"[truncated at ") and last.endswith(b" bytes]")
                self.assertEqual(entry["truncated"], marked)
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o444)
        self.assertEqual(stat.S_IMODE(tree.stat().st_mode), 0o555)
        return manifest

    def test_github_files_are_read_only_and_a_long_readme_is_truncated(self):
        os.environ["DOLIOS_SUPERSEDE_README_CAP"] = "64"
        meta = {
            "html_url": "https://github.com/acme/widget",
            "description": "A widget",
            "pushed_at": "2026-05-12T00:00:00Z",
            "archived": False,
            "default_branch": "main",
            "stargazers_count": 7,
        }
        releases = [
            {"tag_name": "v2", "published_at": "2026-06-01T00:00:00Z", "name": "Second", "body": "shipped two"},
            {"tag_name": "v1", "published_at": "2026-01-01T00:00:00Z", "name": "First", "body": "shipped one"},
        ]

        def dispatch(url, headers, max_bytes):
            if url == "https://raw.githubusercontent.com/acme/widget/HEAD/README.md":
                return 200, {}, b"A" * 200
            if url.endswith("/CHANGELOG.md"):
                return 200, {}, b"## 2.0\nnotes\n"
            if url.endswith("/releases?per_page=5"):
                return 200, {}, json.dumps(releases).encode()
            if url == "https://api.github.com/repos/acme/widget":
                return 200, {}, json.dumps(meta).encode()
            return 404, {}, b"missing"

        self._patch(dispatch)
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            root = self._root(td)
            old = root / "supersede-recheck"
            old.mkdir()
            (old / "OLD").write_text("stale tree", encoding="utf-8")
            rc, line, tree = self._run(root, [_project("Widget", "https://github.com/acme/widget")], "Widget (9 days)\n")
            self.assertEqual(rc, 0, line)
            self.assertIn("path=", line)
            self.assertFalse((tree / "OLD").exists())
            readme = (tree / "widget" / "README.md").read_text(encoding="utf-8")
            self.assertTrue(readme.startswith("A"))
            self.assertTrue(readme.rstrip().endswith("[truncated at 64 bytes]"))
            changelog = (tree / "widget" / "CHANGELOG.md").read_text(encoding="utf-8")
            self.assertTrue(changelog.startswith("from CHANGELOG.md\n"))
            notes = (tree / "widget" / "RELEASES.md").read_text(encoding="utf-8")
            self.assertIn("tag: v2", notes)
            self.assertIn("tag: v1", notes)
            meta_text = (tree / "widget" / "META.txt").read_text(encoding="utf-8")
            self.assertIn("description: A widget", meta_text)
            self.assertIn("archived: false", meta_text)
            self.assertIn("stars: 7", meta_text)
            manifest = self._agree(tree)
            self.assertEqual(manifest["projects"][0]["status"], "ok")
            readme_row = next(item for item in manifest["projects"][0]["files"] if item["name"] == "README.md")
            self.assertTrue(readme_row["truncated"])
            self.assertIn(manifest["fetched_at"], meta_text)
            self.assertEqual(stat.S_IMODE((tree / "widget").stat().st_mode), 0o555)

    def test_one_missing_readme_does_not_drop_the_other_project(self):
        def dispatch(url, headers, max_bytes):
            if "/acme/ok/" in url and url.endswith("/README.md"):
                return 200, {}, b"hello\n"
            if url == "https://api.github.com/repos/acme/ok":
                return 200, {}, json.dumps({"description": "ok", "stargazers_count": 1, "archived": False,
                                            "pushed_at": "2026-01-01T00:00:00Z", "default_branch": "main"}).encode()
            if url.endswith("/releases?per_page=5"):
                return 200, {}, b"[]"
            return 404, {}, b"missing"

        self._patch(dispatch)
        projects = [
            _project("Missing", "https://github.com/acme/missing"),
            _project("Present", "https://github.com/acme/ok"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(Path(tmp))
            rc, line, tree = self._run(root, projects, "Missing (2 days)\nPresent (3 days)\n")
            self.assertEqual(rc, 0, line)
            self.assertFalse((tree / "missing" / "README.md").exists())
            self.assertFalse((tree / "missing" / "README.rst").exists())
            self.assertFalse((tree / "missing" / "README.txt").exists())
            self.assertTrue((tree / "present" / "README.md").is_file())
            manifest = self._agree(tree)
            by_name = {item["name"]: item for item in manifest["projects"]}
            self.assertEqual(by_name["Missing"]["status"], "failed")
            self.assertEqual(by_name["Present"]["status"], "ok")
            self.assertFalse((tree / "present" / "CHANGELOG.md").exists())

    def test_every_failure_removes_the_tree(self):
        self._patch(lambda url, headers, max_bytes: (404, {}, b"missing"))
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(Path(tmp))
            planted = root / "supersede-recheck"
            planted.mkdir()
            (planted / "OLD").write_text("x", encoding="utf-8")
            rc, line, tree = self._run(
                root, [_project("Gone", "https://github.com/acme/gone")], "Gone (4 days)\n")
            self.assertEqual(rc, 1, line)
            self.assertIn("every project failed", line)
            self.assertFalse(tree.exists())
            self.assertEqual(list(root.iterdir()), [])

    def test_bad_redirect_and_private_address_are_refused(self):
        def resolve(host):
            if host == "private.example":
                return ["10.1.2.3"]
            return [PUBLIC_IP]

        def dispatch(url, headers, max_bytes):
            if url == "https://redir.example/go":
                return 302, {"Location": "https://evil.test/pwn"}, b""
            if "evil.test" in url:
                return 200, {}, b"PWNED"
            if url == "https://hop.example/a":
                return 302, {"Location": "https://hop.example/b"}, b""
            if url == "https://hop.example/b":
                return 200, {}, b"<html><body>HOP-OK<script>steal</script></body></html>"
            return 200, {}, b"SECRET"

        calls = self._patch(dispatch, resolve)
        projects = [
            _project("Redirected", "https://redir.example/go"),
            _project("Private", "https://private.example/secret"),
            _project("Hop", "https://hop.example/a"),
        ]
        stale = "Redirected (1 days)\nPrivate (1 days)\nHop (1 days)\n"
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(Path(tmp))
            rc, line, tree = self._run(root, projects, stale)
            self.assertEqual(rc, 0, line)
            self.assertFalse(any("evil.test" in url for url in calls))
            self.assertFalse(any("private.example" in url for url in calls))
            self.assertNotIn("PWNED", _tree_text(tree))
            manifest = self._agree(tree)
            by_name = {item["name"]: item for item in manifest["projects"]}
            self.assertEqual(by_name["Redirected"]["status"], "failed")
            self.assertIn("evil.test", by_name["Redirected"]["reason"])
            self.assertEqual(by_name["Private"]["status"], "failed")
            self.assertIn("10.1.2.3", by_name["Private"]["reason"])
            self.assertEqual(by_name["Hop"]["status"], "ok")
            page = (tree / "hop" / "PAGE.txt").read_text(encoding="utf-8")
            self.assertIn("HOP-OK", page)
            self.assertNotIn("steal", page)
            self.assertIn("no changelog", page)

    def test_stale_suffix_matches_and_unmatched_names_are_reported(self):
        def dispatch(url, headers, max_bytes):
            if url.endswith("/README.md"):
                return 200, {}, b"readme\n"
            if url == "https://api.github.com/repos/Nairon-AI/flux":
                return 200, {}, json.dumps({"description": "flux", "stargazers_count": 7, "archived": False,
                                            "pushed_at": "2026-05-12T00:00:00Z", "default_branch": "main"}).encode()
            if url.endswith("/releases?per_page=5"):
                return 200, {}, b"[]"
            return 404, {}, b"no"
        self._patch(dispatch)
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(Path(tmp))
            rc, line, tree = self._run(
                root,
                [_project("Flux (Nairon-AI)", "https://github.com/Nairon-AI/flux")],
                "Flux (Nairon-AI) (32 days)\nNot A Project (4 days)\n",
            )
            self.assertEqual(rc, 0, line)
            self.assertTrue((tree / "flux-nairon-ai" / "README.md").is_file())
            manifest = self._agree(tree)
            self.assertEqual(manifest["unmatched"], ["Not A Project"])
            self.assertEqual(manifest["projects"][0]["status"], "ok")
            nowhere = root.parent / "none.txt"
            nowhere.write_text("Nobody (2 days)\n", encoding="utf-8")
            buf = io.StringIO()
            with redirect_stdout(buf):
                skip = sp.main([
                    "--watchlist", str(root.parent / "watch.json"),
                    "--stale-file", str(nowhere),
                    "--root", str(root),
                    "--slug", "supersede-recheck",
                ])
            self.assertEqual(skip, 3)
            self.assertIn("prefetch=skip reason=no stale project matched the watchlist", buf.getvalue())


def _tree_text(tree: Path) -> str:
    parts = []
    for path in tree.rglob("*"):
        if path.is_file():
            parts.append(path.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(parts)


if __name__ == "__main__":
    unittest.main()
