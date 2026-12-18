"""Content-addressed code-knowledge assets and a deterministic Python indexer.

This is deliberately a substrate, not an LLM search engine.  Parsers produce
hard edges; agents may add curated or learned edges later, but their authority
is explicit.  Every exported identity is reproducible from canonical JSON and
the index root can be anchored by Pulse/a ledger without putting source on it.
"""
from __future__ import annotations

import ast
import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator, Literal

from .dependencies import SourceModule, resolve_dependencies
from .references import ParsedModule, Reference, resolve_references

Authority = Literal["hard", "curated", "learned"]
_Definition = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef

__all__ = [
    "Authority", "CodeAtom", "ImplementationAtom", "GraphEdge", "ProofObligation",
    "ProofReceipt", "canonical_hash", "external_node", "index_python_repository", "index_repository",
    "merge_indices", "verify_index", "write_index",
]


def canonical_hash(value: object) -> str:
    """Return a stable SHA-256 CID-like identity for JSON-compatible values."""
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _normalised_ast(source: str, filename: str) -> str:
    return ast.dump(ast.parse(source, filename=filename), annotate_fields=True, include_attributes=False)


@dataclass(frozen=True)
class ImplementationAtom:
    """Repository-independent identity of one immutable source implementation.

    An implementation deliberately has no repository, commit or path.  Those are
    occurrence facts: the same code can therefore be recognised across projects
    without erasing the licence and provenance of each source occurrence.
    """

    implementation_id: str
    language: str
    kind: str
    raw_source_hash: str
    normalized_ast_hash: str
    symbol: str | None
    signature: str | None
    normalizer: str = "python-ast-v1"

    def identity(self) -> dict[str, Any]:
        """Return the fields hashed into ``implementation_id``: all but the id itself."""
        value = asdict(self)
        value.pop("implementation_id", None)
        return value


@dataclass(frozen=True)
class CodeAtom:
    """One repository occurrence of an immutable implementation.

    ``atom_id`` identifies the occurrence and is what reviews, licences and
    usage receipts reference. ``implementation_id`` joins identical source across
    repositories for clone and pattern families.
    """
    atom_id: str
    raw_source_hash: str
    normalized_ast_hash: str
    repo: str
    path: str
    language: str
    kind: str
    symbol: str | None
    signature: str | None
    implementation_id: str = ""
    normalizer: str = "python-ast-v1"
    imports: tuple[str, ...] = ()
    calls: tuple[str, ...] = ()
    tests: tuple[str, ...] = ()
    license: str | None = None
    build_status: str = "unknown"
    security_flags: tuple[str, ...] = ()
    domain_tags: tuple[str, ...] = ()
    pattern_tags: tuple[str, ...] = ()
    provenance: dict[str, Any] = field(default_factory=dict)

    def identity(self) -> dict[str, Any]:
        """Return the fields hashed into ``atom_id``: all but the id and provenance."""
        value = asdict(self)
        value.pop("atom_id", None)
        value.pop("provenance", None)
        return value


def _make_atom(*, provenance: dict[str, Any], **values: Any) -> CodeAtom:
    """Create a location-independent implementation and its source occurrence."""
    implementation = ImplementationAtom(
        implementation_id="", language=values["language"], kind=values["kind"],
        raw_source_hash=values["raw_source_hash"], normalized_ast_hash=values["normalized_ast_hash"],
        symbol=values["symbol"], signature=values["signature"],
        normalizer=values.get("normalizer", "python-ast-v1"),
    )
    implementation_id = canonical_hash(implementation.identity())
    draft = CodeAtom(atom_id="", implementation_id=implementation_id, provenance=provenance, **values)
    return CodeAtom(
        atom_id=canonical_hash(draft.identity()), implementation_id=implementation_id,
        provenance=provenance, **values,
    )


@dataclass(frozen=True)
class GraphEdge:
    """Typed relationship with evidence authority separated from its identity."""
    source: str
    target: str
    relation: str
    authority: Authority
    evidence: tuple[str, ...] = ()
    confidence: float | None = None

    def identity(self) -> str:
        """Return the edge id; evidence and confidence do not change it."""
        return canonical_hash({"source": self.source, "target": self.target,
                               "relation": self.relation, "authority": self.authority})


@dataclass(frozen=True)
class ProofObligation:
    """A contract to be discharged by Lean, a type checker, tests, or a review."""
    obligation_id: str
    subject: str
    contract: str
    verifier: str
    status: Literal["open", "proved", "failed"] = "open"


