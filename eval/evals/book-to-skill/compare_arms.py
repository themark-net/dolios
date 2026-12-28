#!/usr/bin/env python3
"""Two-arm comparison: plain doc paste vs distilled skill with on-demand chapter loading.

Calls the local Ollama server on 127.0.0.1 only. Unit tests do not run it.
Before any model call, checks that the three source docs match the sha256
values in recorded-sources.json and that questions.json matches the recorded
sha256; exits 2 otherwise.

Run mode writes compare-<depth>.json directly in the recorded arm shape:
  python3 compare_arms.py "$DOLIOS_TMP/bts3" --depth reference --skill-dir skills-reference/dolios-product-docs

Assemble mode writes comparison.json, the recorded file, from the two run
files, the distillation summaries, and review-notes.json:
  python3 compare_arms.py "$DOLIOS_TMP/bts3" --assemble --review review-notes.json --out comparison.json

Token accounting per question:
  prompt_tokens_summed     sum of prompt_eval_count over every call for the question
                           (later calls repeat the earlier prefix, so this double-counts it)
  final_call_prompt_tokens prompt_eval_count of the call that produced the answer
Median: statistics.median, the average of the two middle values for ten questions.
"""
import argparse
import hashlib
import json
import re
import statistics
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODEL = "qwen3.6:35b-32k"
OPTS = {"temperature": 0, "seed": 7, "num_ctx": 32768, "num_predict": 1200}
QUESTIONS_SHA256 = "88757e1e630c37b5670eeecb8d13f4b901175daefe1808ee98a993be3d84a08a"
MEDIAN_DEFINITION = "statistics.median: average of the two middle values for an even count"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_inputs(S: Path) -> list[dict]:
    recorded = json.loads((HERE / "recorded-sources.json").read_text(encoding="utf-8"))["sources"]
    out = []
    for rec in recorded:
        p = S / "docs" / rec["filename"]
        actual = sha256_file(p) if p.is_file() else None
        out.append({"filename": rec["filename"], "sha256": actual, "matches_recorded": actual == rec["sha256"]})
    q = S / "questions.json"
    out.append({"filename": "questions.json", "sha256": sha256_file(q) if q.is_file() else None,
                "matches_recorded": q.is_file() and sha256_file(q) == QUESTIONS_SHA256})
    return out


def chat(messages):
    body = {"model": MODEL, "think": False, "stream": False, "messages": messages, "options": OPTS}
    req = urllib.request.Request("http://127.0.0.1:11434/api/chat", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=1800) as r:
        d = json.loads(r.read())
    return d["message"].get("content", ""), d.get("prompt_eval_count", 0), d.get("eval_count", 0)


def norm(t):
    t = t.lower().replace("\u2011", "-").replace("\u2013", "-")
    t = re.sub(r"[`*_]", "", t)
    return re.sub(r"\s+", " ", t)


def score(q, ans):
    a = norm(ans)
    if "order" in q:
        pos = [a.find(x) for x in q["order"]]
        return all(p >= 0 for p in pos) and pos == sorted(pos)
    if not all(x in a for x in q.get("all_of", [])):
        return False
    return all(any(y in a for y in grp) for grp in q.get("any_of", []))


def summarize(rows, reviewed=None):
    out = {
        "correct_auto": sum(1 for r in rows if r["correct"]),
        "total": len(rows),
        "prompt_tokens_summed_total": sum(r["prompt_tokens_summed"] for r in rows),
        "prompt_tokens_summed_median": statistics.median(r["prompt_tokens_summed"] for r in rows),
        "final_call_prompt_tokens_total": sum(r["final_call_prompt_tokens"] for r in rows),
        "final_call_prompt_tokens_median": statistics.median(r["final_call_prompt_tokens"] for r in rows),
        "output_tokens_total": sum(r["output_tokens"] for r in rows),
    }
    if reviewed is not None:
        out["correct_reviewed"] = reviewed
    return out


