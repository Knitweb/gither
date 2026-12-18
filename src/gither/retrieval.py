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
    cited = {edge.get("target") for edge in edges}
    externals = [node for node in index.get("externals", []) if node["node_id"] in cited]
    if externals:  # the external packages the bundle's edges reach; absent when none, as before
        bundle["externals"] = sorted(externals, key=lambda node: node["node_id"])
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


# -- graph queries: find-references, dependents and ancestry -------------------
#
# Every query reads only the verified index, so a light replica and a full node
# holding the same atoms and edges return byte-identical answers. ``result_id``
# addresses the answer itself (query, subject, depth, rows); ``index_root`` names
# the graph it was computed from and is reported beside it, not hashed into it.

GRAPH_QUERIES = ("callers", "callees", "dependents", "ancestry", "dependencies")
DEFAULT_QUERY_DEPTH = 3
MAX_QUERY_DEPTH = 8
# ``IMPORTS`` is the module-to-module relation of indexes written before
# ``DEPENDS_ON``/``IMPORTS_FROM``; queries still follow it so those indexes answer.
IMPORT_RELATIONS = ("DEPENDS_ON", "IMPORTS_FROM", "IMPORTS")


def _nodes(index: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Atoms and external nodes by id. An external node reads as an atom of kind ``external``."""
    nodes = {atom["atom_id"]: atom for atom in index.get("atoms", [])}
    for node in index.get("externals", []):
        nodes.setdefault(node["node_id"], {"atom_id": node["node_id"], "repo": None, "path": None,
                                           "kind": "external", "language": node.get("language"),
                                           "symbol": node.get("name")})
    return nodes


def _atoms_or_refuse(index: dict[str, Any], atom_id: str) -> dict[str, dict[str, Any]]:
    """Return the index's atoms and external nodes by id, refusing (``KeyError``) an id that is neither."""
    atoms = _nodes(index)
    if atom_id not in atoms:
        raise KeyError(atom_id)
    return atoms


def _check_depth(depth: int) -> None:
    """Refuse a traversal depth outside the query window."""
    if isinstance(depth, bool) or not isinstance(depth, int) or not 1 <= depth <= MAX_QUERY_DEPTH:
        raise ValueError(f"depth must be an integer from 1 to {MAX_QUERY_DEPTH}")


def _row(atom: dict[str, Any], edge: dict[str, Any], distance: int) -> dict[str, Any]:
    """One result: the atom's citation fields plus the edge that reached it."""
    return {"atom_id": atom["atom_id"], "repo": atom.get("repo"), "path": atom.get("path"),
            "kind": atom.get("kind"), "symbol": atom.get("symbol"), "relation": edge["relation"],
            "distance": distance, "edge_id": edge["edge_id"]}


def _ordered(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sort rows by distance, then location, then id: a total, portable order."""
    return sorted(rows, key=lambda row: (row["distance"], row["path"] or "", row["symbol"] or "", row["atom_id"],
                                         row["relation"], row["edge_id"]))


def _answer(index: dict[str, Any], query: str, atom_id: str, results: list[dict[str, Any]],
            **extra: Any) -> dict[str, Any]:
    """Wrap rows in a content-addressed answer bound to the index root."""
    answer = {"kind": "gither.graph-query.v1", "query": query, "subject": atom_id, **extra, "results": results}
    return {**answer, "result_id": canonical_hash(answer), "index_root": index["root"]}


def _unresolved(edges: list[dict[str, Any]], names: dict[str, str]) -> list[dict[str, Any]]:
    """Targets that are hashed names rather than atoms, once each, with the name recovered where known."""
    rows: dict[str, dict[str, Any]] = {}
    for edge in edges:
        row = rows.setdefault(edge["target"], {"name": names.get(edge["target"]), "relation": edge["relation"],
                                               "target": edge["target"], "edge_ids": []})
        row["edge_ids"].append(edge["edge_id"])
    return sorted(rows.values(), key=lambda row: (row["name"] or "", row["target"]))


def _import_names(atoms: dict[str, dict[str, Any]], edges: list[dict[str, Any]]) -> dict[str, str]:
    """Names of unresolved import targets: from the edge evidence, else (older indexes) the source's imports."""
    names: dict[str, str] = {}
    for edge in edges:
        evidence = edge.get("evidence") or ()
        if len(evidence) > 2:
            names.setdefault(edge["target"], evidence[2])
        elif edge["source"] in atoms:
            source = atoms[edge["source"]]
            names.update((canonical_hash({"repo": source.get("repo"), "external_module": name}), name)
                         for name in source.get("imports", []))
    return names


def _edges(index: dict[str, Any], *relations: str) -> list[dict[str, Any]]:
    """The index's edges of the given relations, in edge-id order."""
    return sorted((edge for edge in index.get("edges", []) if edge.get("relation") in relations),
                  key=lambda edge: edge["edge_id"])


def callers(index: dict[str, Any], atom_id: str) -> dict[str, Any]:
    """Find references: the atoms whose resolved ``CALLS`` edges target ``atom_id``."""
    atoms = _atoms_or_refuse(index, atom_id)
    rows = [_row(atoms[edge["source"]], edge, 1) for edge in _edges(index, "CALLS")
            if edge["target"] == atom_id and edge["source"] in atoms]
    return _answer(index, "callers", atom_id, _ordered(rows))


def callees(index: dict[str, Any], atom_id: str) -> dict[str, Any]:
    """What ``atom_id`` calls: resolved atoms, plus the calls left unresolved, by name."""
    atoms = _atoms_or_refuse(index, atom_id)
    outgoing = [edge for edge in _edges(index, "CALLS") if edge["source"] == atom_id]
    rows = [_row(atoms[edge["target"]], edge, 1) for edge in outgoing if edge["target"] in atoms]
    subject = atoms[atom_id]
    names = {canonical_hash({"repo": subject.get("repo"), "symbol_reference": name}): name
             for name in subject.get("calls", [])}
    unresolved = _unresolved([edge for edge in outgoing if edge["target"] not in atoms], names)
    return _answer(index, "callees", atom_id, _ordered(rows), unresolved=unresolved)


def _walk(atoms: dict[str, dict[str, Any]], steps: dict[str, list[tuple[dict[str, Any], str]]],
          start: list[str], depth: int, seen: set[str], offset: int = 0) -> list[dict[str, Any]]:
    """Breadth-first walk over ``steps`` (node -> [(edge, next node)]); each atom once, at its least distance."""
    rows: list[dict[str, Any]] = []
    frontier = start
    for level in range(1, depth + 1):
        found = sorted(((edge["edge_id"], nxt, edge) for node in frontier for edge, nxt in steps.get(node, [])),
                       key=lambda item: item[:2])
        frontier = []
        for _, nxt, edge in found:
            if nxt in atoms and nxt not in seen:
                seen.add(nxt)
                frontier.append(nxt)
                rows.append(_row(atoms[nxt], edge, offset + level))
    return rows


def _steps(edges: list[dict[str, Any]], *, reverse: bool) -> dict[str, list[tuple[dict[str, Any], str]]]:
    """Adjacency over ``edges``: source -> target, or target -> source when ``reverse``."""
    steps: dict[str, list[tuple[dict[str, Any], str]]] = {}
    for edge in edges:
        start, end = (edge["target"], edge["source"]) if reverse else (edge["source"], edge["target"])
        steps.setdefault(start, []).append((edge, end))
    return steps


def dependents(index: dict[str, Any], atom_id: str, *, depth: int = DEFAULT_QUERY_DEPTH) -> dict[str, Any]:
    """Everything that depends on ``atom_id``: transitive callers and importers, up to ``depth`` hops.

    The walk follows resolved ``CALLS``, ``DEPENDS_ON`` and ``IMPORTS_FROM``
    edges backwards. Each dependent appears once, at its shortest distance,
    cited by the edge that first reached it. ``atom_id`` may be an external
    node: its dependents are the atoms that import that package.
    """
    atoms = _atoms_or_refuse(index, atom_id)
    _check_depth(depth)
    steps = _steps(_edges(index, "CALLS", *IMPORT_RELATIONS), reverse=True)
    rows = _walk(atoms, steps, [atom_id], depth, {atom_id})
    return _answer(index, "dependents", atom_id, _ordered(rows), depth=depth)


def ancestry(index: dict[str, Any], atom_id: str, *, depth: int = DEFAULT_QUERY_DEPTH) -> dict[str, Any]:
    """Where ``atom_id`` comes from: its ``DEFINES`` chain, then what that chain imports.

    First the full definition chain upwards (method -> class -> module), then
    what the atom and its chain import, following ``DEPENDS_ON`` and
    ``IMPORTS_FROM`` forwards for up to ``depth`` hops. External packages are
    rows of kind ``external``; ``unresolved`` lists the imports that reached
    neither an atom nor an external node.
    """
    atoms = _atoms_or_refuse(index, atom_id)
    _check_depth(depth)
    seen = {atom_id}
    chain = _walk(atoms, _steps(_edges(index, "DEFINES"), reverse=True), [atom_id], MAX_QUERY_DEPTH, seen)
    start = [atom_id] + [row["atom_id"] for row in chain]
    imports = _edges(index, *IMPORT_RELATIONS)
    rows = chain + _walk(atoms, _steps(imports, reverse=False), start, depth, seen, offset=len(chain))
    visited = set(start) | {row["atom_id"] for row in rows if row["relation"] in IMPORT_RELATIONS}
    unresolved = [edge for edge in imports if edge["source"] in visited and edge["target"] not in atoms]
    return _answer(index, "ancestry", atom_id, _ordered(rows), depth=depth,
                   unresolved=_unresolved(unresolved, _import_names(atoms, unresolved)))


def dependencies(index: dict[str, Any], atom_id: str) -> dict[str, Any]:
    """What ``atom_id`` imports, one hop: in-repo modules and symbols, external packages, and the unresolved rest."""
    atoms = _atoms_or_refuse(index, atom_id)
    outgoing = [edge for edge in _edges(index, *IMPORT_RELATIONS) if edge["source"] == atom_id]
    rows = [_row(atoms[edge["target"]], edge, 1) for edge in outgoing if edge["target"] in atoms]
    unresolved = [edge for edge in outgoing if edge["target"] not in atoms]
    return _answer(index, "dependencies", atom_id, _ordered(rows),
                   unresolved=_unresolved(unresolved, _import_names(atoms, unresolved)))


def graph_query(index: dict[str, Any], query: str, atom_id: str, *,
                depth: int = DEFAULT_QUERY_DEPTH) -> dict[str, Any]:
    """Run one of :data:`GRAPH_QUERIES` by name; ``depth`` applies to dependents and ancestry.

    Raises ``KeyError`` for an id that is not an atom of the index and
    ``ValueError`` for an unknown query or a depth outside 1..``MAX_QUERY_DEPTH``.
    """
    _check_depth(depth)  # for every query, so all surfaces refuse the same requests
    if query == "callers":
        return callers(index, atom_id)
    if query == "callees":
        return callees(index, atom_id)
    if query == "dependents":
        return dependents(index, atom_id, depth=depth)
    if query == "ancestry":
        return ancestry(index, atom_id, depth=depth)
    if query == "dependencies":
        return dependencies(index, atom_id)
    raise ValueError(f"unknown graph query {query!r}; expected one of {', '.join(GRAPH_QUERIES)}")


def import_resolution(index: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Per import relation: edges at an atom, at an external node, and unresolved.

    ``rate`` is the in-repo resolution rate, ``resolved / (resolved + unresolved)``:
    external packages are outside the repository by definition, so they count
    in neither part.
    """
    atoms = {atom["atom_id"] for atom in index.get("atoms", [])}
    externals = {node["node_id"] for node in index.get("externals", [])}
    report: dict[str, dict[str, Any]] = {}
    for relation in ("DEPENDS_ON", "IMPORTS_FROM"):
        targets = [edge["target"] for edge in index.get("edges", []) if edge.get("relation") == relation]
        resolved = sum(1 for target in targets if target in atoms)
        external = sum(1 for target in targets if target in externals)
        unresolved = len(targets) - resolved - external
        report[relation] = {"edges": len(targets), "resolved": resolved, "external": external,
                            "unresolved": unresolved,
                            "rate": round(resolved / (resolved + unresolved), 3) if resolved + unresolved else 0.0}
    return report


def call_resolution(index: dict[str, Any]) -> dict[str, Any]:
    """Count ``CALLS`` edges that target an atom (resolved) against those left as hashed names."""
    atoms = {atom["atom_id"] for atom in index.get("atoms", [])}
    calls = [edge for edge in index.get("edges", []) if edge.get("relation") == "CALLS"]
    resolved = sum(1 for edge in calls if edge["target"] in atoms)
    return {"calls": len(calls), "resolved": resolved, "unresolved": len(calls) - resolved,
            "rate": round(resolved / len(calls), 3) if calls else 0.0}