@dataclass(frozen=True)
class ProofReceipt:
    """A checked receipt; Lean source alone is never treated as proof."""
    receipt_id: str
    obligation_id: str
    verifier: str
    result: Literal["passed", "failed"]
    artifact_hash: str
    checker_version: str | None = None
    axioms_used: tuple[str, ...] = ()


def _imports_and_calls(tree: ast.AST) -> tuple[tuple[str, ...], tuple[str, ...]]:
    imports: set[str] = set()
    calls: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module)
        elif isinstance(node, ast.Call):
            target = node.func
            if isinstance(target, ast.Name):
                calls.add(target.id)
            elif isinstance(target, ast.Attribute):
                calls.add(target.attr)
    return tuple(sorted(imports)), tuple(sorted(calls))


def _signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    names = [arg.arg for arg in node.args.posonlyargs + node.args.args]
    if node.args.vararg:
        names.append("*" + node.args.vararg.arg)
    names.extend(arg.arg for arg in node.args.kwonlyargs)
    if node.args.kwarg:
        names.append("**" + node.args.kwarg.arg)
    return f"{node.name}({', '.join(names)})"


def _definitions(body: list[ast.stmt], prefix: str = "",
                 parent: ast.ClassDef | None = None) -> Iterator[tuple[str, ast.ClassDef | None, _Definition]]:
    """Yield ``(qualified name, enclosing class, node)`` for every addressable symbol.

    Module-level definitions keep their bare name, so their identities are the
    same as before methods were indexed. Class bodies are walked recursively:
    methods and nested classes become ``Class.method`` / ``Outer.Inner.method``.
    Conditional blocks (``if``/``try``/``with``/``for``/``while``/``match``)
    stay in the same scope, so definitions inside them are symbols too.
    Function bodies are not walked; closures and local classes are details of
    the enclosing function, not symbols of the module.
    """
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            qualname = prefix + node.name
            yield qualname, parent, node
            if isinstance(node, ast.ClassDef):
                yield from _definitions(node.body, qualname + ".", node)
            continue
        for field_name in ("body", "orelse", "finalbody"):
            yield from _definitions(getattr(node, field_name, None) or [], prefix, parent)
        for block in getattr(node, "handlers", None) or getattr(node, "cases", None) or []:
            yield from _definitions(block.body, prefix, parent)


def external_node(language: str, name: str) -> dict[str, str]:
    """Return the content-addressed node of an imported module or package outside every indexed repo.

    The id depends only on the ecosystem and the imported name, not on the
    importing repository, so every repo that imports ``numpy`` shares one node.
    """
    identity = {"kind": "external", "language": language, "name": name}
    return {"node_id": canonical_hash(identity), **identity}


def _reference_edges(repo_name: str, references: list[Reference],
                     parser: str = "python-ast") -> tuple[list[GraphEdge], dict[str, dict[str, str]]]:
    """Turn references into unique edges plus the external nodes they reach.

    An unresolved ``CALLS`` edge keeps its pre-resolution hashed target, so its
    id does not change. Import edges (``DEPENDS_ON``, ``IMPORTS_FROM``) carry the
    imported name as third evidence item, outside edge identity, and target an
    atom, an external node, or a repo-scoped hashed name when unresolved.
    """
    edges: dict[str, GraphEdge] = {}
    externals: dict[str, dict[str, str]] = {}
    for reference in references:
        status = "resolved" if reference.target else "external" if reference.external else "unresolved"
        evidence = (parser, status) if reference.relation == "CALLS" else (parser, status, reference.name)
        if reference.target:
            target = reference.target
        elif reference.external:
            node = external_node(reference.external, reference.name)
            externals[node["node_id"]] = node
            target = node["node_id"]
        else:
            key = "symbol_reference" if reference.relation == "CALLS" else "unresolved_import"
            target = canonical_hash({"repo": repo_name, key: reference.name})
        edge = GraphEdge(reference.source, target, reference.relation, "hard", evidence)
        edges.setdefault(edge.identity(), edge)
    return list(edges.values()), externals


def _index_root(atom_ids: Iterable[str], implementation_ids: Iterable[str], edge_ids: Iterable[str]) -> str:
    """The index root: one hash over the sorted atom, implementation and edge ids.

    External nodes are not hashed in separately: each one's id is the hash of
    its content, and the edges that reach it are part of the root.
    """
    return canonical_hash({"atoms": sorted(atom_ids), "implementations": sorted(implementation_ids),
                           "edges": sorted(edge_ids)})


