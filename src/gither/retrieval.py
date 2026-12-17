"""Deterministic local retrieval and verifiable pattern bundles.

The module deliberately keeps vector search as an adapter seam.  Lexical and
graph recall work from a portable exported index today; a Postgres/pgvector
worker can add candidates without changing the returned proof contract.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .knowledge import canonical_hash, verify_index

_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def load_index(path: Path) -> dict[str, Any]:
    """Load an exported index and refuse it if any identity check fails."""
    index = json.loads(path.read_text(encoding="utf-8"))
    errors = verify_index(index)
    if errors:
        raise ValueError("refusing invalid code index: " + "; ".join(errors))
    return index


def _tokens(value: str) -> set[str]:
    tokens: set[str] = set()
    for item in _TOKEN.findall(value):
        tokens.add(item.lower())
        tokens.update(part.lower() for part in item.split("_") if part)
    return tokens


def search(index: dict[str, Any], query: str, *, limit: int = 10,
           language: str | None = None, license_name: str | None = None) -> list[dict[str, Any]]:
    """Return transparent lexical candidates; zero scores are never returned."""
    wanted = _tokens(query)
    if not wanted:
        return []
    results: list[dict[str, Any]] = []
    for atom in index.get("atoms", []):
        if language and atom.get("language") != language:
            continue
        if license_name and atom.get("license") != license_name:
            continue
        fields = " ".join(str(atom.get(key) or "") for key in (
            "symbol", "signature", "path", "kind", "language", "domain_tags", "pattern_tags",
        ))
        matched = wanted & _tokens(fields)
        if not matched:
            continue
        # Symbols are much more precise than paths; use only integer weights so
        # ranking remains portable and does not enter canonical signed records.
        score = len(matched) * 10
        symbol = str(atom.get("symbol") or "").lower()
        # Methods are qualified (``Class.method``); a bare name match still counts.
        if symbol in wanted or symbol.rsplit(".", 1)[-1] in wanted:
            score += 20
        if atom.get("build_status") == "passed":
            score += 5
        results.append({"atom": atom, "score": score, "matched_terms": sorted(matched)})
    return sorted(results, key=lambda item: (-item["score"], item["atom"]["atom_id"]))[:limit]


def pattern_bundle(index: dict[str, Any], atom_id: str, *, depth: int = 1) -> dict[str, Any]:
    """Return one citation-first bundle with its immediate verified graph context."""
    atoms = {atom["atom_id"]: atom for atom in index.get("atoms", [])}
    if atom_id not in atoms:
        raise KeyError(atom_id)
    selected = {atom_id}
    edges: list[dict[str, Any]] = []
    frontier = {atom_id}
    for _ in range(max(0, depth)):
        next_frontier: set[str] = set()
        for edge in index.get("edges", []):
            if edge.get("source") in frontier or edge.get("target") in frontier:
                edges.append(edge)
                for endpoint in (edge.get("source"), edge.get("target")):
                    if endpoint in atoms and endpoint not in selected:
                        selected.add(endpoint)
                        next_frontier.add(endpoint)
        frontier = next_frontier
    bundle = {
        "kind": "gither.pattern-bundle.v1",
        "index_root": index["root"],
        "subject": atom_id,
        "atoms": [atoms[item] for item in sorted(selected)],
        "edges": sorted(edges, key=lambda edge: edge["edge_id"]),
        "verification": {"index_valid": not verify_index(index), "authority_policy": "hard-curated-learned-explicit"},
    }
    bundle["bundle_id"] = canonical_hash({key: value for key, value in bundle.items() if key != "bundle_id"})
    return bundle


def verify_bundle(bundle: dict[str, Any], index: dict[str, Any]) -> bool:
    """Verify the bundle is bound to the supplied valid index and has not changed."""
    if verify_index(index) or bundle.get("index_root") != index.get("root"):
        return False
    identity = {key: value for key, value in bundle.items() if key != "bundle_id"}
    if bundle.get("bundle_id") != canonical_hash(identity):
        return False
    known = {atom["atom_id"] for atom in index.get("atoms", [])}
    return all(atom.get("atom_id") in known for atom in bundle.get("atoms", []))
