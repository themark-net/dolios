#!/usr/bin/env python3
"""Match a GitHub URL, repo, name, or local directory to an existing catalog row.

Same input prints the same line. A duplicate does not write a card.
--write-card creates one card through dolioslib.stage_registry.write_tool
when the input is new. integration_stage stays I0.

Evidence comes from the input, and only when it is actually there:
the repo URL, a license when a local tree states one, a pin SHA from a
commit URL, an owner/repo@SHA, or a local git HEAD, and one README claim
from a local tree. No network. tier_ceiling is I1 when that list is
non-empty, so catalog_apply_verdict.py can allow I1. A bare name stays
evidence [] and tier_ceiling I0. This script does not invent evidence
and does not raise integration_stage.

A source that only has an intake entry (sources/entries/NNN-*.md) and no
card is still a duplicate, but --write-card then writes its I0 card from
that entry: name from the entry title, the entry path, and the pin and
license the entry's URL line records. Prints card <slug> <entry>. A
second run finds the card and prints duplicate.

Prints one line:
  new <slug>
  duplicate <slug> <match>
  card <slug> <entry>
"""
from __future__ import annotations

import argparse
from urllib.parse import unquote
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dolioslib.stage_registry import slug_for, write_tool  # noqa: E402

GITHUB_RE = re.compile(
    r"github\.com[:/](?P<owner>[A-Za-z0-9_.-]+)/(?P<repo>[A-Za-z0-9_.-]+)",
    re.IGNORECASE,
)
_COMMIT_SHA = re.compile(r"/(?:commit|tree)/([0-9a-fA-F]{7,40})(?:/|[?#]|$)")
_AT_SHA = re.compile(r"@([0-9a-fA-F]{7,40})$")
_SHA = re.compile(r"^[0-9a-f]{7,40}$")
_SPDX = re.compile(r"SPDX-License-Identifier:\s*([A-Za-z0-9.+-]+)", re.IGNORECASE)
_LICENSE_NAMES = ("LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING", "COPYING.md")
_README_NAMES = ("README.md", "README.rst", "README.txt", "README")
_LICENSE_LINE = {
    "mit": "MIT",
    "apache-2.0": "Apache-2.0",
    "apache 2.0": "Apache-2.0",
    "bsd-2-clause": "BSD-2-Clause",
    "bsd-3-clause": "BSD-3-Clause",
    "gpl-2.0": "GPL-2.0",
    "gpl-3.0": "GPL-3.0",
    "gpl-3.0-only": "GPL-3.0-only",
    "agpl-3.0": "AGPL-3.0",
    "agpl-3.0-only": "AGPL-3.0-only",
    "mpl-2.0": "MPL-2.0",
    "isc": "ISC",
    "unlicense": "Unlicense",
    "lgpl-2.1": "LGPL-2.1",
    "lgpl-3.0": "LGPL-3.0",
    "0bsd": "0BSD",
    "cc0-1.0": "CC0-1.0",
    "bsl-1.0": "BSL-1.0",
}
# Longer, more specific phrases first. A short MIT grant line is last.
_LICENSE_PHRASES = (
    ("AGPL-3.0", ("GNU AFFERO GENERAL PUBLIC LICENSE",)),
    ("Apache-2.0", ("Apache License",)),
    ("LGPL-3.0", ("GNU LESSER GENERAL PUBLIC LICENSE",)),
    ("GPL-3.0", ("GNU GENERAL PUBLIC LICENSE",)),
    ("MPL-2.0", ("Mozilla Public License",)),
    ("BSD-3-Clause", ("BSD 3-Clause", "Neither the name of the copyright holder")),
    ("BSD-2-Clause", ("BSD 2-Clause",)),
    ("ISC", ("ISC License",)),
    ("MIT", ("MIT License", "Permission is hereby granted, free of charge")),
    ("Unlicense", ("This is free and unencumbered software",)),
    ("CC0-1.0", ("CC0 1.0 Universal",)),
)


