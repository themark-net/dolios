#!/usr/bin/env python3
"""Dolios free-tier provider status, secure key storage, local-first completion, and research CLI."""
from __future__ import annotations

import argparse
import getpass
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dolioslib import free_tier_providers as free  # noqa: E402
from dolioslib import key_store  # noqa: E402


def _prompt_secret(prompt: str) -> str:
    """Read a secret with a masked prompt. Never echoes the value."""
    return getpass.getpass(prompt)


def _read_secret_arg(args) -> str:
    if getattr(args, "from_stdin", False):
        return sys.stdin.read(key_store.MAX_KEY_BYTES + 2)
    if getattr(args, "from_file", None):
        path = Path(args.from_file).expanduser()
        try:
            with open(path, "rb") as handle:
                data = handle.read(key_store.MAX_KEY_BYTES + 2)
        except OSError:
            raise key_store.KeyStoreError("cannot read the file named by --from-file") from None
        return data.decode("utf-8", "replace") if _decodable(data) else _bad_encoding()
    if not sys.stdin.isatty():
        raise key_store.KeyStoreError(
            "no terminal for a hidden prompt; pipe the key with --from-stdin or use --from-file PATH")
    return _prompt_secret(f"Paste the {args.provider} API key (input hidden): ")


def _decodable(data: bytes) -> bool:
    try:
        data.decode("utf-8")
        return True
    except UnicodeError:
        return False


def _bad_encoding():
    raise key_store.KeyStoreError("key file is not valid UTF-8")


def _print_status(report: dict) -> None:
    d = report["directory"]
    state = "not created yet" if not d.get("exists") else ("ok" if d["ok"] else "PROBLEM")
    mode = f", mode {d['mode']}" if d.get("mode") else ""
    print(f"Key store: {report['key_dir']} ({state}{mode})")
    for problem in d.get("problems", []):
        print(f"  problem: {problem}")
    if d.get("fix"):
        print(f"  fix: {d['fix']}")
    if not d.get("exists") and d["ok"]:
        print("  It is created automatically by: python3 scripts/free_tier.py keys setup")
    for provider, row in report["providers"].items():
        if row["configured"]:
            where = f" ({row['location']})" if row.get("location") else ""
            print(f"  {provider:<11} set      from {row['source']}{where}")
        else:
            print(f"  {provider:<11} not set  {row.get('problem', '')}")
            if row.get("fix"):
                print(f"  {'':<11} fix: {row['fix']}")


def _print_doctor(report: dict) -> None:
    print(f"Key store: {report['key_dir']}")
    for item in report["fixed"]:
        print(f"  fixed: {item}")
    for row in report["files"]:
        mark = "ok" if row["ok"] else "PROBLEM"
        print(f"  {row['provider']:<11} {mark:<8} mode {row['mode']}  {row['location']}")
    for provider, env in report["env"].items():
        notes = []
        if env["env_set"]:
            notes.append("environment variable set (overrides stored key)")
        if env["file_env_set"]:
            notes.append("key-file environment variable set")
        if notes:
            print(f"  {provider:<11} {'; '.join(notes)}")
    if report["ok"]:
        print("No security problems found.")
        return
    for finding in report["findings"]:
        print(f"  problem: {finding['where']}: {finding['problem']}")
        if finding.get("fix"):
            print(f"    fix: {finding['fix']}")
    if any(f.get("fixable") for f in report["findings"]):
        print("Run: python3 scripts/free_tier.py keys doctor --fix")


def _setup(args) -> int:
    if not sys.stdin.isatty():
        print("keys setup needs a terminal for hidden prompts; use: keys set <provider> --from-stdin", file=sys.stderr)
        return 1
    directory = key_store.ensure_dir(args.key_dir, fix_perms=True)
    print(f"Dolios key setup. Keys are stored in {key_store.display_path(directory)} (owner-only).")
    print("Paste each key at the hidden prompt. Press Enter to skip or keep the current key.")
    for provider in free.PROVIDERS:
        found = key_store.locate_key(provider, args.key_dir)
        current = "already set" if "value" in found else "not set"
        value = _prompt_secret(f"{provider} [{current}]: ").strip()
        if not value:
            print(f"  {provider}: kept ({current})" if "value" in found else f"  {provider}: skipped")
            continue
        key_store.set_key(provider, value, args.key_dir)
        print(f"  {provider}: saved")
    report = key_store.status(free.PROVIDERS, args.key_dir)
    _print_status(report)
    if args.verify:
        code, result = _health(list(free.PROVIDERS))
        for provider, row in result.items():
            print(f"  {provider:<11} live check {'ok' if row['ok'] else 'FAILED: ' + row.get('error', '')}")
        return code
    return 0


