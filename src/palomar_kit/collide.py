"""`palomar-kit collide`: the three prior-work checks before you start a formalization.

1. Palomar Registry: `data.palomar-registry.org/api/v1/results?q=…`
2. formal-conjectures: pull requests and issues mentioning the terms (via `gh`)
3. Aggregators: proof files in known AI-proof aggregator repositories, plus GitHub
   code search outside formal-conjectures (via `gh`)
"""

from __future__ import annotations

import json
import re
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from .api import Gh, GhError, PalomarClient, PalomarError
from .util import cache_dir

DEFAULT_FC = "google-deepmind/formal-conjectures"
DEFAULT_AGGREGATORS = ("lefttosolve2/open-math-agents", "plby/lean-proofs")
PROOFY = re.compile(r"prove|proof|formal_proof|palomar|solve|link|verified|disprove", re.I)
TREE_TTL = 24 * 3600


@dataclass
class Hit:
    source: str
    title: str
    url: str = ""
    flagged: bool = False

    def to_dict(self) -> dict:
        return {"source": self.source, "title": self.title, "url": self.url, "flagged": self.flagged}


@dataclass
class CollisionReport:
    terms: List[str]
    palomar: List[Hit] = field(default_factory=list)
    formal_conjectures: List[Hit] = field(default_factory=list)
    aggregators: List[Hit] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)

    @property
    def collision_likely(self) -> bool:
        return bool(self.aggregators or any(h.flagged for h in self.palomar)
                    or any(h.flagged for h in self.formal_conjectures))

    def to_dict(self) -> dict:
        return {"terms": self.terms, "collision_likely": self.collision_likely,
                "palomar": [h.to_dict() for h in self.palomar],
                "formal_conjectures": [h.to_dict() for h in self.formal_conjectures],
                "aggregators": [h.to_dict() for h in self.aggregators], "errors": self.errors}


def normalize(text: str) -> str:
    """Lowercase, strip accents, and treat `_`, `-`, `.` and `/` as spaces."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    return re.sub(r"\s+", " ", re.sub(r"[_\-./]", " ", text)).strip()


def palomar_hits(client: PalomarClient, terms: Sequence[str], limit: int = 25) -> List[Hit]:
    """Registry entries for each term; flagged only when a term occurs in the title or theorem names."""
    hits: Dict[str, Hit] = {}
    for term in terms:
        data = client.search(term)
        needle = normalize(term)
        for entry in data.get("entries", [])[:limit]:
            entry_id = entry.get("id", "")
            repo = (entry.get("source") or {}).get("repository", "")
            names = (entry.get("formalization") or {}).get("theorem_names") or []
            haystack = normalize(" ".join([entry.get("title", "")] + list(names)))
            flagged = bool(needle) and needle in haystack
            previous = hits.get(entry_id)
            if previous is None or (flagged and not previous.flagged):
                hits[entry_id] = Hit("palomar", f"{entry_id} {entry.get('title', '')} [{repo}]",
                                     f"https://palomar-registry.org/entry.html?id={entry_id}", flagged)
    return sorted(hits.values(), key=lambda h: not h.flagged)


def expand_terms(terms: Sequence[str]) -> List[str]:
    """Add the spellings formal-conjectures uses for an Erdős problem number."""
    out: List[str] = []
    for term in terms:
        out.append(term)
        m = re.fullmatch(r"(?i)erd(?:o|ő)s[_ ]?(?:problem[_ ]?)?#?(\d+)", term.strip())
        if m:
            out += [f"ErdosProblems/{m.group(1)}", f"Erdős Problem {m.group(1)}"]
    return list(dict.fromkeys(out))


def fc_hits(gh: Gh, repo: str, terms: Sequence[str], limit: int = 30) -> List[Hit]:
    hits: Dict[str, Hit] = {}
    for term in terms:
        for kind in ("prs", "issues"):
            out = gh.call(["search", kind, "--repo", repo, term, "--limit", str(limit),
                           "--json", "number,title,state,url"], check=False)
            try:
                items = json.loads(out or "[]")
            except json.JSONDecodeError:
                continue
            for item in items:
                label = "PR" if kind == "prs" else "issue"
                title = f"{label} #{item.get('number')} [{item.get('state')}] {item.get('title')}"
                hits[item.get("url", title)] = Hit("formal-conjectures", title, item.get("url", ""),
                                                   bool(PROOFY.search(item.get("title") or "")))
    return list(hits.values())


def repo_tree(gh: Gh, repo: str, refresh: bool = False) -> List[str]:
    """All file paths of a repository (cached for a day: aggregator trees are large)."""
    cache = cache_dir() / "trees" / (repo.replace("/", "__") + ".json")
    if cache.is_file() and not refresh and time.time() - cache.stat().st_mtime < TREE_TTL:
        return json.loads(cache.read_text())
    out = gh.call(["api", f"repos/{repo}/git/trees/HEAD?recursive=1", "--jq", "[.tree[].path]"])
    paths = json.loads(out or "[]")
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(paths))
    return paths


def _term_pattern(term: str) -> re.Pattern:
    return re.compile(re.escape(term).replace(r"\ ", r"[ _\-]?"), re.I)


def aggregator_hits(gh: Gh, terms: Sequence[str], repos: Sequence[str], fc_repo: str,
                    code_search: bool = True, limit: int = 20, refresh: bool = False) -> List[Hit]:
    hits: Dict[str, Hit] = {}
    for repo in repos:
        try:
            paths = repo_tree(gh, repo, refresh)
        except (GhError, ValueError):
            continue
        for term in terms:
            pattern = _term_pattern(term)
            matched = [p for p in paths if pattern.search(p) and p.endswith(".lean")]
            for path in matched[:limit]:
                hits[f"{repo}/{path}"] = Hit("aggregator", f"{repo}: {path}",
                                             f"https://github.com/{repo}/blob/HEAD/{path}", True)
    if code_search:
        for term in terms:
            out = gh.call(["search", "code", term, "--limit", str(limit),
                           "--json", "repository,path,url"], check=False)
            try:
                items = json.loads(out or "[]")
            except json.JSONDecodeError:
                continue
            for item in items:
                repo = (item.get("repository") or {}).get("nameWithOwner", "")
                if repo == fc_repo or not item.get("path", "").endswith(".lean"):
                    continue
                key = f"{repo}/{item.get('path')}"
                hits.setdefault(key, Hit("code-search", f"{repo}: {item.get('path')}",
                                         item.get("url", ""), True))
    return list(hits.values())


def collide(terms: Sequence[str], client: PalomarClient, gh: Optional[Gh],
            fc_repo: str = DEFAULT_FC, aggregators: Sequence[str] = DEFAULT_AGGREGATORS,
            code_search: bool = True, refresh: bool = False) -> CollisionReport:
    report = CollisionReport(terms=list(terms))
    try:
        report.palomar = palomar_hits(client, terms)
    except PalomarError as exc:
        report.errors.append(f"Palomar search failed: {exc}")
    if gh is None or not gh.authenticated():
        report.errors.append("`gh` is not authenticated: formal-conjectures and aggregator checks skipped")
        return report
    try:
        report.formal_conjectures = fc_hits(gh, fc_repo, expand_terms(terms))
    except GhError as exc:
        report.errors.append(f"formal-conjectures search failed: {exc}")
    try:
        report.aggregators = aggregator_hits(gh, terms, aggregators, fc_repo, code_search,
                                             refresh=refresh)
    except GhError as exc:
        report.errors.append(f"aggregator search failed: {exc}")
    return report