def _norm_repo(repo: str) -> str:
    text = repo.strip()
    if text.lower().endswith(".git"):
        text = text[:-4]
    return text


def _plain(text: str) -> str:
    return text.replace("\u2014", "-").replace("\u2013", "-")


def _github_of(value: object) -> str:
    if not isinstance(value, str):
        return ""
    match = GITHUB_RE.search(value)
    if not match:
        return ""
    return f"{match.group('owner')}/{_norm_repo(match.group('repo'))}".lower()


def _github_url(repo: str) -> str:
    if repo.count("/") != 1:
        return ""
    owner, name = repo.split("/", 1)
    if not owner or not name:
        return ""
    return f"https://github.com/{owner}/{name}"


def _strip_pin(text: str) -> tuple[str, str]:
    """Return the source without a trailing @SHA, plus a commit SHA when present."""
    match = _COMMIT_SHA.search(text)
    if match:
        return text, match.group(1).lower()
    match = _AT_SHA.search(text)
    if match:
        return text[: match.start()], match.group(1).lower()
    return text, ""


def _parse_text(text: str) -> tuple[str, str]:
    """Return (slug, owner/repo or empty) for a string that is not a local directory."""
    match = GITHUB_RE.search(text)
    if match:
        owner = match.group("owner")
        repo = _norm_repo(match.group("repo"))
        return slug_for(repo), f"{owner}/{repo}".lower()
    if "/" in text and " " not in text and not text.startswith("http"):
        owner, repo = text.split("/", 1)
        repo = _norm_repo(repo)
        return slug_for(repo), f"{owner}/{repo}".lower()
    return slug_for(text), ""


def _local_tree(source: str, root: Path | None) -> Path | None:
    text = source.strip()
    if not text or "://" in text or text.startswith("git@"):
        return None
    candidates = [Path(text).expanduser()]
    if root is not None and not Path(text).is_absolute():
        candidates.append(root / text)
    for path in candidates:
        try:
            if path.is_dir():
                return path.resolve()
        except OSError:
            continue
    return None


def _git(local: Path, *args: str) -> str:
    if not (local / ".git").exists():
        return ""
    try:
        proc = subprocess.run(
            ["git", "-C", str(local), *args],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if proc.returncode != 0:
        return ""
    return proc.stdout.strip()


def _remote_repo(local: Path) -> str:
    return _github_of(_git(local, "remote", "get-url", "origin"))


def _head_sha(local: Path) -> str:
    sha = _git(local, "rev-parse", "HEAD").lower()
    if _SHA.fullmatch(sha):
        return sha
    return ""


def _read_text(path: Path, limit: int = 8192) -> str:
    if not path.is_file():
        return ""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            return handle.read(limit)
    except OSError:
        return ""


def _known_license(text: str) -> str:
    if not text:
        return ""
    match = _SPDX.search(text)
    if match:
        return match.group(1)
    first = ""
    for raw in text.splitlines():
        if raw.strip():
            first = raw.strip()
            break
    mapped = _LICENSE_LINE.get(first.lower())
    if mapped:
        return mapped
    head = text[:4000]
    for name, needles in _LICENSE_PHRASES:
        if any(needle in head for needle in needles):
            return name
    return ""


def _license_of(local: Path) -> str:
    for name in _LICENSE_NAMES:
        found = _known_license(_read_text(local / name))
        if found:
            return found
    return ""


def _instruction_like(text: str) -> bool:
    from dolioslib.untrusted_text import find_instruction_like

    return bool(find_instruction_like(text))


def _neutral(text: str) -> str:
    from dolioslib.untrusted_text import neutralize

    return " ".join(neutralize(text, max_len=400).split())


def _readme_claim(text: str) -> str:
    if not text:
        return ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("<", "![", "[!")):
            continue
        line = line.lstrip("#").strip().strip("`*_")
        line = _plain(line).replace("/", " ").replace("\\", " ")
        line = " ".join(line.split())
        if line:
            # The claim lands in card evidence that lanes and triage read later.
            # Instruction-like text is withheld, not paraphrased (data only).
            if _instruction_like(raw) or _instruction_like(line):
                return ""
            return _neutral(line)[:160]
    return ""