def run(S: Path, depth: str, skill_dir: Path) -> dict:
    Q = json.loads((S / "questions.json").read_text(encoding="utf-8"))
    docs = ""
    for f in ("ARCHITECTURE.md", "DESIGN.md", "evaluation-framework.md"):
        docs += f"=== {f} ===\n" + (S / "docs" / f).read_text(encoding="utf-8") + "\n"
    paste_sys = "Answer the question using only the Dolios documents below. Be brief: one to three sentences.\n\n" + docs

    skill_md = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    chapters = {p.name[:4]: p for p in sorted((skill_dir / "chapters").glob("ch*.md"))}
    index = "\n".join(f"{k}: chapters/{p.name}" for k, p in chapters.items())
    skill_sys = ("You are answering questions with the dolios-product-docs skill. The skill's SKILL.md is below. "
                 "Chapter files are loaded on demand: if SKILL.md does not already answer the question, reply with exactly "
                 "one line 'LOAD: chNN' naming the single most relevant chapter, and nothing else. You may load at most two "
                 "chapters. Otherwise answer the question using only the skill content, briefly: one to three sentences.\n\n"
                 "Available chapters:\n" + index + "\n\n=== SKILL.md ===\n" + skill_md)

    paste_rows, skill_rows = [], []
    for q in Q["questions"]:
        ans, pt, ot = chat([{"role": "system", "content": paste_sys}, {"role": "user", "content": q["question"]}])
        paste_rows.append({"id": q["id"], "answer": ans, "prompt_tokens_summed": pt, "final_call_prompt_tokens": pt,
                           "output_tokens": ot, "model_calls": 1, "correct": score(q, ans)})
        print("paste", q["id"], pt, score(q, ans), flush=True)

    for q in Q["questions"]:
        msgs = [{"role": "system", "content": skill_sys}, {"role": "user", "content": q["question"]}]
        summed = 0
        total_ot = 0
        loaded: list = []
        calls = []
        while True:
            ans, pt, ot = chat(msgs)
            calls.append({"prompt_tokens": pt, "output_tokens": ot, "reply_is_load": bool(re.fullmatch(r"\s*LOAD:\s*(ch\d\d)\s*", ans, re.I))})
            summed += pt
            total_ot += ot
            m = re.fullmatch(r"\s*LOAD:\s*(ch\d\d)\s*", ans, re.I)
            if m and len(loaded) < 2 and m.group(1).lower() in chapters and m.group(1).lower() not in loaded:
                cid = m.group(1).lower()
                loaded.append(cid)
                msgs.append({"role": "assistant", "content": ans})
                msgs.append({"role": "user", "content": f"=== {chapters[cid].name} ===\n" + chapters[cid].read_text(encoding="utf-8")
                             + "\nNow answer the original question, or load one more chapter with 'LOAD: chNN'."})
                continue
            if m:
                msgs.append({"role": "assistant", "content": ans})
                msgs.append({"role": "user", "content": "No more chapters can be loaded. Answer the original question now."})
                if len(calls) < 4:
                    continue
            break
        skill_rows.append({"id": q["id"], "answer": ans, "prompt_tokens_summed": summed,
                           "final_call_prompt_tokens": calls[-1]["prompt_tokens"], "output_tokens": total_ot,
                           "model_calls": len(calls), "calls": calls, "chapters_loaded": loaded,
                           "correct": score(q, ans)})
        print("skill", q["id"], summed, calls[-1]["prompt_tokens"], loaded, score(q, ans), flush=True)

    return {"depth": depth, "model": MODEL, "options": dict(OPTS, think=False),
            "median_definition": MEDIAN_DEFINITION,
            "inputs_checked": check_inputs(S),
            "skill_files": {p.relative_to(skill_dir).as_posix(): sha256_file(p)
                            for p in sorted(skill_dir.rglob("*")) if p.is_file()},
            "arms": {"paste": {"rows": paste_rows, "summary": summarize(paste_rows)},
                     "skill": {"rows": skill_rows, "summary": summarize(skill_rows)}}}