def index_python_repository(repo: Path, *, repo_name: str | None = None,
                            license_name: str | None = None) -> dict[str, Any]:
    """Index Python files into CodeAtoms and deterministic parser-derived edges.

    Every module, class, function, method and nested class gets exactly one atom.
    ``DEFINES`` edges run from a module to its top-level symbols and from a class
    to its methods and nested classes. ``CALLS``, ``DEPENDS_ON`` and ``IMPORTS_FROM``
    edges target an atom id where :mod:`gither.references` resolves them
    deterministically. Imports outside the repository target an external node,
    listed under ``externals``; anything else keeps a hashed name, with
    ``unresolved`` evidence.
    """
    repo = repo.resolve()
    repo_name = repo_name or repo.name
    atoms: list[CodeAtom] = []
    edges: list[GraphEdge] = []
    parsed: list[ParsedModule] = []
    seen: set[str] = set()
    defined: set[tuple[str, str]] = set()
    files = sorted(path for path in repo.rglob("*.py") if ".git" not in path.parts and ".gither" not in path.parts)
    for path in files:
        rel = path.relative_to(repo).as_posix()
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=rel)
        imports, calls = _imports_and_calls(tree)
        raw_hash = "sha256:" + hashlib.sha256(source.encode("utf-8")).hexdigest()
        ast_hash = "sha256:" + hashlib.sha256(_normalised_ast(source, rel).encode("utf-8")).hexdigest()
        base = {"raw_source_hash": raw_hash, "normalized_ast_hash": ast_hash, "repo": repo_name,
                "path": rel, "language": "python", "kind": "module", "symbol": None,
                "signature": None, "imports": imports, "calls": calls, "license": license_name}
        module = _make_atom(provenance={"parser": "python-ast"}, **base)
        atoms.append(module)
        definitions: list[tuple[ast.ClassDef | None, _Definition, str]] = []
        class_ids: dict[int, str] = {}  # id(ClassDef node) -> atom id
        for qualname, parent, node in _definitions(tree.body):
            kind = "class" if isinstance(node, ast.ClassDef) else "function"
            child_source = ast.get_source_segment(source, node) or ""
            child_tree = ast.Module(body=[node], type_ignores=[])
            child_imports, child_calls = _imports_and_calls(child_tree)
            child = {"raw_source_hash": "sha256:" + hashlib.sha256(child_source.encode("utf-8")).hexdigest(),
                     "normalized_ast_hash": "sha256:" + hashlib.sha256(ast.dump(child_tree, include_attributes=False).encode("utf-8")).hexdigest(),
                     "repo": repo_name, "path": rel, "language": "python", "kind": kind,
                     "symbol": qualname, "signature": _signature(node) if kind == "function" else None,
                     "imports": child_imports, "calls": child_calls, "license": license_name}
            atom = _make_atom(provenance={"parser": "python-ast", "line": node.lineno}, **child)
            if isinstance(node, ast.ClassDef):
                class_ids[id(node)] = atom.atom_id
            owner = module.atom_id if parent is None else class_ids[id(parent)]
            definitions.append((parent, node, atom.atom_id))
            if (owner, atom.atom_id) not in defined:
                defined.add((owner, atom.atom_id))
                edges.append(GraphEdge(owner, atom.atom_id, "DEFINES", "hard", ("python-ast",)))
            if atom.atom_id in seen:
                continue  # byte-identical redefinition: one symbol, one atom
            seen.add(atom.atom_id)
            atoms.append(atom)
        parsed.append(ParsedModule(rel, tree, module.atom_id, tuple(definitions)))
    reference_edges, externals = _reference_edges(repo_name, resolve_references(parsed))
    edges.extend(reference_edges)
    atom_payload = [asdict(atom) for atom in atoms]
    implementations: dict[str, dict[str, Any]] = {}
    for atom in atoms:
        implementation = ImplementationAtom(
            implementation_id=atom.implementation_id, language=atom.language, kind=atom.kind,
            raw_source_hash=atom.raw_source_hash, normalized_ast_hash=atom.normalized_ast_hash,
        symbol=atom.symbol, signature=atom.signature, normalizer=atom.normalizer,
        )
        implementations.setdefault(implementation.implementation_id, asdict(implementation))
    edge_payload = [{**asdict(edge), "edge_id": edge.identity()} for edge in edges]
    root = _index_root((atom.atom_id for atom in atoms), implementations, (edge["edge_id"] for edge in edge_payload))
    return {"schema": "gither.code-knowledge.v2", "repo": repo_name, "root": root,
            "atoms": atom_payload, "implementations": list(implementations.values()), "edges": edge_payload,
            "externals": [externals[key] for key in sorted(externals)],
            "proof_obligations": [], "proof_receipts": []}