def _readme_of(local: Path) -> str:
    for name in _README_NAMES:
        claim = _readme_claim(_read_text(local / name))
        if claim:
            return claim
    return ""


def _i1(item: str) -> str:
    """Keep an evidence string the ceiling rule ranks as I1. Drop the rest.

    Rank comes from catalog_apply_verdict.classify_item. This does not
    change that rule and does not invent a higher rank.
    """
    from scripts.catalog_apply_verdict import classify_item

    text = " ".join(_plain(item).split())
    if not text:
        return ""
    rank, _kind = classify_item(text)
    if rank == 1:
        return text
    flat = " ".join(text.replace("/", " ").replace("\\", " ").split())
    if not flat or flat == text:
        return ""
    rank, _kind = classify_item(flat)
    if rank == 1:
        return flat
    return ""


def _add_evidence(items: list[str], item: str) -> None:
    safe = _i1(item)
    if safe and safe not in items:
        items.append(safe)


def intake_facts(source: str, root: Path | None = None) -> dict:
    """Slug, repo, and the evidence the source actually contains."""
    text = source.strip()
    local = _local_tree(text, root)
    pin = ""
    license_id = ""
    readme = ""
    if local is not None:
        slug = slug_for(local.name)
        repo = _remote_repo(local)
        pin = _head_sha(local)
        license_id = _license_of(local)
        readme = _readme_of(local)
    else:
        body, pin = _strip_pin(text)
        if pin and not _SHA.fullmatch(pin):
            pin = ""
        slug, repo = _parse_text(body)
    github = _github_url(repo)
    evidence: list[str] = []
    if github:
        _add_evidence(evidence, github)
    if license_id:
        _add_evidence(evidence, f"license:{license_id}")
    if pin:
        _add_evidence(evidence, f"pin:{pin}")
    if readme:
        _add_evidence(evidence, f"readme: {readme}")
    return {
        "slug": slug,
        "repo": repo,
        "github": github,
        "license": license_id,
        "pin": pin,
        "evidence": evidence,
    }


def parse_source(source: str, root: Path | None = None) -> tuple[str, str]:
    """Return (slug, normalized owner/repo or empty)."""
    facts = intake_facts(source, root)
    return facts["slug"], facts["repo"]


_URL_FIELDS = ("source", "github", "catalog_github", "homepage", "url", "huggingface")
_EVIDENCE_URL = re.compile(r"^(?:[a-z_]+:)?(https?://\S+)$", re.IGNORECASE)


def _card_urls(data: dict) -> set[str]:
    from dolioslib.free_tier_providers import normalize_http_url

    found = set()
    for key in _URL_FIELDS:
        found.add(normalize_http_url(data.get(key)))
    evidence = data.get("evidence")
    if isinstance(evidence, list):
        for item in evidence:
            if isinstance(item, str):
                match = _EVIDENCE_URL.match(item.strip())
                if match:
                    found.add(normalize_http_url(match.group(1)))
    found.discard("")
    return found


def find_url_duplicate(root: Path, source: str) -> tuple[str, str] | None:
    """Match an incoming http(s) URL against URL fields recorded on stage cards."""
    from dolioslib.free_tier_providers import normalize_http_url

    key = normalize_http_url(source)
    if not key:
        return None
    stages = root / "data" / "stages"
    if not stages.is_dir():
        return None
    for path in sorted(stages.glob("*.json")):
        if path.name.startswith("_"):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        if isinstance(data, dict) and key in _card_urls(data):
            return path.stem, path.relative_to(root).as_posix()
    return None