def assemble(S: Path, review_path: Path) -> dict:
    review = json.loads(review_path.read_text(encoding="utf-8"))
    runs = {d: json.loads((S / f"compare-{d}.json").read_text(encoding="utf-8")) for d in ("reference", "study")}
    distill = {d: json.loads((S / f"distill-{d}" / "summary.json").read_text(encoding="utf-8")) for d in ("reference", "study")}
    questions = json.loads((S / "questions.json").read_text(encoding="utf-8"))
    meta = json.loads((S / "work" / "metadata.json").read_text(encoding="utf-8"))

    def arm_block(run, arm, depth):
        rows = run["arms"][arm]["rows"]
        rev = review.get(depth, {}).get(arm, {})
        reviewed = sum(1 for r in rows if r["correct"] or rev.get(r["id"], {}).get("reviewed"))
        block = {"rows": rows, "summary": summarize(rows, reviewed)}
        if arm == "skill":
            block["description"] = ("Skill SKILL.md in the system prompt; the model may reply 'LOAD: chNN' to load one "
                                    "chapter file at a time, at most two chapters.")
        else:
            block["description"] = "All three docs pasted into the system prompt, then the question."
        return block

    def depth_block(depth):
        run = runs[depth]
        d = distill[depth]
        return {
            "depth": depth,
            "distillation": {
                "instructions": f"upstream SKILL.md at the pin, Steps 7, 8, and 9, BOOK_TYPE=technical, DEPTH={depth}; one chapter per source document",
                "completed": all(c["done_reason"] == "stop" for c in d["calls"]),
                "calls": d["calls"],
                "prompt_tokens_total": d["prompt_tokens_total"],
                "output_tokens_total": d["output_tokens_total"],
                "skill_files": d["skill_files"],
                "skill_matches_compared_skill": d["skill_files"] and
                    {k: v["sha256"] for k, v in d["skill_files"].items()} == run["skill_files"],
            },
            "arms": {"paste": arm_block(run, "paste", depth), "skill": arm_block(run, "skill", depth)},
            "manual_review": review.get(depth, {}),
            "miss_analysis": review.get(depth + "_miss_analysis", []),
            "spot_check_invented_or_wrong": review.get(depth + "_spot_check", []),
        }

    ref = depth_block("reference")
    study = depth_block("study")
    return {
        "purpose": ("The trial queue row 88 and Entry 192 ask for: distill the public Dolios product docs into one skill "
                    "with the local default model, then answer ten fixed questions, plain doc paste versus the distilled "
                    "skill with on-demand chapter loading."),
        "verdict_basis": "reference",
        "depth_note": ("Upstream Step 4 maps a reference-only purpose to DEPTH=reference. This trial is a lookup task, so "
                       "the reference-depth run is the verdict basis. The earlier study-depth run is kept as a secondary result."),
        "model": MODEL,
        "model_options": dict(OPTS, think=False, num_predict_distill=6000),
        "hosted_models": "none",
        "median_definition": MEDIAN_DEFINITION,
        "token_accounting": {
            "prompt_tokens_summed": "sum of prompt_eval_count over every call for the question; later calls repeat the earlier prefix",
            "final_call_prompt_tokens": "prompt_eval_count of the call that produced the answer, the context size at answer time",
        },
        "sources": check_inputs(S)[:3],
        "extraction": {"sources_processed": meta["total_sources"], "words": meta["words"],
                       "estimated_tokens": meta["estimated_tokens"], "chapters_detected": meta["chapters_detected"],
                       "chapters_method": meta["chapters_method"], "offline": "unshare -rn, MemoryMax=4G"},
        "scope_note": (f"The corpus is about {meta['estimated_tokens']} tokens, well below the upstream per-chapter budget, "
                       "so this comparison does not test the upstream claim of 24x-51x fewer tokens than putting a book in context."),
        "questions": questions,
        "questions_sha256": sha256_file(S / "questions.json"),
        "questions_fixed_before_runs": True,
        "reference": ref,
        "study_secondary": study,
        "conclusion": review["conclusion"],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("scratch")
    ap.add_argument("--depth", choices=("reference", "study"), default="reference")
    ap.add_argument("--skill-dir")
    ap.add_argument("--assemble", action="store_true")
    ap.add_argument("--review")
    ap.add_argument("--out")
    args = ap.parse_args()
    S = Path(args.scratch)
    checked = check_inputs(S)
    if not all(c["matches_recorded"] for c in checked):
        print("inputs do not match the recorded sha256 values: " + json.dumps(checked), file=sys.stderr)
        return 2
    if args.assemble:
        data = assemble(S, Path(args.review))
        out = Path(args.out) if args.out else S / "comparison.json"
    else:
        skill_dir = S / (args.skill_dir or f"skills-{args.depth}/dolios-product-docs")
        data = run(S, args.depth, skill_dir)
        out = Path(args.out) if args.out else S / f"compare-{args.depth}.json"
    out.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.assemble:
        for d in ("reference", "study_secondary"):
            print(d, json.dumps({a: data[d]["arms"][a]["summary"] for a in ("paste", "skill")}))
    else:
        print(json.dumps({a: data["arms"][a]["summary"] for a in ("paste", "skill")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