def _parser_capabilities() -> dict[str, bool]:
    """Probe each tree-sitter grammar on its own; ``tsx`` is the grammar ``.tsx`` files use."""
    try:
        # get_language exists in every pack release; 2.x removed get_parser.
        from tree_sitter_language_pack import get_language
    except Exception:  # missing pack
        return {language: False for language in ("python", "typescript", "tsx", "go", "rust", "java")}
    status: dict[str, bool] = {}
    for language in ("python", "typescript", "tsx", "go", "rust", "java"):
        try:
            status[language] = bool(get_language(language))
        except Exception:  # unknown grammar or failed grammar download
            status[language] = False
    return status


_MODULE_SUFFIXES = {
    ".ts": "typescript", ".tsx": "typescript", ".go": "go", ".rs": "rust", ".java": "java",
}


def index_repository(repo: Path, *, repo_name: str | None = None,
                     license_name: str | None = None) -> dict[str, Any]:
    """Index the pilot languages without overstating parser authority.

    Python receives its native AST symbol/call extraction. Other pilot languages
    are admitted as content-addressed module occurrences, with a labelled
    source normalizer, plus the ``DEPENDS_ON`` edges their imports give
    (:mod:`gither.dependencies`). A Tree-sitter worker may later add
    definitions to the same occurrence schema; it must not rewrite identities.
    """
    index = index_python_repository(repo, repo_name=repo_name, license_name=license_name)
    parser_status = _parser_capabilities()
    repo = repo.resolve()
    name = repo_name or repo.name
    atoms = list(index["atoms"])
    implementations = {item["implementation_id"]: item for item in index["implementations"]}
    modules: list[SourceModule] = []
    manifests: dict[str, str] = {}
    for path in sorted(repo.rglob("*")):
        if ".git" in path.parts or ".gither" in path.parts or not path.is_file():
            continue
        rel = path.relative_to(repo).as_posix()
        if path.name in {"go.mod", "Cargo.toml"}:
            manifests[rel] = path.read_text(encoding="utf-8", errors="replace")
        language = _MODULE_SUFFIXES.get(path.suffix.lower())
        if not language:
            continue
        source = path.read_text(encoding="utf-8")
        raw_hash = "sha256:" + hashlib.sha256(source.encode("utf-8")).hexdigest()
        atom = _make_atom(
            provenance={"parser": "source-module-v1", "semantic_status": "pending-tree-sitter"},
            raw_source_hash=raw_hash, normalized_ast_hash=raw_hash, repo=name, path=rel,
            language=language, kind="module", symbol=None, signature=None, imports=(), calls=(),
            license=license_name, normalizer=f"{language}-source-v1",
        )
        atoms.append(asdict(atom))
        modules.append(SourceModule(rel, language, source.encode("utf-8"), atom.atom_id))
        implementation = ImplementationAtom(
            implementation_id=atom.implementation_id, language=atom.language, kind=atom.kind,
            raw_source_hash=atom.raw_source_hash, normalized_ast_hash=atom.normalized_ast_hash,
            symbol=None, signature=None, normalizer=atom.normalizer,
        )
        implementations.setdefault(atom.implementation_id, asdict(implementation))
    dependency_edges, dependency_externals = _reference_edges(name, resolve_dependencies(modules, manifests),
                                                              "tree-sitter")
    known = {edge["edge_id"] for edge in index["edges"]}
    edges = index["edges"] + [{**asdict(edge), "edge_id": edge.identity()} for edge in dependency_edges
                              if edge.identity() not in known]
    externals = {node["node_id"]: node for node in index.get("externals", [])} | dependency_externals
    root = _index_root((item["atom_id"] for item in atoms), implementations, (edge["edge_id"] for edge in edges))
    return {**index, "root": root, "atoms": atoms, "implementations": list(implementations.values()),
            "edges": edges, "externals": [externals[key] for key in sorted(externals)],
            "parser_capabilities": parser_status}