def find_duplicate(root: Path, source: str, facts: dict | None = None) -> tuple[str, str] | None:
    facts = intake_facts(source, root) if facts is None else facts
    slug, repo = facts["slug"], facts["repo"]
    if not slug:
        return None
    stages = root / "data" / "stages"
    card = stages / f"{slug}.json"
    if card.is_file():
        return slug, card.relative_to(root).as_posix()
    by_url = find_url_duplicate(root, source)
    if by_url:
        return by_url
    if stages.is_dir() and repo:
        for path in sorted(stages.glob("*.json")):
            if path.name.startswith("_"):
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError):
                continue
            if isinstance(data, dict) and _github_of(data.get("github")) == repo:
                return path.stem, path.relative_to(root).as_posix()
    entries = root / "sources" / "entries"
    if entries.is_dir():
        named = sorted(entries.glob(f"*-{slug}.md"))
        if named:
            return slug, named[0].relative_to(root).as_posix()
        if repo:
            needle = f"github.com/{repo}".lower()
            for path in sorted(entries.glob("*.md")):
                try:
                    text = path.read_text(encoding="utf-8", errors="replace").lower()
                except OSError:
                    continue
                if needle in text:
                    return slug, path.relative_to(root).as_posix()
    posts = root / "sources" / "x-posts.md"
    if repo and posts.is_file():
        try:
            text = posts.read_text(encoding="utf-8", errors="replace").lower()
        except OSError:
            text = ""
        if f"github.com/{repo}" in text:
            return slug, "sources/x-posts.md"
    return None


# Secret-like query or fragment parameter names. A name is secret when any
# token of it (split on "_", after percent-decoding, lowercasing, and
# treating "-", "." and "_" alike) is one of these.
_SECRET_PARAM_TOKENS = frozenset({
    "key", "apikey", "token", "secret", "password", "passwd", "pwd",
    "auth", "sig", "signature", "jwt", "cred", "credential", "credentials",
    "session", "bearer", "cookie",
})
# One scheme separator character, literal or percent-encoded (possibly
# repeatedly): ":", "/", "\\", "%3A", "%2F", "%5C", "%253A", ...
_SEP_ATOM = r"(?::|/|\\|%(?:25)*(?:3a|2f|5c))"
# Start of an http(s) URL, well-formed or malformed ("https:/",
# "HTTPS:\\/\\/", "https\\://", "https%3A%2F%2F"), or a scheme-relative
# "//" URL.
_URL_START = r"(?:https?" + _SEP_ATOM + r"+|//)"
_URL_LIKE = re.compile(r"(?i)" + _URL_START)
# URL start followed by userinfo ending in "@". The userinfo class stops at
# "/", "?", "#" and whitespace, so it never crosses into the path.
_USERINFO_AFTER_URL_START = re.compile(
    r"(?i)(" + _URL_START + r")([^\s<>\"'/?#]*@)"
)
_PARAM_SEP = re.compile(r"([&;])")


def _is_secret_param(name: str) -> bool:
    key = name
    for _ in range(5):
        decoded = unquote(key)
        if decoded == key:
            break
        key = decoded
    key = key.strip().lower().replace("-", "_").replace(".", "_")
    return any(token in _SECRET_PARAM_TOKENS for token in key.split("_"))


def _drop_secret_params(query: str) -> str:
    """Drop secret-named parameters ("&"- or ";"-separated); keep the rest as-is."""
    if not query:
        return query
    tokens = _PARAM_SEP.split(query)
    parts, seps = tokens[0::2], tokens[1::2]
    kept = [i for i, part in enumerate(parts) if not _is_secret_param(part.split("=", 1)[0])]
    if len(kept) == len(parts):
        return query
    out = []
    for n, i in enumerate(kept):
        if n:
            out.append(seps[i - 1])
        out.append(parts[i])
    return "".join(out)


