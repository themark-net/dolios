#!/usr/bin/env python3
"""Two-arm comparison: plain doc paste vs distilled skill with on-demand chapter loading.

This is the script that produced the arm rows recorded in comparison.json.
It calls the local Ollama server on 127.0.0.1 only. Unit tests do not run it.

Scratch layout expected under the argument directory:
  questions.json                 the ten fixed questions
  docs/ARCHITECTURE.md, docs/DESIGN.md, docs/evaluation-framework.md
  skills/dolios-product-docs/    output of distill_skill.py
Output:
  compare/comparison.json        per-question answers, prompt tokens, correctness

Reproduce:
  python3 compare_arms.py "$DOLIOS_TMP/bts2"
"""
import json, re, sys, time, urllib.request
from pathlib import Path

def main() -> None:
    S = Path(sys.argv[1])
    MODEL = "qwen3.6:35b-32k"
    OPTS = {"temperature": 0, "seed": 7, "num_ctx": 32768, "num_predict": 1200}
    SKILL = S / "skills" / "dolios-product-docs"
    OUT = S / "compare"
    OUT.mkdir(exist_ok=True)
    Q = json.loads((S / "questions.json").read_text(encoding="utf-8"))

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

    docs = ""
    for f in ("ARCHITECTURE.md", "DESIGN.md", "evaluation-framework.md"):
        docs += f"=== {f} ===\n" + (S / "docs" / f).read_text(encoding="utf-8") + "\n"
    PASTE_SYS = ("Answer the question using only the Dolios documents below. Be brief: one to three sentences.\n\n" + docs)

    skill_md = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    chapters = {p.name[:4]: p for p in sorted((SKILL / "chapters").glob("ch*.md"))}
    index = "\n".join(f"{k}: chapters/{p.name}" for k, p in chapters.items())
    SKILL_SYS = ("You are answering questions with the dolios-product-docs skill. The skill's SKILL.md is below. "
                 "Chapter files are loaded on demand: if SKILL.md does not already answer the question, reply with exactly "
                 "one line 'LOAD: chNN' naming the single most relevant chapter, and nothing else. You may load at most two "
                 "chapters. Otherwise answer the question using only the skill content, briefly: one to three sentences.\n\n"
                 "Available chapters:\n" + index + "\n\n=== SKILL.md ===\n" + skill_md)

    results = {"model": MODEL, "options": dict(OPTS, think=False), "questions_sha256": None, "arms": {"paste": [], "skill": []}}
    import hashlib
    results["questions_sha256"] = hashlib.sha256((S / "questions.json").read_bytes()).hexdigest()

    for q in Q["questions"]:
        t0 = time.time()
        ans, pt, ot = chat([{"role": "system", "content": PASTE_SYS}, {"role": "user", "content": q["question"]}])
        results["arms"]["paste"].append({"id": q["id"], "answer": ans, "prompt_tokens": pt, "output_tokens": ot,
                                         "correct": score(q, ans), "elapsed_s": round(time.time() - t0, 1)})
        print("paste", q["id"], pt, score(q, ans), flush=True)

    for q in Q["questions"]:
        t0 = time.time()
        msgs = [{"role": "system", "content": SKILL_SYS}, {"role": "user", "content": q["question"]}]
        total_pt = 0; total_ot = 0; loaded = []; calls = 0
        while True:
            ans, pt, ot = chat(msgs)
            calls += 1; total_pt += pt; total_ot += ot
            m = re.fullmatch(r"\s*LOAD:\s*(ch\d\d)\s*", ans, re.I)
            if m and len(loaded) < 2 and m.group(1).lower() in chapters and m.group(1).lower() not in loaded:
                cid = m.group(1).lower(); loaded.append(cid)
                msgs.append({"role": "assistant", "content": ans})
                msgs.append({"role": "user", "content": f"=== {chapters[cid].name} ===\n" + chapters[cid].read_text(encoding="utf-8")
                             + "\nNow answer the original question, or load one more chapter with 'LOAD: chNN'."})
                continue
            if m:
                msgs.append({"role": "assistant", "content": ans})
                msgs.append({"role": "user", "content": "No more chapters can be loaded. Answer the original question now."})
                if calls < 4:
                    continue
            break
        results["arms"]["skill"].append({"id": q["id"], "answer": ans, "prompt_tokens": total_pt, "output_tokens": total_ot,
                                         "model_calls": calls, "chapters_loaded": loaded, "correct": score(q, ans),
                                         "elapsed_s": round(time.time() - t0, 1)})
        print("skill", q["id"], total_pt, loaded, score(q, ans), flush=True)

    for arm in ("paste", "skill"):
        rows = results["arms"][arm]
        pts = sorted(r["prompt_tokens"] for r in rows)
        results["arms"][arm + "_summary"] = {"correct": sum(r["correct"] for r in rows), "total": len(rows),
                                             "prompt_tokens_total": sum(pts), "prompt_tokens_median": pts[len(pts)//2]}
    (OUT / "comparison.json").write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in results.items() if k.endswith("_summary")}))


if __name__ == "__main__":
    main()