def _keys(args) -> int:
    key_dir = getattr(args, "key_dir", None)
    as_json = getattr(args, "json", False)
    try:
        if args.keys_cmd == "init":
            directory = key_store.ensure_dir(key_dir, fix_perms=True)
            mode = oct(directory.stat().st_mode & 0o777)
            result = {"key_dir": key_store.display_path(directory), "mode": mode, "ready": True}
            if not as_json:
                print(f"Key store ready: {result['key_dir']} (mode {mode})")
                return 0
        elif args.keys_cmd == "set":
            key_store.validate_provider(args.provider)
            value = _read_secret_arg(args)
            path = key_store.set_key(args.provider, value, key_dir)
            result = {"provider": args.provider, "saved": True, "location": key_store.display_path(path)}
            if not as_json:
                print(f"Saved {args.provider} key to {result['location']} (mode 0600).")
                return 0
        elif args.keys_cmd == "unset":
            removed = key_store.unset_key(args.provider, key_dir)
            result = {"provider": args.provider, "removed": removed}
            if not as_json:
                print(f"Removed {args.provider} key." if removed else f"No stored {args.provider} key to remove.")
                return 0
        elif args.keys_cmd == "status":
            result = key_store.status(free.PROVIDERS, key_dir)
            if not as_json:
                _print_status(result)
                return 0
        elif args.keys_cmd == "doctor":
            result = key_store.doctor(free.PROVIDERS, key_dir, fix=args.fix)
            code = 0 if result["ok"] else 1
            if not as_json:
                _print_doctor(result)
                return code
            print(json.dumps(result, indent=2, sort_keys=True))
            return code
        elif args.keys_cmd == "setup":
            return _setup(args)
        else:
            raise key_store.KeyStoreError("unknown keys command")
    except key_store.KeyStoreError as exc:
        print(str(exc), file=sys.stderr)
        if exc.fix:
            print(f"fix: {exc.fix}", file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        print("cancelled", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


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

    keys = sub.add_parser("keys", help="manage securely stored provider keys")
    ksub = keys.add_subparsers(dest="keys_cmd", required=True)

    def key_dir_arg(p):
        p.add_argument("--key-dir", help="key directory (default: $DOLIOS_KEY_DIR or ~/.config/dolios/keys)")

    k_setup = ksub.add_parser("setup", help="guided setup: paste each key at a hidden prompt")
    key_dir_arg(k_setup)
    k_setup.add_argument("--verify", action="store_true", help="run a live check of each provider afterwards")
    k_init = ksub.add_parser("init", help="create the key directory with mode 0700")
    key_dir_arg(k_init)
    k_init.add_argument("--fix-perms", action="store_true", help="tighten an existing directory to 0700")
    k_init.add_argument("--json", action="store_true")
    k_set = ksub.add_parser("set", help="store one key (hidden prompt by default)")
    k_set.add_argument("provider", help="provider name, e.g. openrouter, cohere, tavily")
    src = k_set.add_mutually_exclusive_group()
    src.add_argument("--from-stdin", action="store_true", help="read the key from stdin")
    src.add_argument("--from-file", metavar="PATH", help="read the key from a file")
    key_dir_arg(k_set)
    k_set.add_argument("--json", action="store_true")
    k_unset = ksub.add_parser("unset", help="remove one stored key")
    k_unset.add_argument("provider")
    key_dir_arg(k_unset)
    k_unset.add_argument("--json", action="store_true")
    k_status = ksub.add_parser("status", help="show which keys are set and where they load from")
    key_dir_arg(k_status)
    k_status.add_argument("--json", action="store_true")
    k_doctor = ksub.add_parser("doctor", help="check key-store permissions and report fixes")
    key_dir_arg(k_doctor)
    k_doctor.add_argument("--fix", action="store_true", help="repair safe permission problems")
    k_doctor.add_argument("--json", action="store_true")

    args, extras = parser.parse_known_args(argv)
    if extras:
        # Never echo unexpected arguments: one of them could be a pasted secret.
        if args.cmd == "keys":
            print("unexpected extra argument (keys are never passed on the command line; "
                  "use the hidden prompt, --from-stdin, or --from-file)", file=sys.stderr)
        else:
            print("unexpected extra argument", file=sys.stderr)
        return 2
    if args.cmd == "keys":
        return _keys(args)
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