def _sanitize_query_and_fragment(text: str) -> str:
    base, hash_sep, fragment = text.partition("#")
    head, q_sep, query = base.partition("?")
    if q_sep:
        query = _drop_secret_params(query)
        base = head + (("?" + query) if query else "")
    if hash_sep:
        if "?" in fragment:
            # Hash route such as "#/route?access_token=...".
            route, _, frag_query = fragment.partition("?")
            frag_query = _drop_secret_params(frag_query)
            fragment = route + (("?" + frag_query) if frag_query else "")
        elif "=" in fragment:
            fragment = _drop_secret_params(fragment)
        if not fragment:
            hash_sep = ""
    return base + hash_sep + fragment


def sanitize_source_url(text: object) -> str:
    """Remove URL credentials and secret query/fragment parameters from a source.

    Well-formed and malformed credentialed http(s) URLs lose their
    "user[:password]@", including backslash-escaped separators
    ("https\\\\://"), percent-encoded separators ("https%3A%2F%2F"), and
    URLs glued to a preceding word or written scheme-relative. On any
    URL-like text, query parameters and fragment parameters (including
    hash-route queries such as "#/route?access_token=...") whose name looks
    like a secret (api_key, x-api-key, token, jwt, sig, ...) are dropped,
    while benign parameters such as "?v=1" or "?tab=docs" stay. Text that is
    not a URL is returned unchanged. Non-string input returns "".
    """
    if not isinstance(text, str):
        return ""
    from dolioslib.free_tier_providers import strip_url_userinfo

    out = strip_url_userinfo(text)
    if "@" in out:
        out = _USERINFO_AFTER_URL_START.sub(lambda m: m.group(1), out)
    if ("?" in out or "#" in out) and _URL_LIKE.search(out):
        lead = out[: len(out) - len(out.lstrip())]
        trail = out[len(out.rstrip()):]
        core = out.strip()
        out = lead + _sanitize_query_and_fragment(core) + trail
    return out


def _hosted_source(source: str) -> str:
    """Sanitized incoming http(s) URL for a new card's source, or "" if not one.

    URL userinfo is removed first. If credentials still remain in the
    authority (an unusual form the stripper does not recognize), nothing is
    returned, so credentials are never written to a card.
    """
    from urllib.parse import urlsplit

    text = sanitize_source_url(source).strip() if isinstance(source, str) else ""
    if not re.match(r"(?i)^https?://", text):
        return ""
    try:
        parts = urlsplit(text)
        if not parts.hostname or parts.username is not None or parts.password is not None:
            return ""
    except ValueError:
        return ""
    authority = text.split("://", 1)[1]
    for sep in "/?#":
        authority = authority.split(sep, 1)[0]
    if "@" in authority:
        return ""
    return text


def _i0_card(facts: dict) -> dict:
    evidence = list(facts["evidence"])
    card = {
        "integration_stage": "I0",
        "uses": "",
        "features": [],
        "potential": "ambiguous",
        "non_goals": ["raised without a verdict"],
        "next_gate": "eval",
        "evidence": evidence,
        "tier_ceiling": "I1" if evidence else "I0",
        "risk_class": "none",
    }
    if facts["github"]:
        card["github"] = facts["github"]
    if facts["license"]:
        card["license"] = facts["license"]
    if facts["pin"]:
        card["pin"] = facts["pin"]
    return card


_ENTRY_TITLE = re.compile(r"^#+\s*Entry\s+\d+:\s*([^:]+?)\s*:", re.M)
_ENTRY_PIN = re.compile(r"commit\s+`([0-9a-f]{40})`")
_ENTRY_LICENSE = re.compile(r"^- \*\*URL\*\*:\s*\S+\s*\(([A-Za-z0-9.+-]+)[,)]", re.M)


