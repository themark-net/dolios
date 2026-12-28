#!/usr/bin/env python3
"""Distill the extracted Dolios docs into one skill with the local model.

This is the script that produced the skill recorded under skill/. It follows
the upstream book-to-skill SKILL.md generation steps (7, 8, 9) for a technical
source at study depth, and writes only under the scratch directory given as
its argument. It calls the local Ollama server on 127.0.0.1 only. Unit tests
do not run it.

Scratch layout expected under the argument directory:
  upstream/SKILL.md   pinned book-to-skill checkout
  work/full_text.txt  extractor output for the three docs
Outputs:
  skills/dolios-product-docs/   the distilled skill
  distill/<call>.json           per-call token counts and raw output

Reproduce:
  python3 distill_skill.py "$DOLIOS_TMP/bts2"
"""
import json, os, re, sys, time, urllib.request
from pathlib import Path

def main() -> None:
    S = Path(sys.argv[1])
    MODEL = "qwen3.6:35b-32k"
    OPTS = {"temperature": 0, "seed": 7, "num_ctx": 32768, "num_predict": 6000}
    SKILL = S / "skills" / "dolios-product-docs"
    LOG = S / "distill"
    LOG.mkdir(exist_ok=True)

    def chat(messages, tag):
        body = {"model": MODEL, "think": False, "stream": False, "messages": messages, "options": OPTS}
        req = urllib.request.Request("http://127.0.0.1:11434/api/chat", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        t0 = time.time()
        with urllib.request.urlopen(req, timeout=1800) as r:
            d = json.loads(r.read())
        rec = {"tag": tag, "prompt_eval_count": d.get("prompt_eval_count"), "eval_count": d.get("eval_count"),
               "done_reason": d.get("done_reason"), "elapsed_s": round(time.time() - t0, 1),
               "content": d["message"].get("content", "")}
        (LOG / (tag + ".json")).write_text(json.dumps(rec, indent=2), encoding="utf-8")
        print(tag, rec["prompt_eval_count"], rec["eval_count"], rec["done_reason"], rec["elapsed_s"], flush=True)
        return rec

    upstream_skill = (S / "upstream" / "SKILL.md").read_text(encoding="utf-8")
    def section(start, end):
        return upstream_skill[upstream_skill.index(start):upstream_skill.index(end)]
    rules = section("## Quality Rules", "\n## ") if "\n## " in upstream_skill[upstream_skill.index("## Quality Rules")+5:] else upstream_skill[upstream_skill.index("## Quality Rules"):]
    step7 = section("## Step 7", "## Step 8")
    step8 = section("## Step 8", "## Step 9")
    step9 = section("## Step 9 —", "## Step 9.5")

    full = (S / "work" / "full_text.txt").read_text(encoding="utf-8")
    # Drop the SOURCE path lines (they carry scratch paths) and split by source.
    parts = {}
    cur = None
    for line in full.splitlines():
        m = re.match(r"SOURCE: (\S+)", line)
        if m:
            cur = m.group(1); parts[cur] = []
            continue
        if cur:
            parts[cur].append(line)
    parts = {k: "\n".join(v).strip() for k, v in parts.items()}
    chapters = [("ch01", "architecture", "ARCHITECTURE.md", "Architecture snapshot"),
                ("ch02", "design", "DESIGN.md", "Design: dolios"),
                ("ch03", "evaluation-framework", "evaluation-framework.md", "Evaluation Framework")]

    SYSTEM = ("You are the host agent executing the book-to-skill converter instructions. "
              "Follow them exactly. Output only the requested markdown file content, with no preamble.")

    (SKILL / "chapters").mkdir(parents=True, exist_ok=True)
    for cid, slug, fname, title in chapters:
        prompt = (f"BOOK_TYPE=technical, DEPTH=study. Source document: {fname}.\n\n"
                  f"Upstream instructions, Step 7:\n{step7}\n\nUpstream Quality Rules:\n{rules}\n\n"
                  f"Write chapters/{cid}-{slug}.md for this source. Use only facts stated in the source text.\n\n"
                  f"=== SOURCE TEXT ({fname}) ===\n{parts[fname]}\n=== END SOURCE TEXT ===")
        rec = chat([{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}], f"{cid}")
        (SKILL / "chapters" / f"{cid}-{slug}.md").write_text(rec["content"].strip() + "\n", encoding="utf-8")

    chap_text = "\n\n".join(f"=== chapters/{cid}-{slug}.md ===\n" + (SKILL / "chapters" / f"{cid}-{slug}.md").read_text(encoding="utf-8")
                             for cid, slug, _, _ in chapters)
    for name in ("glossary.md", "patterns.md", "cheatsheet.md"):
        prompt = (f"Upstream instructions, Step 8:\n{step8}\n\nUpstream Quality Rules:\n{rules}\n\n"
                  f"Write only {name}. Use only facts stated in the source text.\n\n"
                  f"=== CHAPTER FILES ===\n{chap_text}\n=== END CHAPTER FILES ===\n\n"
                  f"=== SOURCE TEXT ===\n" + "\n\n".join(parts.values()) + "\n=== END SOURCE TEXT ===")
        rec = chat([{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}], name[:-3])
        (SKILL / name).write_text(rec["content"].strip() + "\n", encoding="utf-8")

    support = "\n\n".join(f"=== {n} ===\n" + (SKILL / n).read_text(encoding="utf-8") for n in ("glossary.md", "patterns.md", "cheatsheet.md"))
    prompt = (f"Upstream instructions, Step 9:\n{step9}\n\nUpstream Quality Rules:\n{rules}\n\n"
              "The skill name is dolios-product-docs. The sources are the Dolios product docs ARCHITECTURE.md, DESIGN.md, "
              "and evaluation-framework.md, mapped to ch01, ch02, ch03. Use 2026-12-28 as the Generated date. "
              "Use only facts stated in the chapter files.\n\n"
              f"=== CHAPTER FILES ===\n{chap_text}\n=== END CHAPTER FILES ===\n\n{support}")
    rec = chat([{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}], "skill")
    (SKILL / "SKILL.md").write_text(rec["content"].strip() + "\n", encoding="utf-8")
    for p in sorted(SKILL.rglob("*")):
        if p.is_file():
            print(p.relative_to(SKILL), p.stat().st_size)


if __name__ == "__main__":
    main()
