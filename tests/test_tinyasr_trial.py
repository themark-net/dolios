"""Offline checks for the tinyasr keyless trial artifacts.

No upstream checkout, Rust toolchain, or audio clip is needed. The artifact
tests read the committed results, verdict, harness, and stage card. The probe
tests run eval/evals/tinyasr/probe.py as a subprocess: the exit-2 tests use a
missing checkout, a throwaway git checkout, or a missing or altered --wav
clip, and the exit-code tests for a passing or failing check link the real
harness.c against a small stub C library whose transcript is chosen by an
environment variable, with "git rev-parse" answered by a stub git on PATH.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "eval" / "evals" / "tinyasr"
PROBE = EVAL / "probe.py"
CARD = ROOT / "data" / "stages" / "tinyasr.json"
PIN = "39021c5372df3d311c9968583c60331e03ab097b"
CLIP_SHA256 = "13f2ca57b38d7feda51a0e623612cefffe67238c69b1fbd49fef6ee7e0209ec0"
REFERENCE = "And so my fellow Americans. Ask not what your country can do for you. Ask what you can do for your country."

SECRET_PATTERNS = [
    re.compile(r"/home/"),
    re.compile(r"(?i)\b(api[_-]?key|secret|token|password)\s*[:=]\s*['\"]?[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\b(sk|ghp|gho|xox[abp])[-_][A-Za-z0-9]{16,}"),
    re.compile(r"BEGIN [A-Z ]*PRIVATE KEY"),
]


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


class TinyasrTrialArtifacts(unittest.TestCase):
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
        self.assertEqual(self.results["package_version"], "0.1.0")
        self.assertEqual(self.results["license"], "GPL-3.0")
        self.assertEqual(self.results["direct_dependency_names"], [])

    def test_card_promoted_to_i1_by_rules(self):
        self.assertEqual(self.card["integration_stage"], "I1")
        history = self.card.get("promotion_history", [])
        moves = [h for h in history if h.get("kind") == "stage" and h.get("from") == "I0" and h.get("to") == "I1"]
        self.assertEqual(len(moves), 1)
        self.assertEqual(moves[0]["result"], "promote")
        self.assertEqual(moves[0]["by"], "rules")
        self.assertEqual(moves[0]["verdict"], "eval/evals/tinyasr/VERDICT.json")
        self.assertNotIn("tier_ceiling", self.card)
        self.assertNotIn("Catalog-only at I0", self.card["uses"])
        self.assertTrue(self.card["next_gate"].startswith("I1 staged evaluation recorded."))

    def test_verdict_required_fields_and_exact_gates(self):
        schema = load(ROOT / "docs" / "ops" / "VERDICT.schema.json")
        for key in schema["required"]:
            self.assertIn(key, self.verdict)
        self.assertEqual(self.verdict["value_gate"], "pass")
        self.assertEqual(self.verdict["modularity_gate"], "fail")
        self.assertEqual(self.verdict["modularity_legs"]["bounded_surface"], "fail")
        self.assertEqual(self.verdict["modularity_legs"]["local_code_needed"], "pass")
        self.assertEqual(self.verdict["proposed_stage"], "I1")
        self.assertEqual(self.verdict["metric"], "stt_trial_checks")
        self.assertEqual(self.verdict["value"], self.results["checks_passed"])
        self.assertEqual(self.verdict["threshold"], self.results["checks_total"])
        legs = self.verdict["value_criteria"]
        met = [legs[k]["met"] for k in ("gap_fill", "operator_leverage", "evidence", "blast_radius")]
        self.assertEqual(sum(1 for m in met if m), self.verdict["value_legs_passed"])
        self.assertGreaterEqual(self.verdict["value_legs_passed"], 3)

    def test_check_counts_agree(self):
        checks = self.results["checks"]
        self.assertEqual(self.results["checks_total"], len(checks))
        self.assertEqual(self.results["checks_passed"], sum(1 for v in checks.values() if v))
        self.assertEqual(self.results["checks_passed"], self.results["checks_total"])
        self.assertEqual(self.verdict["measured"]["checks"], checks)

    def test_real_speech_transcript_exact(self):
        first = self.results["file_beam4"]["first"]
        self.assertEqual(first["exit_code"], 0)
        self.assertEqual(first["text"], REFERENCE)
        self.assertEqual(first["word_errors"], 0)
        self.assertEqual(self.results["file_beam4"]["second"]["words"], first["words"])
        self.assertEqual(self.results["stream_beam4"]["text"], REFERENCE)
        self.assertEqual(self.results["silence"]["words"], [])
        self.assertEqual(self.results["unsupported_language_de"]["exit_code"], 5)
        self.assertEqual(self.results["truncated_model"]["exit_code"], 3)

    def test_clip_recorded_by_hash_and_not_stored(self):
        clip = self.results["clip"]
        self.assertEqual(clip["sha256"], CLIP_SHA256)
        self.assertEqual(clip["expected_sha256"], CLIP_SHA256)
        self.assertEqual(clip["source_url"], "https://github.com/openai/whisper/blob/main/tests/jfk.flac")
        self.assertEqual((clip["sample_rate"], clip["channels"], clip["sample_width"]), (16000, 1, 2))
        self.assertIn("--wav", PROBE.read_text(encoding="utf-8"))

    def test_footprint_recorded_against_copy_bar(self):
        fp = self.results["install_footprint"]
        runtime = fp["static_library_bytes"] + fp["english_pack_gz_bytes"] + fp["silero_vad_gz_bytes"]
        self.assertEqual(fp["runtime_library_plus_english_models_bytes"], runtime)
        self.assertEqual(fp["i2_copy_bar_bytes"], 50 * 1000 * 1000)
        self.assertEqual(fp["runtime_over_i2_copy_bar"], runtime > fp["i2_copy_bar_bytes"])
        self.assertTrue(fp["runtime_over_i2_copy_bar"])
        self.assertEqual(fp["direct_dependencies"], 0)
        self.assertEqual(self.verdict["measured"]["install_footprint"], fp)

    def test_api_run_left_watched_paths_unchanged(self):
        self.assertEqual(self.results["filesystem"]["changed"], [])

    def test_no_private_paths_secrets_or_binary_files(self):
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
                self.assertNotIn(path.suffix.lower(), ("." + "hex", ".b64", ".base64", ".wav", ".flac"),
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
            for pat in SECRET_PATTERNS:
                self.assertIsNone(pat.search(text), "%s matches %s" % (path.name, pat.pattern))
        self.assertGreaterEqual(scanned, 5)
        tracked = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-s", "eval/evals/tinyasr"],
                                 capture_output=True, text=True).stdout.split("\n")
        for line in tracked:
            if line.strip():
                self.assertFalse(line.split()[0] == "120000", line)


STUB_LIB = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static char buf[4096];
static int served;
static const char *mode(void) { const char *m = getenv("TINYASR_STUB_MODE"); return m ? m : "good"; }
uint32_t tinyasr_version(void) { return 10; }
void *tinyasr_load_file(const char *a, const char *v, char *err, size_t n) {
  FILE *f = fopen(a, "rb"); if (!f) return NULL;
  char h[4] = {0}; size_t got = fread(h, 1, 4, f); fseek(f, 0, SEEK_END); long len = ftell(f); fclose(f);
  if (got < 4 || memcmp(h, "TZF7", 4) || len < 2000) { snprintf(err, n, "model file: truncated"); return NULL; }
  return (void *)1;
}
uint32_t tinyasr_lang_count(void *m) { return 4; }
const char *tinyasr_lang(void *m, uint32_t i) { const char *l[] = {"en", "es", "it", "pt"}; return l[i % 4]; }
void tinyasr_free(void *m) {}
void *tinyasr_file_new(void *m, const char *lang, uint32_t beam, char *err, size_t n) {
  if (!lang || strcmp(lang, "en")) { snprintf(err, n, "this model does not have the language given"); return NULL; }
  served = 0; return (void *)2;
}
static int silent_input;
void tinyasr_file_push(void *f, const float *p, size_t n) {
  silent_input = 1;
  for (size_t i = 0; i < n; i++) if (p[i] != 0.0f) { silent_input = 0; break; }
}
void tinyasr_file_finish(void *f) {}
const char *tinyasr_file_lang(void *f) { return "en"; }
void tinyasr_file_free(void *f) {}
const char *tinyasr_file_next(void *f) {
  if (served++ || silent_input) return NULL;
  if (!strcmp(mode(), "silent_all")) return NULL;
  if (!strcmp(mode(), "wrong"))
    return "[{\"text\":\"And\",\"start\":0.4,\"end\":0.5},{\"text\":\"so\",\"start\":0.7,\"end\":0.8}]";
  return "[{\"text\":\"And\",\"start\":0.44,\"end\":0.48},{\"text\":\"so\",\"start\":0.76,\"end\":0.80},"
         "{\"text\":\"my\",\"start\":1.08,\"end\":1.12},{\"text\":\"fellow\",\"start\":1.28,\"end\":1.44},"
         "{\"text\":\"Americans.\",\"start\":1.64,\"end\":2.20},{\"text\":\"Ask\",\"start\":3.56,\"end\":3.80},"
         "{\"text\":\"not\",\"start\":4.12,\"end\":4.16},{\"text\":\"what\",\"start\":5.32,\"end\":5.36},"
         "{\"text\":\"your\",\"start\":5.76,\"end\":5.80},{\"text\":\"country\",\"start\":6.08,\"end\":6.32},"
         "{\"text\":\"can\",\"start\":6.52,\"end\":6.56},{\"text\":\"do\",\"start\":6.80,\"end\":6.84},"
         "{\"text\":\"for\",\"start\":7.08,\"end\":7.12},{\"text\":\"you.\",\"start\":7.48,\"end\":7.52},"
         "{\"text\":\"Ask\",\"start\":8.36,\"end\":8.56},{\"text\":\"what\",\"start\":8.72,\"end\":8.76},"
         "{\"text\":\"you\",\"start\":9.00,\"end\":9.04},{\"text\":\"can\",\"start\":9.24,\"end\":9.28},"
         "{\"text\":\"do\",\"start\":9.44,\"end\":9.48},{\"text\":\"for\",\"start\":9.64,\"end\":9.68},"
         "{\"text\":\"your\",\"start\":9.84,\"end\":9.88},{\"text\":\"country.\",\"start\":10.04,\"end\":10.52}]";
}
void *tinyasr_session_new(void *m, const char *lang, void *clock, uint32_t beam, int low, char *err, size_t n) { return (void *)3; }
const char *tinyasr_session_push(void *s, const float *p, size_t n) { return "[]"; }
const char *tinyasr_session_finish(void *s) {
  snprintf(buf, sizeof buf, "[{\"type\":\"commit\",\"words\":%s}]", tinyasr_file_next((void *)2) ? "[]" : "[]");
  served = 0;
  const char *w = tinyasr_file_next((void *)2);
  served = 0;
  snprintf(buf, sizeof buf, "[{\"type\":\"commit\",\"words\":%s}]", w ? w : "[]");
  return buf;
}
const char *tinyasr_session_lang(void *s) { return "en"; }
void tinyasr_session_free(void *s) {}
"""

