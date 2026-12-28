#!/usr/bin/env python3
"""Keyless offline trial of tinyasr (Entry 250).

tinyasr is a Rust library with a C API and no command-line tool. This probe
builds a small C harness (harness.c beside this script) against the static
library built from the pinned upstream checkout, then calls the C API on a 16 kHz mono clip passed
with --wav. The clip is not stored in this repository.

Inputs:
  --upstream  git checkout of https://github.com/dkaraush/tinyasr at the card pin.
              The English model pack models/en-es-it-pt.tzf.gz and
              models/silero_vad.onnx.gz ship inside that checkout.
  --lib       target/release/libtinyasr.a from
              `cargo build --release --features c-api` in that checkout.
              --build-dir (the cargo target dir) is optional and only measured.
  --wav       16 kHz mono 16-bit PCM copy of the public-domain JFK excerpt from
              https://github.com/openai/whisper/blob/main/tests/jfk.flac, SHA256
              13f2ca57b38d7feda51a0e623612cefffe67238c69b1fbd49fef6ee7e0209ec0.
  --expected-wav-sha256
              optional SHA256 that --wav must match; defaults to the JFK clip
              SHA256 above. Intended for tests that generate a temporary clip.

Build and run offline, for example:

  (cd $DOLIOS_TMP/src && cargo build --release --features c-api --offline)
  unshare -rn env HOME=$DOLIOS_TMP/home XDG_CONFIG_HOME=$DOLIOS_TMP/xdg-config \
    XDG_DATA_HOME=$DOLIOS_TMP/xdg-data XDG_CACHE_HOME=$DOLIOS_TMP/xdg-cache \
    TMPDIR=$DOLIOS_TMP/tmp PYTHONDONTWRITEBYTECODE=1 \
    python3 eval/evals/tinyasr/probe.py --upstream $DOLIOS_TMP/src \
    --lib $DOLIOS_TMP/target/release/libtinyasr.a --build-dir $DOLIOS_TMP/target \
    --wav $DOLIOS_TMP/jfk_16k_mono.wav

The harness runs in its own process session; on timeout the whole process
group is killed. Writes results.json beside this script unless --out is given.
Wall-clock timings and peak RSS vary between runs; every other field is
deterministic.

Exit 0 when the pin matches and every check passed. Exit 1 when the pin
matches but a check failed (results are still written). Exit 2 when the
upstream checkout is missing or is not at the pin, the built library is
missing, the model files are missing, the --wav clip is missing or does not
match the recorded SHA256, or gcc cannot build the harness; nothing is
written in that case.
"""
from __future__ import annotations

import argparse
import array
import gzip
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import tomllib
import wave
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
PIN = "39021c5372df3d311c9968583c60331e03ab097b"
I2_COPY_BAR_BYTES = 50 * 1000 * 1000
CLIP_SHA256 = "13f2ca57b38d7feda51a0e623612cefffe67238c69b1fbd49fef6ee7e0209ec0"
REFERENCE = "And so my fellow Americans. Ask not what your country can do for you. Ask what you can do for your country."
ASR_MODEL = "models/en-es-it-pt.tzf.gz"
VAD_MODEL = "models/silero_vad.onnx.gz"
TIMEOUT_S = 120
TIME_BIN = "/usr/bin/time" if Path("/usr/bin/time").is_file() else None


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def du_bytes(path: Path) -> int | None:
    if not path.exists():
        return None
    proc = subprocess.run(["du", "-sb", str(path)], capture_output=True, text=True)
    if proc.returncode != 0:
        return None
    return int(proc.stdout.split()[0])



def _entry_kind(e: os.DirEntry) -> str:
    """Metadata string for one directory entry; never reads file contents."""
    try:
        st = e.stat(follow_symlinks=False)
        if e.is_symlink():
            kind = "link:" + os.readlink(e.path)
        elif e.is_dir(follow_symlinks=False):
            return "dir"
        else:
            kind = "file"
        return "%s:%d:%d" % (kind, st.st_size, st.st_mtime_ns)
    except OSError:
        return "unreadable"


