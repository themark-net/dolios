#!/usr/bin/env python3
"""Dolios free-tier provider status, local-first completion, and research CLI."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dolioslib import free_tier_providers as free  # noqa: E402


def _health(providers: list[str]) -> tuple[int, dict]:
    results = {}
    failed = False
    for provider in providers:
        try:
            if provider == "openrouter":
                result = free.openrouter_chat("Reply with a short greeting from Dolios.")
            elif provider == "cohere":
                result = free.cohere_rerank(
                    "local-first agent tools",
                    ["A local-first runtime for AI agents.", "A recipe for vegetable soup."],
                )
            else:
                result = free.tavily_search("Ollama local language models documentation", max_results=3)
            results[provider] = {"ok": True, **result}
        except free.ProviderError as exc:
            failed = True
            results[provider] = {"ok": False, "error": str(exc)}
    return (1 if failed else 0), results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="check credential configuration offline")
    health = sub.add_parser("health", help="make one live request per selected provider (uses free quota)")
    health.add_argument("--provider", choices=(*free.PROVIDERS, "all"), default="all")

    ask = sub.add_parser("ask", help="ask local models first; optionally fall back to free OpenRouter")
    ask.add_argument("prompt", help="public text, or - to read stdin")
    ask.add_argument("--free-tier-fallback", action="store_true")
    ask.add_argument("--local-model")

    second = sub.add_parser("second-opinion", help="request an advisory hosted answer about public data")
    second.add_argument("prompt", help="public text, or - to read stdin")
    second.add_argument("--provider", choices=("openrouter", "cohere"), default="openrouter")
    second.add_argument("--model", help="optional provider model; OpenRouter accepts free models only")

    search = sub.add_parser("search", help="search public web and documentation with Tavily (one credit)")
    search.add_argument("query")
    search.add_argument("--max-results", type=int, default=5)
    search.add_argument("--rerank", action="store_true", help="rerank results with Cohere")

    rerank = sub.add_parser("rerank", help="rerank public documents with Cohere")
    rerank.add_argument("query")
    rerank.add_argument("--documents", required=True, help="JSON file containing a list of strings")
    rerank.add_argument("--top-n", type=int)

    args = parser.parse_args(argv)
    code = 0
    try:
        if args.cmd == "status":
            result = free.status()
            code = 0 if all(v["configured"] for v in result.values()) else 1
        elif args.cmd == "health":
            providers = list(free.PROVIDERS) if args.provider == "all" else [args.provider]
            code, result = _health(providers)
        elif args.cmd in ("ask", "second-opinion"):
            raw = sys.stdin.read(60001) if args.prompt == "-" else args.prompt
            prompt = free.data_prompt(
                "Answer the user's question about the following public data.",
                raw, "cli",
            )
            if args.cmd == "ask":
                result = free.local_first(
                    prompt, allow_free_fallback=args.free_tier_fallback, model=args.local_model,
                )
            elif args.provider == "openrouter":
                result = free.openrouter_chat(prompt, model=args.model)
            else:
                result = free.cohere_chat(prompt, model=args.model or free.COHERE_CHAT_MODEL)
        elif args.cmd == "search":
            result = free.tavily_search(args.query, max_results=args.max_results)
            if args.rerank and result["results"]:
                docs = [(r["title"] + "\n" + r["content"]).strip() or r["url"]
                        for r in result["results"]]
                ranked = free.cohere_rerank(args.query, docs)
                result["results"] = [
                    {**result["results"][r["index"]], "relevance_score": r["relevance_score"]}
                    for r in ranked["results"]
                ]
        else:
            try:
                docs = json.loads(Path(args.documents).read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError):
                raise free.ProviderError("cannot read documents JSON file") from None
            result = free.cohere_rerank(args.query, docs, top_n=args.top_n)
    except free.ProviderError as exc:
        message = free.scrub(str(exc), free._known_keys())
        print(message, file=sys.stderr)
        return 1
    print(json.dumps(free.scrub(result, free._known_keys()), indent=2, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