def entry_card(root: Path, entry_rel: str, facts: dict) -> tuple[str, dict] | None:
    """(name, I0 card) built from an intake entry, or None without a title."""
    try:
        text = (root / entry_rel).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    title = _ENTRY_TITLE.search(text)
    if not title:
        return None
    merged = dict(facts)
    merged["evidence"] = list(facts["evidence"])
    if not merged["pin"]:
        pin = _ENTRY_PIN.search(text)
        merged["pin"] = pin.group(1) if pin else ""
        if merged["pin"]:
            _add_evidence(merged["evidence"], f"pin:{merged['pin']}")
    if not merged["license"]:
        lic = _ENTRY_LICENSE.search(text)
        merged["license"] = lic.group(1) if lic else ""
    _add_evidence(merged["evidence"], f"entry:{entry_rel}")
    return title.group(1).strip(), _i0_card(merged)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Match a source to an existing card, entry, or X post.")
    parser.add_argument("source", help="GitHub URL, owner/repo, name, or local directory.")
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--write-card", action="store_true", help="Create an I0 card when the source is new.")
    parser.add_argument("--web-search", action="store_true",
                        help="Print one basic Tavily search as untrusted discovery context on stderr.")
    parser.add_argument("--rerank", action="store_true",
                        help="Rerank --web-search results with Cohere (non-commercial evaluation only).")
    args = parser.parse_args(argv)
    if args.rerank and not args.web_search:
        parser.error("--rerank requires --web-search")
    root = Path(args.root).expanduser().resolve()
    # URL credentials (well-formed or malformed) and secret query or fragment
    # parameters must not reach the slug, stdout, stderr, or the written card.
    # Work from the sanitized source from here on.
    safe_input = sanitize_source_url(args.source)
    if safe_input != args.source:
        args.source = safe_input
    facts = intake_facts(args.source, root)
    if not facts["slug"]:
        sys.stderr.write("empty slug\n")
        return 1
    found = find_duplicate(root, args.source, facts)
    if args.web_search:
        from dolioslib import free_tier_providers as free

        # Never send a local filesystem path to a hosted search provider.
        # A URL input is searched by its host or GitHub repo, not its mangled slug.
        # URL credentials are removed before any query or fallback slug is built.
        safe_source = free.strip_url_userinfo(args.source).strip()
        if free.normalize_http_url(safe_source):
            query = free.anchored_search_query("", safe_source)
        elif safe_source != args.source.strip():
            safe_slug = slug_for(safe_source) if "://" in safe_source else (facts["github"] or "")
            query = free.anchored_search_query(facts["github"] or safe_slug)
        else:
            query = free.anchored_search_query(facts["github"] or facts["slug"])
        query = query[:400]
        if not query:
            sys.stderr.write("no safe web-search query\n")
            return 1
        try:
            research = free.tavily_search(query)
            research["query"] = query
            if args.rerank and research["results"]:
                docs = [(r["title"] + "\n" + r["content"]).strip() or r["url"]
                        for r in research["results"]]
                ranked = free.cohere_rerank(query, docs)
                research["results"] = [
                    {**research["results"][r["index"]], "relevance_score": r["relevance_score"]}
                    for r in ranked["results"]
                ]
                research["reranked_by"] = "cohere"
                research["rerank_model"] = ranked.get("model", free.COHERE_RERANK_MODEL)
        except free.ProviderError as exc:
            sys.stderr.write(str(exc) + "\n")
            return 1
        sys.stderr.write(json.dumps({"research": research}, ensure_ascii=False, sort_keys=True) + "\n")
    if found:
        if args.write_card and found[1].startswith("sources/entries/"):
            built = entry_card(root, found[1], facts)
            if built is not None:
                name, card = built
                dest = write_tool(root, name, card)
                print(f"card {dest.stem} {found[1]}")
                return 0
        print(f"duplicate {found[0]} {found[1]}")
        return 0
    if args.write_card:
        card = _i0_card(facts)
        hosted = _hosted_source(args.source)
        if hosted:
            # Record the sanitized URL so the same hosted URL is a duplicate next time.
            card["source"] = hosted
        write_tool(root, facts["slug"], card)
    print(f"new {facts['slug']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