def _top_level(base: Path) -> dict[str, str]:
    try:
        entries = list(os.scandir(base))
    except OSError:
        return {}
    return {e.name: _entry_kind(e) for e in entries if e.name != "__pycache__"}


def snapshot(bases: list[Path]) -> dict[str, str]:
    """Shallow metadata snapshot of the top-level entries of each watched base.

    Only the direct children of each base are listed (os.scandir), and only
    type, size, and mtime are recorded. File contents are never read and
    subdirectories are never recursed into, so a watched HOME that holds very
    large files (disk images, blockchain databases) cannot exhaust memory.
    Directories are compared by name and kind only, so unrelated host activity
    inside them does not flake the check; symlinks are recorded by target and
    never followed.
    """
    out: dict[str, str] = {}
    for base in bases:
        if not base.is_dir():
            continue
        for name, kind in _top_level(base).items():
            out[str(base / name)] = kind
    return out

def label(path: str, roots: list[tuple[str, Path]]) -> str:
    for name, root in roots:
        root_s = str(root)
        if path == root_s:
            return name
        if path.startswith(root_s + "/"):
            return name + "/" + path[len(root_s) + 1:]
    return "<outside-watched-roots>"


def norm_words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def word_errors(ref: list[str], hyp: list[str]) -> int:
    prev = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        cur = [i]
        for j, h in enumerate(hyp, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r != h)))
        prev = cur
    return prev[-1]


def wav_to_f32(path: Path, dest: Path) -> dict:
    with wave.open(str(path), "rb") as w:
        info = {"channels": w.getnchannels(), "sample_width": w.getsampwidth(),
                "sample_rate": w.getframerate(), "frames": w.getnframes()}
        raw = w.readframes(w.getnframes())
    if info["channels"] != 1 or info["sample_width"] != 2 or info["sample_rate"] != 16000:
        raise ValueError("clip must be 16 kHz mono 16-bit PCM")
    pcm = array.array("h")
    pcm.frombytes(raw)
    if sys.byteorder != "little":
        pcm.byteswap()
    out = array.array("f", (s / 32768.0 for s in pcm))
    if sys.byteorder != "little":
        out.byteswap()
    dest.write_bytes(out.tobytes())
    info["seconds"] = round(info["frames"] / 16000.0, 3)
    return info