GIT_STUB = """#!/bin/sh
for a in "$@"; do
  if [ "$a" = "rev-parse" ]; then echo "%s"; exit 0; fi
done
exit 0
""" % PIN


def make_wav(path: Path) -> None:
    import wave
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * 1600)


class TinyasrProbeExits(unittest.TestCase):
    def run_probe(self, root: Path, *args: str, env_extra: dict | None = None):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", HOME=str(root / "h"))
        env.update(env_extra or {})
        return subprocess.run([sys.executable, str(PROBE), *args, "--out", str(root / "out.json")],
                              capture_output=True, text=True, env=env, timeout=120, cwd=str(root))

    def test_missing_upstream_exits_2_without_output(self):
        with tempfile.TemporaryDirectory(prefix="ta-") as tmp:
            root = Path(tmp)
            proc = self.run_probe(root, "--upstream", str(root / "missing"), "--lib", str(root / "lib.a"),
                                  "--wav", str(root / "clip.wav"))
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("upstream checkout missing", proc.stderr)
            self.assertFalse((root / "out.json").exists())

    def test_mismatched_pin_exits_2_without_output(self):
        with tempfile.TemporaryDirectory(prefix="ta-") as tmp:
            root = Path(tmp)
            up = root / "up"
            (up / "include").mkdir(parents=True)
            (up / "Cargo.toml").write_text("[package]\nname = \"tinyasr\"\n", encoding="utf-8")
            (up / "include" / "tinyasr.h").write_text("/* stub */\n", encoding="utf-8")
            genv = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
                        GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
            subprocess.run(["git", "init", "-q", str(up)], check=True, env=genv)
            subprocess.run(["git", "-C", str(up), "add", "."], check=True, env=genv)
            subprocess.run(["git", "-C", str(up), "commit", "-q", "-m", "x"], check=True, env=genv)
            head = subprocess.run(["git", "-C", str(up), "rev-parse", "HEAD"], check=True,
                                  capture_output=True, text=True, env=genv).stdout.strip()
            self.assertNotEqual(head, PIN)
            (root / "out.json").write_text("sentinel\n", encoding="utf-8")
            proc = self.run_probe(root, "--upstream", str(up), "--lib", str(root / "lib.a"),
                                  "--wav", str(root / "clip.wav"))
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("upstream HEAD %s is not the pin %s" % (head, PIN), proc.stderr)
            self.assertEqual((root / "out.json").read_text(encoding="utf-8"), "sentinel\n")

    def test_missing_or_wrong_hash_wav_exits_2_without_output(self):
        with tempfile.TemporaryDirectory(prefix="ta-") as tmp:
            root = Path(tmp)
            up, lib, env = self.stub_setup(root)
            proc = self.run_probe(root, "--upstream", str(up), "--lib", str(lib), "--wav", str(root / "missing.wav"),
                                  env_extra=env)
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("wav clip missing", proc.stderr)
            self.assertFalse((root / "out.json").exists())
            bad = root / "bad.wav"
            make_wav(bad)
            self.assertNotEqual(hashlib.sha256(bad.read_bytes()).hexdigest(), CLIP_SHA256)
            proc = self.run_probe(root, "--upstream", str(up), "--lib", str(lib), "--wav", str(bad), env_extra=env)
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("is not " + CLIP_SHA256, proc.stderr)
            self.assertFalse((root / "out.json").exists())

    def stub_setup(self, root: Path) -> tuple[Path, Path, dict]:
        up = root / "up"
        (up / "include").mkdir(parents=True)
        (up / "models").mkdir()
        shutil.copy(EVAL / "harness.c", root / "harness.c")
        (up / "Cargo.toml").write_text(
            '[package]\nname = "tinyasr"\nversion = "0.1.0"\nedition = "2024"\nlicense = "GPL-3.0-or-later"\n\n[dependencies]\n',
            encoding="utf-8")
        (up / "LICENSE").write_text("GNU GENERAL PUBLIC LICENSE\nVersion 3, 29 June 2007\n", encoding="utf-8")
        (up / "include" / "tinyasr.h").write_text(
            "#include <stdint.h>\n#include <stddef.h>\n"
            "typedef struct tinyasr_models tinyasr_models;\ntypedef struct tinyasr_file tinyasr_file;\ntypedef struct tinyasr_session tinyasr_session;\n"
            "uint32_t tinyasr_version(void);\n"
            "tinyasr_models *tinyasr_load_file(const char *, const char *, char *, size_t);\n"
            "uint32_t tinyasr_lang_count(const tinyasr_models *);\nconst char *tinyasr_lang(const tinyasr_models *, uint32_t);\n"
            "void tinyasr_free(tinyasr_models *);\n"
            "tinyasr_file *tinyasr_file_new(const tinyasr_models *, const char *, uint32_t, char *, size_t);\n"
            "void tinyasr_file_push(tinyasr_file *, const float *, size_t);\nvoid tinyasr_file_finish(tinyasr_file *);\n"
            "const char *tinyasr_file_next(tinyasr_file *);\nconst char *tinyasr_file_lang(const tinyasr_file *);\n"
            "void tinyasr_file_free(tinyasr_file *);\n"
            "tinyasr_session *tinyasr_session_new(const tinyasr_models *, const char *, double (*)(void), uint32_t, int, char *, size_t);\n"
            "const char *tinyasr_session_push(tinyasr_session *, const float *, size_t);\n"
            "const char *tinyasr_session_finish(tinyasr_session *);\nconst char *tinyasr_session_lang(const tinyasr_session *);\n"
            "void tinyasr_session_free(tinyasr_session *);\n",
            encoding="utf-8")
        (up / "models" / "en-es-it-pt.tzf.gz").write_bytes(gzip.compress(b"TZF7" + b" stub model" * 400))
        (up / "models" / "silero_vad.onnx.gz").write_bytes(gzip.compress(b"stub vad"))
        (root / "stub.c").write_text(STUB_LIB, encoding="utf-8")
        subprocess.run(["gcc", "-c", str(root / "stub.c"), "-o", str(root / "stub.o")], check=True)
        subprocess.run(["ar", "rcs", str(root / "libstub.a"), str(root / "stub.o")], check=True)
        bindir = root / "bin"
        bindir.mkdir()
        git = bindir / "git"
        git.write_text(GIT_STUB, encoding="utf-8")
        git.chmod(0o755)
        # The probe compiles HERE/harness.c, so run a copy of the probe beside the real harness.
        return up, root / "libstub.a", {"PATH": str(bindir) + os.pathsep + os.environ.get("PATH", "")}

    def test_stub_library_passing_checks_exit_0(self):
        with tempfile.TemporaryDirectory(prefix="ta-") as tmp:
            root = Path(tmp)
            clip = root / "stub.wav"
            with wave.open(str(clip), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(16000)
                w.writeframes(bytes([232, 3, 24, 252]) * 800)
            sha = hashlib.sha256(clip.read_bytes()).hexdigest()
            up, lib, env = self.stub_setup(root)
            proc = self.run_probe(root, "--upstream", str(up), "--lib", str(lib), "--wav", str(clip),
                                  "--expected-wav-sha256", sha, env_extra=env)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["failed"], [])

    def test_stub_library_failed_check_exits_1(self):
        with tempfile.TemporaryDirectory(prefix="ta-") as tmp:
            root = Path(tmp)
            clip = root / "stub.wav"
            with wave.open(str(clip), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(16000)
                w.writeframes(bytes([232, 3, 24, 252]) * 800)
            sha = hashlib.sha256(clip.read_bytes()).hexdigest()
            up, lib, env = self.stub_setup(root)
            env["TINYASR_STUB_MODE"] = "wrong"
            proc = self.run_probe(root, "--upstream", str(up), "--lib", str(lib), "--wav", str(clip),
                                  "--expected-wav-sha256", sha, env_extra=env)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("file_beam4_transcript_exact", json.loads(proc.stdout)["failed"])
            self.assertTrue((root / "out.json").is_file())


    def _stub_clip(self, root: Path) -> tuple[Path, str]:
        clip = root / "stub.wav"
        with wave.open(str(clip), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(bytes([232, 3, 24, 252]) * 800)
        return clip, hashlib.sha256(clip.read_bytes()).hexdigest()

    def test_uppercase_expected_wav_sha256_passes(self):
        # Fail: the --expected-wav-sha256 comparison is case-sensitive, so an uppercase digest is rejected.
        # Recover: the digest compare ignores case and the stub run exits 0.
        with tempfile.TemporaryDirectory(prefix="ta-") as tmp:
            root = Path(tmp)
            clip, sha = self._stub_clip(root)
            up, lib, env = self.stub_setup(root)
            proc = self.run_probe(root, "--upstream", str(up), "--lib", str(lib), "--wav", str(clip),
                                  "--expected-wav-sha256", sha.upper(), env_extra=env)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertNotIn("Traceback", proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["failed"], [])

    def test_bad_format_wav_exits_2_without_output(self):
        # Fail: a file whose hash matches but is not a WAV raises a traceback and exits 1.
        # Recover: exit 2, a clear stderr line, no traceback, and the output file is not written.
        with tempfile.TemporaryDirectory(prefix="ta-") as tmp:
            root = Path(tmp)
            up, lib, env = self.stub_setup(root)
            for name, blob in (("text.wav", b"this is not a wav file at all\n"),
                               ("truncated.wav", self._truncated_wav(root))):
                with self.subTest(clip=name):
                    bad = root / name
                    bad.write_bytes(blob)
                    sha = hashlib.sha256(blob).hexdigest()
                    (root / "out.json").write_text("sentinel\n", encoding="utf-8")
                    proc = self.run_probe(root, "--upstream", str(up), "--lib", str(lib), "--wav", str(bad),
                                          "--expected-wav-sha256", sha, env_extra=env)
                    self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
                    self.assertIn("bad-format wav clip", proc.stderr)
                    self.assertNotIn("Traceback", proc.stderr)
                    self.assertEqual((root / "out.json").read_text(encoding="utf-8"), "sentinel\n")

    def _truncated_wav(self, root: Path) -> bytes:
        good = root / "good-for-truncation.wav"
        make_wav(good)
        return good.read_bytes()[:20]

    def test_corrupt_gzip_model_exits_2_without_output(self):
        # Fail: a corrupt gzip model raises a traceback and exits 1.
        # Recover: exit 2, a clear stderr line, no traceback, and the output file is not written.
        with tempfile.TemporaryDirectory(prefix="ta-") as tmp:
            root = Path(tmp)
            clip, sha = self._stub_clip(root)
            up, lib, env = self.stub_setup(root)
            for model in ("en-es-it-pt.tzf.gz", "silero_vad.onnx.gz"):
                with self.subTest(model=model):
                    saved = (up / "models" / model).read_bytes()
                    (up / "models" / model).write_bytes(b"\x1f\x8b\x08\x00corrupt-not-gzip")
                    (root / "out.json").write_text("sentinel\n", encoding="utf-8")
                    proc = self.run_probe(root, "--upstream", str(up), "--lib", str(lib), "--wav", str(clip),
                                          "--expected-wav-sha256", sha, env_extra=env)
                    (up / "models" / model).write_bytes(saved)
                    self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
                    self.assertIn("corrupt gzip model", proc.stderr)
                    self.assertNotIn("Traceback", proc.stderr)
                    self.assertEqual((root / "out.json").read_text(encoding="utf-8"), "sentinel\n")

    def test_harness_rejects_unknown_mode(self):
        # Fail: an unknown harness mode falls through to file mode.
        # Recover: the harness exits non-zero with usage on stderr before printing anything.
        with tempfile.TemporaryDirectory(prefix="ta-") as tmp:
            root = Path(tmp)
            up, lib, _env = self.stub_setup(root)
            exe = root / "harness"
            cc = subprocess.run(["gcc", "-O2", "-I", str(up / "include"), str(EVAL / "harness.c"), str(lib),
                                 "-o", str(exe), "-lpthread", "-ldl", "-lm"], capture_output=True, text=True)
            self.assertEqual(cc.returncode, 0, cc.stderr)
            proc = subprocess.run([str(exe), "bogus", "a", "b", "c", "en", "4"], capture_output=True, text=True,
                                  timeout=30)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("usage: harness file|stream", proc.stderr)
            self.assertEqual(proc.stdout, "")


    def test_valid_riff_wrong_format_wav_exits_2_without_output(self):
        # Fail: a well-formed RIFF WAV that is stereo, 8000 Hz, or 8-bit raises ValueError,
        # exits 1 with a traceback, or overwrites the output file.
        # Recover: exit 2, "bad-format wav clip" on stderr, no traceback, output untouched.
        with tempfile.TemporaryDirectory(prefix="ta-") as tmp:
            root = Path(tmp)
            up, lib, env = self.stub_setup(root)
            cases = (("stereo.wav", 2, 2, 16000), ("rate8k.wav", 1, 2, 8000), ("8bit.wav", 1, 1, 16000))
            for name, channels, width, rate in cases:
                with self.subTest(clip=name):
                    bad = root / name
                    with wave.open(str(bad), "wb") as w:
                        w.setnchannels(channels)
                        w.setsampwidth(width)
                        w.setframerate(rate)
                        w.writeframes(b"\x80" * width * channels * 800)
                    sha = hashlib.sha256(bad.read_bytes()).hexdigest()
                    (root / "out.json").write_text("sentinel\n", encoding="utf-8")
                    proc = self.run_probe(root, "--upstream", str(up), "--lib", str(lib), "--wav", str(bad),
                                          "--expected-wav-sha256", sha, env_extra=env)
                    self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
                    self.assertIn("bad-format wav clip", proc.stderr)
                    self.assertNotIn("Traceback", proc.stderr)
                    self.assertEqual((root / "out.json").read_text(encoding="utf-8"), "sentinel\n")

    def test_harness_null_lang_guard(self):
        # Fail: print_langs passes a NULL tinyasr_lang to printf, which prints "(null)".
        # Recover: a stub library whose second language is NULL yields "langs 2: en" and exit 0.
        with tempfile.TemporaryDirectory(prefix="ta-") as tmp:
            root = Path(tmp)
            up, _lib, _env = self.stub_setup(root)
            null_stub = STUB_LIB.replace(
                'const char *tinyasr_lang(void *m, uint32_t i) { const char *l[] = {"en", "es", "it", "pt"}; return l[i % 4]; }',
                'const char *tinyasr_lang(void *m, uint32_t i) { return i == 0 ? "en" : NULL; }',
            ).replace("uint32_t tinyasr_lang_count(void *m) { return 4; }",
                      "uint32_t tinyasr_lang_count(void *m) { return 2; }")
            self.assertNotEqual(null_stub, STUB_LIB)
            (root / "null_stub.c").write_text(null_stub, encoding="utf-8")
            subprocess.run(["gcc", "-c", str(root / "null_stub.c"), "-o", str(root / "null_stub.o")], check=True)
            subprocess.run(["ar", "rcs", str(root / "libnull.a"), str(root / "null_stub.o")], check=True)
            exe = root / "harness"
            cc = subprocess.run(["gcc", "-O2", "-I", str(up / "include"), str(EVAL / "harness.c"),
                                 str(root / "libnull.a"), "-o", str(exe), "-lpthread", "-ldl", "-lm"],
                                capture_output=True, text=True)
            self.assertEqual(cc.returncode, 0, cc.stderr)
            pcm = root / "clip.f32"
            pcm.write_bytes(bytes(1600 * 4))
            # The stub loader wants an uncompressed TZF7 model of at least 2000 bytes.
            asr = root / "stub-model.tzf"
            asr.write_bytes(gzip.decompress((up / "models" / "en-es-it-pt.tzf.gz").read_bytes()))
            vad = root / "stub-vad.onnx"
            vad.write_bytes(gzip.decompress((up / "models" / "silero_vad.onnx.gz").read_bytes()))
            proc = subprocess.run([str(exe), "file", str(asr), str(vad), str(pcm), "en", "4"],
                                  capture_output=True, text=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            langs = [line.rstrip() for line in proc.stdout.splitlines() if line.startswith("langs ")]
            self.assertEqual(langs, ["langs 2: en"], proc.stdout)
            self.assertNotIn("(null)", proc.stdout)


def _load_probe_for_snapshot_test():
    import importlib.util
    spec = importlib.util.spec_from_file_location("tinyasr_probe_snapshot_test", PROBE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _rss_kb_snapshot_test() -> int:
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    except OSError:
        pass
    return 0


class TinyasrSnapshotIsShallow(unittest.TestCase):
    """The watched-path snapshot must not recurse into or read the real HOME."""

    def snap(self, mod, base):
        return mod.snapshot([base])

    def test_snapshot_is_shallow_and_never_reads_contents(self):
        # Fail: the snapshot recurses through the real HOME and reads whole files
        # into memory, which exhausted host memory on a HOME with a very large file.
        # Recover: only top-level entries are listed and only metadata is recorded.
        import time
        mod = _load_probe_for_snapshot_test()
        with tempfile.TemporaryDirectory(prefix="snap-") as tmp:
            base = Path(tmp) / "watched"
            (base / "deep" / "deeper").mkdir(parents=True)
            (base / "deep" / "deeper" / "nested.txt").write_text("x", encoding="utf-8")
            big = base / "big.bin"
            with open(big, "wb") as fh:
                fh.truncate(8 * 1024 ** 3)  # sparse: costs no disk, but 8 GiB if read
            (base / "top.txt").write_text("a", encoding="utf-8")
            (base / "real").mkdir()
            (base / "to_dir").symlink_to(base / "real")
            (base / "broken").symlink_to(base / "missing")
            before_rss = _rss_kb_snapshot_test()
            t0 = time.monotonic()
            snap = self.snap(mod, base)
            elapsed = time.monotonic() - t0
            after_rss = _rss_kb_snapshot_test()
            self.assertLess(elapsed, 5, "snapshot took %.2f s next to an 8 GiB sparse file" % elapsed)
            self.assertLess(after_rss - before_rss, 512 * 1024, "snapshot memory grew like a content read")
            keys = sorted(Path(k).name for k in snap)
            self.assertEqual(keys, ["big.bin", "broken", "deep", "real", "to_dir", "top.txt"])
            self.assertEqual(snap[str(base / "deep")], "dir")
            self.assertTrue(snap[str(base / "big.bin")].startswith("file:%d:" % (8 * 1024 ** 3)))
            self.assertTrue(snap[str(base / "to_dir")].startswith("link:"))
            self.assertTrue(snap[str(base / "broken")].startswith("link:"))
            (base / "deep" / "deeper" / "another.txt").write_text("y", encoding="utf-8")
            self.assertEqual(self.snap(mod, base), snap, "nested change altered a shallow snapshot")
            (base / "new.txt").write_text("z", encoding="utf-8")
            self.assertNotEqual(self.snap(mod, base), snap, "new top-level file was not detected")
        src = PROBE.read_text(encoding="utf-8")
        snap_src = src[src.index("def _entry_kind("):src.index("\ndef ", src.index("def snapshot(") + 1)]
        self.assertNotIn("read_bytes", snap_src)
        self.assertNotIn("rglob", snap_src)


if __name__ == "__main__":
    unittest.main()
