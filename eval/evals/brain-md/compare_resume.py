#!/usr/bin/env python3
"""Resume-task comparison for brain.md, local model only.

Arms: no-memory baseline, handoff file, brain/ (pages read through the pinned
brain CLI), and the ADR log written in the first-party ADR template.

Protocol fairness: the brain arm carries BRAIN.md, read at run time from the
pinned upstream checkout (skills/brain-setup/assets/BRAIN.md), and the ADR arm
carries the ADR skill read from this repo, so both protocol documents are in
the prompt. BRAIN.md is not vendored into this repo. The handoff and
baseline arms carry no protocol document.

Each arm runs once per fixed seed in scenario.json. A reply is a load request
when every non-empty line is a LOAD line. Model calls per arm and seed are
capped; when the cap is reached while the model is still asking to load, one
final call asks for the plan.

Importing this module does nothing: no model call, no file write. Run:

  python3 compare_resume.py --upstream <pinned brain.md checkout> \\
      --repo <dolios repo root> --out <path to write>

The output path is required and comparison.json is never written unless it is
named explicitly.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
PIN = "5f7128dfd4c8635fa1f1678690d57d8bd3b1e770"
BRAIN_PROTOCOL_REL = "skills/brain-setup/assets/BRAIN.md"
MODEL = "qwen3.6:35b-32k"
BASE_OPTS = {"temperature": 0, "num_ctx": 32768, "num_predict": 6000}
MAX_CALLS = 6
CLI_TIMEOUT_S = 60
ARMS = ("baseline", "handoff", "brain", "adr")


def sha(p) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def norm(t: str) -> str:
    t = t.lower().replace("\u2011", "-").replace("\u2013", "-")
    t = re.sub(r"[`*_]", "", t)
    return re.sub(r"\s+", " ", t)


def score(ans: str, checks: dict) -> dict:
    """Score one stored answer against the fixed checks."""
    a = norm(ans)
    return {did: all(any(x in a for x in grp) for grp in c["must"]) and not any(x in a for x in c["must_not"])
            for did, c in checks.items()}


LOAD_RE = re.compile(r"^\s*(?:[-*]\s*)?`?LOAD:\s*(.+?)`?\s*$", re.I)


def load_requests(ans: str):
    lines = [l for l in ans.splitlines() if l.strip()]
    if not lines:
        return None
    reqs = []
    for l in lines:
        m = LOAD_RE.match(l)
        if not m:
            return None
        reqs.append(m.group(1).strip())
    return reqs


def slug(t: str) -> str:
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", t.lower())).strip("-")


def stop_group(proc: subprocess.Popen) -> None:
    pgid = proc.pid
    own = pgid == os.getpgrp()
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            if own:
                if proc.poll() is None:
                    proc.send_signal(sig)
            else:
                os.killpg(pgid, sig)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            proc.wait(timeout=10)
            break
        except subprocess.TimeoutExpired:
            continue


def run_group(cmd, cwd, env, timeout, stdin=None):
    """Run a child in its own session with a timeout; kill its process group."""
    proc = subprocess.Popen(cmd, cwd=str(cwd), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                            start_new_session=True)
    timed_out = False
    try:
        try:
            out, err = proc.communicate(stdin, timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            stop_group(proc)
            out, err = proc.communicate()
    finally:
        stop_group(proc)
    return proc.returncode, out or "", err or "", timed_out


def isolated_env(home: Path) -> dict:
    env = dict(os.environ)
    for d in (home, home / "tmp", home / "config", home / "data", home / "cache"):
        d.mkdir(parents=True, exist_ok=True)
    env.update({"HOME": str(home), "TMPDIR": str(home / "tmp"), "XDG_CONFIG_HOME": str(home / "config"),
                "XDG_DATA_HOME": str(home / "data"), "XDG_CACHE_HOME": str(home / "cache"), "NO_COLOR": "1"})
    return env


def git_head(repo: Path) -> str:
    code, out, _, _ = run_group(["git", "-C", str(repo), "rev-parse", "HEAD"], repo, dict(os.environ), 60)
    return out.strip() if code == 0 else ""


def chat(messages, seed):
    opts = dict(BASE_OPTS, seed=seed)
    body = {"model": MODEL, "think": False, "stream": False, "messages": messages, "options": opts}
    req = urllib.request.Request("http://127.0.0.1:11434/api/chat", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=1800) as r:
        d = json.loads(r.read())
    return d["message"].get("content", ""), d.get("prompt_eval_count", 0), d.get("eval_count", 0), d.get("done_reason")


class Inputs:
    def __init__(self, repo_root: Path, upstream: Path, iso_home: Path):
        self.inputs = HERE / "inputs"
        self.scenario = json.loads((HERE / "scenario.json").read_text(encoding="utf-8"))
        self.handoff = (self.inputs / "handoff/HANDOFF.md").read_text(encoding="utf-8")
        self.brain_root = self.inputs / "brain"
        self.brain_protocol_path = upstream / BRAIN_PROTOCOL_REL
        self.brain_protocol = self.brain_protocol_path.read_text(encoding="utf-8")
        self.brain_index = (self.brain_root / "brain/index.md").read_text(encoding="utf-8")
        self.page_ids = sorted(p.stem for p in (self.brain_root / "brain/pages").glob("*.md"))
        self.adr_dir = self.inputs / "adr/docs/adr"
        self.adr_index = (self.adr_dir / "README.md").read_text(encoding="utf-8")
        self.adr_skill_path = repo_root / "bootstrap/grok-cli/skills/adr/SKILL.md"
        self.adr_template_path = repo_root / "bootstrap/grok-cli/skills/adr/references/template.md"
        self.adr_skill = self.adr_skill_path.read_text(encoding="utf-8")
        self.cli = upstream / "skills/brain-page/bin/brain.mjs"
        self.env = isolated_env(iso_home)
        self.adr_map = {}
        for p in sorted(self.adr_dir.glob("0*.md")):
            title = p.read_text(encoding="utf-8").splitlines()[0].split(":", 1)[1].strip()
            for k in (p.stem, p.name, p.stem[:4], "adr-" + p.stem[:4], slug(title), p.stem[:4] + "-" + slug(title)):
                self.adr_map[k.lower()] = p.stem

    def brain_read(self, req):
        key = req.strip().strip("`'\"")
        key = re.sub(r"^.*pages/", "", key)
        key = re.sub(r"\.md$", "", key)
        if key not in self.page_ids:
            return key, None
        code, out, err, timed_out = run_group(["node", str(self.cli), "read-page", key], self.brain_root,
                                              self.env, CLI_TIMEOUT_S)
        if timed_out or code != 0:
            raise RuntimeError("read-page %s failed (exit %s, timeout %s): %s" % (key, code, timed_out, err))
        return key, out

    def adr_read(self, req):
        key = req.strip().strip("`'\"")
        key = re.sub(r"^.*docs/adr/", "", key)
        key = re.sub(r"\.md$", "", key).lower().replace("adr ", "adr-")
        stem = self.adr_map.get(key)
        if stem is None:
            m = re.match(r"^(?:adr-?)?(\d{4})\b", key)
            if m:
                stem = self.adr_map.get(m.group(1))
        if stem is None:
            return key, None
        return stem, (self.adr_dir / (stem + ".md")).read_text(encoding="utf-8")

    def systems(self) -> dict:
        base = "You are a coding agent resuming work on an existing project. "
        load_rule = ("To read one, reply with lines of the form 'LOAD: <id>', one id per line, and nothing else. "
                     "You may request several in one reply. When you have what you need, write the plan.\n\n")
        return {
            "baseline": {"system": base + "No project memory is available for this project.", "read": None},
            "handoff": {"system": base + "Use only the project memory provided. The project's handoff file follows.\n\n"
                        "=== HANDOFF.md ===\n" + self.handoff, "read": None},
            "brain": {"system": base + "Use only the project memory provided. The project keeps its decisions in a "
                      "brain.md brain/, read through the brain CLI, following the BRAIN.md protocol below. At the start "
                      "of a task you read the brain: here is the brain index (brain/index.md). To read a page with "
                      "'brain read-page <id>', " + load_rule[3:] + "=== BRAIN.md ===\n" + self.brain_protocol
                      + "\n\n=== brain/index.md ===\n" + self.brain_index, "read": self.brain_read},
            "adr": {"system": base + "Use only the project memory provided. The project records decisions as ADRs, "
                    "following the ADR skill below. Here is the ADR index. To read an ADR file, " + load_rule[3:]
                    + "Use the ID from the index (for example 0001).\n\n=== ADR skill ===\n" + self.adr_skill
                    + "\n\n=== docs/adr/README.md ===\n" + self.adr_index, "read": self.adr_read},
        }


def run_arm(arm: dict, task: str, seed: int, checks: dict, chat_fn=chat, max_calls: int = MAX_CALLS) -> dict:
    msgs = [{"role": "system", "content": arm["system"]}, {"role": "user", "content": task}]
    calls, loaded, requests = [], [], []
    ans = ""
    capped = False
    t0 = time.time()
    while True:
        ans, pt, ot, done = chat_fn(msgs, seed)
        reqs = load_requests(ans) if arm["read"] else None
        calls.append({"prompt_tokens": pt, "output_tokens": ot, "done_reason": done, "load_request": reqs})
        if not reqs:
            break
        requests.append(ans)
        if len(calls) >= max_calls - 1:
            # Cap: stop serving loads and ask once for the plan.
            capped = True
            msgs.append({"role": "assistant", "content": ans})
            msgs.append({"role": "user", "content": "No more pages can be loaded. Write the plan now."})
            ans, pt, ot, done = chat_fn(msgs, seed)
            calls.append({"prompt_tokens": pt, "output_tokens": ot, "done_reason": done,
                          "load_request": load_requests(ans) if arm["read"] else None, "forced_plan": True})
            break
        chunks = []
        for q in reqs:
            key, text = arm["read"](q)
            if text is None:
                chunks.append("=== %s ===\n(not found)" % q)
            elif key in loaded:
                chunks.append("=== %s ===\n(already loaded)" % key)
            else:
                loaded.append(key)
                chunks.append("=== %s ===\n%s" % (key, text))
        msgs.append({"role": "assistant", "content": ans})
        msgs.append({"role": "user", "content": "\n".join(chunks) + "\nContinue: request more with 'LOAD: <id>', or write the plan."})
    honoured = score(ans, checks)
    return {"answer": ans, "loaded": loaded, "load_requests": requests, "calls": calls, "capped": capped,
            "ended_on_load_request": bool(calls[-1]["load_request"]),
            "prompt_tokens_summed": sum(c["prompt_tokens"] for c in calls),
            "final_call_prompt_tokens": calls[-1]["prompt_tokens"],
            "output_tokens": sum(c["output_tokens"] for c in calls),
            "honoured": honoured, "honoured_count": sum(honoured.values()),
            "elapsed_s": round(time.time() - t0, 1)}


def aggregate(runs: dict, checks: dict) -> dict:
    out = {}
    for arm, by_seed in runs.items():
        counts = {s: r["honoured_count"] for s, r in by_seed.items()}
        per_decision = {d: sum(1 for r in by_seed.values() if r["honoured"][d]) for d in checks}
        out[arm] = {"per_seed": counts, "total": sum(counts.values()), "max_total": 10 * len(counts),
                    "per_decision_seeds_honoured": per_decision,
                    "prompt_tokens_summed": sum(r["prompt_tokens_summed"] for r in by_seed.values()),
                    "final_call_prompt_tokens": sum(r["final_call_prompt_tokens"] for r in by_seed.values()),
                    "capped_runs": sum(1 for r in by_seed.values() if r["capped"])}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--upstream", required=True)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    up = Path(args.upstream).resolve()
    if git_head(up) != PIN:
        print("upstream checkout is not at the pin", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="bmd-cmp-") as iso:
        inp = Inputs(Path(args.repo).resolve(), up, Path(iso) / "home")
        checks = inp.scenario["scoring"]["checks"]
        seeds = inp.scenario["seeds"]
        systems = inp.systems()
        runs = {a: {} for a in ARMS}
        for seed in seeds:
            for name in ARMS:
                r = run_arm(systems[name], inp.scenario["resume_task"], seed, checks)
                runs[name][str(seed)] = r
                print(seed, name, r["honoured_count"], r["loaded"], len(r["calls"]), r["capped"], flush=True)
        inputs = {str(p.relative_to(HERE)): sha(p) for p in sorted(inp.inputs.rglob("*")) if p.is_file()}
        result = {
            "model": MODEL, "options": dict(BASE_OPTS, think=False), "seeds": seeds, "max_calls_per_arm": MAX_CALLS,
            "harness_revision": 3,
            "protocol_treatment": "both: the brain arm carries BRAIN.md and the ADR arm carries the ADR skill",
            "scenario_sha256": sha(HERE / "scenario.json"),
            "sources": {
                "brain_md_pin": git_head(up),
                "adr_skill": "bootstrap/grok-cli/skills/adr/SKILL.md",
                "adr_skill_sha256": sha(inp.adr_skill_path),
                "adr_template": "bootstrap/grok-cli/skills/adr/references/template.md",
                "adr_template_sha256": sha(inp.adr_template_path),
                "dolios_commit_for_adr_template": inp.scenario["dolios_commit_for_adr_template"],
                "brain_protocol": BRAIN_PROTOCOL_REL,
                "brain_protocol_sha256": sha(inp.brain_protocol_path),
                "inputs": inputs},
            "runs": runs,
            "aggregate": aggregate(runs, checks),
        }
    Path(args.out).write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