def run_harness(exe: Path, args: list[str], env: dict, cwd: Path) -> dict:
    rss_file = Path(cwd) / "rss.txt"
    timed = TIME_BIN is not None
    cmd = ([TIME_BIN, "-f", "%M", "-o", str(rss_file), str(exe)] if timed else [str(exe)]) + args
    t0 = time.perf_counter()
    timed_out = False
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                          env=env, cwd=str(cwd), start_new_session=True) as proc:
        try:
            stdout, stderr = proc.communicate(timeout=TIMEOUT_S)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            stdout, stderr = proc.communicate()
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
    peak_rss_kb = None
    if timed and rss_file.is_file():
        try:
            peak_rss_kb = int(rss_file.read_text().strip().splitlines()[-1])
        except (ValueError, IndexError):
            peak_rss_kb = None
        rss_file.unlink()
    words: list[dict] = []
    pieces = 0
    info: dict = {"version": None, "langs": []}
    for line in stdout.splitlines():
        if line.startswith("version "):
            info["version"] = int(line.split()[1])
        elif line.startswith("langs "):
            info["langs"] = line.split(":", 1)[1].split() if ":" in line else []
        elif line.startswith("piece "):
            pieces += 1
            words.extend(json.loads(line[6:]))
        elif line.startswith("event ") or line.startswith("finish "):
            pieces += 1
            for ev in json.loads(line.split(" ", 1)[1]):
                if isinstance(ev, dict) and ev.get("type") == "commit":
                    words.extend(ev.get("words") or [])
        elif line.startswith("lang "):
            info["lang"] = line[5:]
    text = " ".join(w["text"] for w in words)
    monotonic = all(words[i]["start"] <= words[i + 1]["start"] for i in range(len(words) - 1)) and \
        all(w["start"] <= w["end"] for w in words)
    return {
        "exit_code": proc.returncode,
        "timed_out": timed_out,
        "library_version": info["version"],
        "model_languages": info["langs"],
        "session_lang": info.get("lang"),
        "pieces": pieces,
        "words": words,
        "text": text,
        "timestamps_monotonic": monotonic if words else None,
        "stderr": stderr.strip()[:500],
        "elapsed_ms": elapsed_ms,
        "peak_rss_kb": peak_rss_kb,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--upstream", required=True)
    ap.add_argument("--lib", required=True)
    ap.add_argument("--build-dir", default=None)
    ap.add_argument("--wav", required=True)
    ap.add_argument("--expected-wav-sha256", default=CLIP_SHA256,
                    help="SHA256 that --wav must match (default: the pinned JFK clip)")
    ap.add_argument("--out", default=str(HERE / "results.json"))
    args = ap.parse_args()

    up = Path(args.upstream).resolve()
    if not (up / "Cargo.toml").is_file() or not (up / "include" / "tinyasr.h").is_file():
        print("upstream checkout missing", file=sys.stderr)
        return 2
    head_proc = subprocess.run(["git", "-C", str(up), "rev-parse", "HEAD"], capture_output=True, text=True)
    head = head_proc.stdout.strip()
    if head_proc.returncode != 0 or head != PIN:
        print("upstream HEAD %s is not the pin %s" % (head or "(none)", PIN), file=sys.stderr)
        return 2
    lib = Path(args.lib).resolve()
    if not lib.is_file():
        print("built library missing", file=sys.stderr)
        return 2
    for rel in (ASR_MODEL, VAD_MODEL):
        if not (up / rel).is_file():
            print("model file missing: %s" % rel, file=sys.stderr)
            return 2
    gcc = shutil.which("gcc") or shutil.which("cc")
    if not gcc:
        print("no C compiler found", file=sys.stderr)
        return 2
    clip = Path(args.wav).resolve()
    if not clip.is_file():
        print("wav clip missing", file=sys.stderr)
        return 2
    clip_sha = sha256_file(clip)
    if clip_sha.lower() != args.expected_wav_sha256.strip().lower():
        print("wav clip SHA256 %s is not %s" % (clip_sha, args.expected_wav_sha256), file=sys.stderr)
        return 2

    status = subprocess.run(["git", "-C", str(up), "status", "--porcelain", "--untracked-files=no"],
                            capture_output=True, text=True)
    dirty = status.stdout.strip()
    cargo = tomllib.loads((up / "Cargo.toml").read_text(encoding="utf-8"))
    pkg = cargo.get("package", {})
    deps = cargo.get("dependencies", {})
    license_text = (up / "LICENSE").read_text(encoding="utf-8", errors="replace")

    home = Path(os.environ.get("HOME", tempfile.gettempdir())).resolve()
    cwd = Path.cwd().resolve()
    roots = [("$HOME", home), ("$CWD", cwd)]
    watched = [home, cwd]
    before = snapshot(watched)

    try:
        asr_bytes = gzip.decompress((up / ASR_MODEL).read_bytes())
        vad_bytes = gzip.decompress((up / VAD_MODEL).read_bytes())
    except (gzip.BadGzipFile, EOFError, OSError, zlib.error) as exc:
        print("corrupt gzip model: %s" % exc, file=sys.stderr)
        return 2

    with tempfile.TemporaryDirectory(prefix="tinyasr-probe-") as td_s:
        td = Path(td_s)
        asr = td / "en-es-it-pt.tzf"
        vad = td / "silero_vad.onnx"
        asr.write_bytes(asr_bytes)
        vad.write_bytes(vad_bytes)
        pcm = td / "clip.f32"
        try:
            clip_info = wav_to_f32(clip, pcm)
        except (wave.Error, EOFError, OSError, ValueError) as exc:
            print("bad-format wav clip: %s" % exc, file=sys.stderr)
            return 2
        silence = td / "silence.f32"
        silence.write_bytes(bytes(16000 * 3 * 4))
        corrupt = td / "corrupt.tzf"
        corrupt.write_bytes(asr.read_bytes()[:1000])

        exe = td / "harness"
        cc = subprocess.run([gcc, "-O2", "-I", str(up / "include"), str(HERE / "harness.c"), str(lib),
                             "-o", str(exe), "-lpthread", "-ldl", "-lm"], capture_output=True, text=True)
        if cc.returncode != 0:
            print("harness build failed: %s" % cc.stderr.strip()[-500:], file=sys.stderr)
            return 2
        env = dict(os.environ)
        work = td / "cwd"
        work.mkdir()

        first = run_harness(exe, ["file", str(asr), str(vad), str(pcm), "en", "4"], env, work)
        second = run_harness(exe, ["file", str(asr), str(vad), str(pcm), "en", "4"], env, work)
        beam1 = run_harness(exe, ["file", str(asr), str(vad), str(pcm), "en", "1"], env, work)
        stream = run_harness(exe, ["stream", str(asr), str(vad), str(pcm), "4"], env, work)
        sil = run_harness(exe, ["file", str(asr), str(vad), str(silence), "en", "4"], env, work)
        bad_lang = run_harness(exe, ["file", str(asr), str(vad), str(pcm), "de", "4"], env, work)
        bad_model = run_harness(exe, ["file", str(corrupt), str(vad), str(pcm), "en", "4"], env, work)
        harness_bytes = exe.stat().st_size
        ldd = subprocess.run(["ldd", str(exe)], capture_output=True, text=True).stdout
        dyn_libs = sorted({ln.split()[0] for ln in ldd.splitlines() if "=>" in ln})

    after = snapshot(watched)
    changed = sorted(label(p, roots) for p in set(before) | set(after) if before.get(p) != after.get(p))

    ref = norm_words(REFERENCE)
    for run in (first, second, beam1, stream):
        hyp = norm_words(run["text"])
        run["reference_words"] = len(ref)
        run["hypothesis_words"] = len(hyp)
        run["word_errors"] = word_errors(ref, hyp)
        run["wer"] = round(run["word_errors"] / len(ref), 4)

    lib_bytes = lib.stat().st_size
    asr_gz = (up / ASR_MODEL).stat().st_size
    vad_gz = (up / VAD_MODEL).stat().st_size
    model_files = sorted(p for p in (up / "models").glob("*") if p.is_file())
    runtime_bytes = lib_bytes + asr_gz + vad_gz
    footprint = {
        "static_library_bytes": lib_bytes,
        "english_pack_gz_bytes": asr_gz,
        "english_pack_uncompressed_bytes": len(asr_bytes),
        "silero_vad_gz_bytes": vad_gz,
        "runtime_library_plus_english_models_bytes": runtime_bytes,
        "harness_binary_bytes": harness_bytes,
        "harness_dynamic_libraries": dyn_libs,
        "build_dir_bytes": du_bytes(Path(args.build_dir).resolve()) if args.build_dir else None,
        "checkout_bytes_with_git": du_bytes(up),
        "checkout_model_files": len(model_files),
        "checkout_models_bytes": sum(p.stat().st_size for p in model_files),
        "direct_dependencies": len(deps),
        "installed_distributions": 0,
        "i2_copy_bar_bytes": I2_COPY_BAR_BYTES,
        "runtime_over_i2_copy_bar": runtime_bytes > I2_COPY_BAR_BYTES,
        "runtime_to_i2_copy_bar_ratio": round(runtime_bytes / I2_COPY_BAR_BYTES, 2),
    }

    checks = {
        "pin_matches": head == PIN,
        "upstream_clean": status.returncode == 0 and dirty == "",
        "license_gpl3": "GNU GENERAL PUBLIC LICENSE" in license_text and "Version 3" in license_text
            and str(pkg.get("license", "")).startswith("GPL-3.0"),
        "version_0_1_0": pkg.get("version") == "0.1.0",
        "zero_direct_dependencies": len(deps) == 0,
        "library_api_version_10": first["library_version"] == 10,
        "model_has_english": "en" in first["model_languages"],
        "file_beam4_exit_0": first["exit_code"] == 0 and not first["timed_out"],
        "file_beam4_transcript_exact": norm_words(first["text"]) == ref,
        "file_beam4_word_timestamps_monotonic": first["timestamps_monotonic"] is True,
        "file_beam4_deterministic_repeat": second["exit_code"] == 0 and second["words"] == first["words"],
        "silence_yields_no_words": sil["exit_code"] == 0 and sil["words"] == [],
        "unsupported_language_rejected": bad_lang["exit_code"] != 0 and "does not have the language" in bad_lang["stderr"],
        "truncated_model_rejected": bad_model["exit_code"] != 0 and "load failed" in bad_model["stderr"],
        "watched_paths_unchanged": changed == [],
    }

    def strip(run: dict) -> dict:
        return run

    results = {
        "probe": "keyless-offline-trial",
        "slug": "tinyasr",
        "pin": PIN,
        "upstream_head": head,
        "upstream_clean": dirty == "",
        "package_version": pkg.get("version"),
        "license": "GPL-3.0" if checks["license_gpl3"] else "unknown",
        "license_expression": pkg.get("license"),
        "license_sha256": sha256_file(up / "LICENSE"),
        "cargo_toml_sha256": sha256_file(up / "Cargo.toml"),
        "rust_edition": pkg.get("edition"),
        "direct_dependency_names": sorted(deps),
        "compiler": subprocess.run([gcc, "--version"], capture_output=True, text=True).stdout.splitlines()[0],
        "python": sys.version.split()[0],
        "call": {
            "api": "C API include/tinyasr.h: tinyasr_load_file + tinyasr_file_new/push/finish/next (file mode), tinyasr_session_new/push/finish (streaming mode)",
            "harness": "eval/evals/tinyasr/harness.c compiled with gcc against libtinyasr.a",
            "language": "en",
            "beam": 4,
            "model": ASR_MODEL + " (English pack en-es-it-pt) + " + VAD_MODEL,
        },
        "clip": {
            "argument": "--wav (not stored in this repository)",
            "sha256": clip_sha,
            "expected_sha256": args.expected_wav_sha256,
            "source_url": "https://github.com/openai/whisper/blob/main/tests/jfk.flac",
            "source": "openai/whisper tests/jfk.flac (public-domain 1961 inaugural address excerpt), converted to 16 kHz mono 16-bit PCM",
            "reference": REFERENCE,
            **clip_info,
        },
        "environment": {
            "network": "unshare -rn (no network namespace routes) when run as documented",
            "api_keys": "none",
            "home_isolated": bool(os.environ.get("HOME")),
        },
        "file_beam4": {"first": strip(first), "second": strip(second)},
        "file_beam1": strip(beam1),
        "stream_beam4": strip(stream),
        "silence": strip(sil),
        "unsupported_language_de": strip(bad_lang),
        "truncated_model": strip(bad_model),
        "filesystem": {"watched": ["$HOME", "$CWD"], "changed": changed},
        "install_footprint": footprint,
        "checks": checks,
        "checks_passed": sum(1 for v in checks.values() if v),
        "checks_total": len(checks),
    }
    text = json.dumps(results, indent=2) + "\n"
    if "/" + "home/" in text:
        print("refusing to write results containing a private home path", file=sys.stderr)
        return 1
    Path(args.out).write_text(text, encoding="utf-8")
    failed = [k for k, v in checks.items() if not v]
    print(json.dumps({"checks_passed": results["checks_passed"], "checks_total": len(checks), "failed": failed}))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