def merge_indices(*indices: dict[str, Any]) -> dict[str, Any]:
    """Combine independently generated per-repo indices into one content-addressed graph.

    Atom ids are already globally unique (identity includes ``repo`` + ``path`` +
    source hashes), so merging is a pure union of atoms/edges followed by
    recomputing ``root`` with the same formula ``index_python_repository`` uses.
    ``index_python_repository`` itself is untouched by this function.
    """
    if not indices:
        raise ValueError("merge_indices requires at least one index")
    atoms_by_id: dict[str, dict[str, Any]] = {}
    implementations_by_id: dict[str, dict[str, Any]] = {}
    edges_by_id: dict[str, dict[str, Any]] = {}
    externals_by_id: dict[str, dict[str, Any]] = {}
    for index in indices:
        for atom in index.get("atoms", []):
            atoms_by_id.setdefault(atom["atom_id"], atom)
        for implementation in index.get("implementations", []):
            implementations_by_id.setdefault(implementation["implementation_id"], implementation)
        for edge in index.get("edges", []):
            edges_by_id.setdefault(edge["edge_id"], edge)
        for node in index.get("externals", []):
            externals_by_id.setdefault(node["node_id"], node)
    atoms = list(atoms_by_id.values())
    edges = list(edges_by_id.values())
    root = _index_root(atoms_by_id, implementations_by_id, edges_by_id)
    return {"schema": "gither.code-knowledge.v2", "repo": "merged", "root": root,
            "atoms": atoms, "implementations": list(implementations_by_id.values()), "edges": edges,
            "externals": [externals_by_id[key] for key in sorted(externals_by_id)],
            "proof_obligations": [], "proof_receipts": []}


def verify_index(index: dict[str, Any]) -> list[str]:
    """Return invariant failures; an empty list means the graph is self-consistent."""
    errors: list[str] = []
    atom_ids = {item["atom_id"] for item in index.get("atoms", [])}
    for atom in index.get("atoms", []):
        expected = canonical_hash({key: value for key, value in atom.items() if key not in {"atom_id", "provenance"}})
        if atom["atom_id"] != expected:
            errors.append(f"atom identity mismatch: {atom.get('path')}:{atom.get('symbol')}")
    implementation_ids = {item["implementation_id"] for item in index.get("implementations", [])}
    for implementation in index.get("implementations", []):
        expected = canonical_hash({key: value for key, value in implementation.items() if key != "implementation_id"})
        if implementation["implementation_id"] != expected:
            errors.append(f"implementation identity mismatch: {implementation.get('symbol')}")
    for atom in index.get("atoms", []):
        if atom.get("implementation_id") not in implementation_ids:
            errors.append(f"atom has unknown implementation: {atom.get('path')}:{atom.get('symbol')}")
    for edge in index.get("edges", []):
        if edge.get("authority") not in {"hard", "curated", "learned"}:
            errors.append(f"invalid edge authority: {edge.get('authority')}")
        if edge.get("source") not in atom_ids:
            errors.append(f"edge source is not an atom: {edge.get('source')}")
    errors.extend(_verify_externals(index))
    expected_root = _index_root(atom_ids, implementation_ids, (edge["edge_id"] for edge in index.get("edges", [])))
    if index.get("root") != expected_root:
        errors.append("index root mismatch")
    return errors


def _verify_externals(index: dict[str, Any]) -> list[str]:
    """Each external node must hash to its id, and be the target of an edge; external edges must reach one."""
    errors: list[str] = []
    external_ids: set[str] = set()
    for node in index.get("externals", []):
        if (set(node) != {"node_id", "kind", "language", "name"} or node.get("kind") != "external"
                or not all(isinstance(node.get(key), str) and node.get(key) for key in ("language", "name"))):
            errors.append(f"malformed external node: {node.get('node_id')}")
        elif node.get("node_id") != canonical_hash({key: value for key, value in node.items() if key != "node_id"}):
            errors.append(f"external node identity mismatch: {node.get('name')}")
        external_ids.add(node.get("node_id"))
    targets = {edge.get("target") for edge in index.get("edges", [])}
    errors.extend(f"external node is not an edge target: {node_id}" for node_id in sorted(external_ids - targets))
    for edge in index.get("edges", []):
        evidence = edge.get("evidence") or ()
        if len(evidence) > 1 and evidence[1] == "external" and edge.get("target") not in external_ids:
            errors.append(f"external edge target is not an external node: {edge.get('target')}")
    return errors


def write_index(index: dict[str, Any], destination: Path) -> Path:
    """Write one reproducible graph plus individual content-addressed atom envelopes."""
    destination.mkdir(parents=True, exist_ok=True)
    objects = destination / "objects"
    objects.mkdir(exist_ok=True)
    for atom in index["atoms"]:
        (objects / f"{atom['atom_id'].split(':', 1)[1]}.json").write_text(
            json.dumps(atom, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    for implementation in index.get("implementations", []):
        (objects / f"implementation-{implementation['implementation_id'].split(':', 1)[1]}.json").write_text(
            json.dumps(implementation, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    for node in index.get("externals", []):
        (objects / f"external-{node['node_id'].split(':', 1)[1]}.json").write_text(
            json.dumps(node, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    out = destination / "code-graph.json"
    out.write_text(json.dumps(index, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    return out
