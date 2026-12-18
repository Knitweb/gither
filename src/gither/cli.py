"""Command line interface for the Gither code forge."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path
from shlex import quote as shlex_quote

from .audit import audit_python
from .benchmark import benchmark_plan
from .changebook import write_change_note
from .codegraph.analyze import analyze_python_repo
from .codegraph.query import Corpus
from .codegraph.rosetta import run_import as rosetta_run_import
from .codegraph.store import build_repo_snapshot, load_repo_snapshot, save_repo_snapshot
from .enrichment import load_pull_request_evidence, score_contributors
from .gitops import snapshot_repo
from .gossip import announce_inventory, announce_refs
from .graph import graph_json
from .identity import IdentityDoc, SignedIdentity, collect_signatures
from .popularity import popular_repo_report
from .init import initialize_repository
from .licenses import license_protocol_json_text, license_protocol_markdown
from .peer import PeerIdentity
from .p2p import build_p2p_manifest, load_p2p_manifest, verify_p2p_manifest, write_p2p_manifest
from .review import build_review_pack, review_pack_markdown
from .knowledge import index_repository, merge_indices, verify_index, write_index
from .retrieval import (
    DEFAULT_QUERY_DEPTH, GRAPH_QUERIES, MAX_QUERY_DEPTH, call_resolution, graph_query, import_resolution, load_index,
    pattern_bundle, search,
)
from .runstate import checkpoint, load_state
from .chemfield import verify_chemfield_release
from .vank_release import verify_vank_market_release
from .bt_ingest import import_bt_artifact, import_bt_message
from .memory import BinaryCas, LocalCas
from .routing import route_change
from .sigrefs import SignedRefs, sign_repo_refs
from .value import value_model
from .web3fork import web3_fork_feature_json, web3_fork_feature_markdown
from .workspace import discover_workspace, load_workspace, save_workspace


def main(argv: list[str] | None = None) -> int:
    """Run the Gither command line interface."""
    args = build_parser().parse_args(argv)
    handlers = {
        "discover": handle_discover,
        "route": handle_route,
        "test-plan": handle_test_plan,
        "graph": handle_graph,
        "repo-snapshot": handle_repo_snapshot,
        "python-audit": handle_python_audit,
        "change-note": handle_change_note,
        "gate": handle_gate,
        "review-pack": handle_review_pack,
        "license-protocol": handle_license_protocol,
        "popular-repos": handle_popular_repos,
        "rosetta-import": handle_rosetta_import,
        "rosetta-query": handle_rosetta_query,
        "analyze-python": handle_analyze_python,
        "codegraph-sync": handle_codegraph_sync,
        "install-codegraph-hook": handle_install_codegraph_hook,
        "value-model": handle_value_model,
        "web3-fork-feature": handle_web3_fork_feature,
        "p2p-manifest": handle_p2p_manifest,
        "p2p-verify": handle_p2p_verify,
        "benchmark-plan": handle_benchmark_plan,
        "enrichment-score": handle_enrichment_score,
        "peer": handle_peer,
        "rad-id": handle_rad_id,
        "sigrefs": handle_sigrefs,
        "announce": handle_announce,
        "explain": handle_explain,
        "init": handle_init,
        "index": handle_index,
        "verify-index": handle_verify_index,
        "verify-chemfield-release": handle_verify_chemfield_release,
        "verify-vank-market-release": handle_verify_vank_market_release,
        "import-bt-message": handle_import_bt_message,
        "import-bt-artifact": handle_import_bt_artifact,
        "query": handle_query,
        "refs": handle_refs,
        "serve": handle_serve,
        "mcp": handle_mcp,
        "run-status": handle_run_status,
    }
    return handlers[args.command](args)


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI parser without executing any command."""
    parser = argparse.ArgumentParser(description="Knitweb Gither codebase control plane")
    subparsers = parser.add_subparsers(dest="command", required=True)
    _add_workspace_commands(subparsers)
    _add_review_commands(subparsers)
    _add_codegraph_commands(subparsers)
    _add_peer_commands(subparsers)
    _add_misc_commands(subparsers)
    subparsers.add_parser("explain", help="explain the Gither workflow")
    return parser


def _add_workspace_commands(subparsers) -> None:
    discover = subparsers.add_parser("discover", help="discover Git repositories")
    discover.add_argument("--root", default=".", help="root directory to scan")
    discover.add_argument("--name", default="knitweb", help="workspace name")
    discover.add_argument("--output", help="write workspace manifest")
    discover.add_argument("--json", action="store_true", help="print JSON")

    route = subparsers.add_parser("route", help="route a request to likely repositories")
    route.add_argument("query", nargs="+", help="plain-language request")
    route.add_argument("--workspace", default="examples/knitweb.workspace.json")
    route.add_argument("--limit", type=int, default=5)
    route.add_argument("--json", action="store_true")

    test_plan = subparsers.add_parser("test-plan", help="print cross-repo test commands")
    test_plan.add_argument("--workspace", default="examples/knitweb.workspace.json")

    graph = subparsers.add_parser("graph", help="export repository relation graph")
    graph.add_argument("--workspace", default="examples/knitweb.workspace.json")
    graph.add_argument("--output", help="write graph JSON")

    index = subparsers.add_parser("index", help="build a content-addressed CodeAtom graph")
    index.add_argument("--repo", default=".", help="repository path")
    index.add_argument("--name", help="repository identity")
    index.add_argument("--license", dest="license_name", help="declared source license")
    index.add_argument("--output", help="index directory (default .gither/index)")
    index.add_argument("--extra-repo", action="append", default=[], dest="extra_repos",
                        help="additional repository path to merge into the same index (repeatable)")
    index.add_argument("--json", action="store_true")

    verify = subparsers.add_parser("verify-index", help="verify CodeAtom identities, edge authority and root")
    verify.add_argument("--index", default=".gither/index/code-graph.json")
    verify.add_argument("--json", action="store_true")

    query = subparsers.add_parser("query", help="search a verified local code index")
    query.add_argument("query", help="symbol, API, error or pattern terms")
    query.add_argument("--index", default=".gither/index/code-graph.json")
    query.add_argument("--limit", type=int, default=10)
    query.add_argument("--bundle", action="store_true", help="return one verifiable pattern bundle")

    refs = subparsers.add_parser("refs", help="callers, callees, dependents, ancestry or dependencies of one atom")
    refs.add_argument("graph_query", choices=GRAPH_QUERIES, help="which graph query to answer")
    refs.add_argument("atom_id", help="atom or external node id, e.g. from `gither query`")
    refs.add_argument("--index", default=".gither/index/code-graph.json")
    refs.add_argument("--depth", type=int, default=DEFAULT_QUERY_DEPTH,
                      help=f"hops for dependents/ancestry (1-{MAX_QUERY_DEPTH})")

    serve = subparsers.add_parser("serve", help="serve REST and server-rendered Gither console")
    serve.add_argument("--index", default=".gither/index/code-graph.json")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", default=8936, type=int)

    mcp = subparsers.add_parser("mcp", help="run Gither MCP code-intelligence tools")
    mcp.add_argument("--index", default=".gither/index/code-graph.json")

    subparsers.add_parser("run-status", help="show crash-resumable Gither run checkpoints")

    chemfield = subparsers.add_parser("verify-chemfield-release", help="gate a Fabric/Pulse ChemField release")
    chemfield.add_argument("--release", required=True, help="release directory containing manifest.json and fabric.jsonld")
    chemfield.add_argument("--require-minimum", action="store_true", help="require the configured source-fact threshold")
    chemfield.add_argument("--json", action="store_true")

    vank = subparsers.add_parser("verify-vank-market-release", help="gate a Vank Base ERC-20 market release")
    vank.add_argument("--release", required=True, help="Vank market release JSON document")
    vank.add_argument("--require-enabled", action="store_true", help="require explicit production enablement")
    vank.add_argument("--json", action="store_true")

    bt_message = subparsers.add_parser("import-bt-message", help="verify and retain one BT signed-message export")
    bt_message.add_argument("--record", required=True, help="BT SignedMessage JSON export")
    bt_message.add_argument("--cas", default=".gither/bt-memory", help="Gither local memory CAS directory")
    bt_message.add_argument("--json", action="store_true")

    bt_artifact = subparsers.add_parser("import-bt-artifact", help="verify and retain one BT artifact manifest plus payload")
    bt_artifact.add_argument("--manifest", required=True, help="BT ArtifactManifest JSON")
    bt_artifact.add_argument("--payload", required=True, help="immutable artifact payload bytes")
    bt_artifact.add_argument("--cas", default=".gither/bt-memory", help="Gither local memory CAS directory")
    bt_artifact.add_argument("--json", action="store_true")

    repo_snapshot = subparsers.add_parser("repo-snapshot", help="inspect Git state")
    repo_snapshot.add_argument("--repo", default=".", help="repository path")
    repo_snapshot.add_argument("--json", action="store_true")


def _add_review_commands(subparsers) -> None:
    python_audit = subparsers.add_parser("python-audit", help="audit Python code discipline")
    python_audit.add_argument("--root", default=".", help="source root")
    python_audit.add_argument("--json", action="store_true")
    python_audit.add_argument("--strict", action="store_true", help="return non-zero on issues")

    change_note = subparsers.add_parser("change-note", help="write a versioned change note")
    change_note.add_argument("--repo", default=".", help="repository path")
    change_note.add_argument("--summary", required=True)
    change_note.add_argument("--why", required=True)
    change_note.add_argument("--test", action="append", default=[])
    change_note.add_argument("--programmer-notes", default="")

    gate = subparsers.add_parser("gate", help="run local Gither review gate")
    gate.add_argument("--repo", default=".", help="repository path")
    gate.add_argument("--python-root", default="src", help="Python source root inside repo")
    gate.add_argument("--json", action="store_true")
    gate.add_argument("--strict", action="store_true", help="return non-zero on audit issues")

    review_pack = subparsers.add_parser("review-pack", help="build a portable review packet")
    review_pack.add_argument("--repo", default=".", help="repository path")
    review_pack.add_argument("--python-root", default="src", help="Python source root inside repo")
    review_pack.add_argument("--max-change-notes", type=int, default=5)
    review_pack.add_argument("--output", help="write packet to this path")
    review_pack.add_argument("--json", action="store_true")
    review_pack.add_argument("--strict", action="store_true", help="return non-zero when blocked")

    init = subparsers.add_parser("init", help="initialize Gither metadata in a Git repository")
    init.add_argument("--repo", default=".", help="repository path")
    init.add_argument("--name", help="human-readable repository name")
    init.add_argument("--json", action="store_true")

    license_protocol = subparsers.add_parser("license-protocol", help="print mirror license protocol")
    license_protocol.add_argument("--json", action="store_true")


def _add_codegraph_commands(subparsers) -> None:
    popular_repos = subparsers.add_parser("popular-repos", help="scan popular repositories and build PDFs")
    popular_repos.add_argument("--output-dir", default="artifacts/popularity")
    popular_repos.add_argument("--limit", type=int, default=20000)
    popular_repos.add_argument("--summary-limit", type=int, default=100)
    popular_repos.add_argument("--min-python-share", type=float, default=50.0)
    popular_repos.add_argument("--pause-seconds", type=float, default=0.0)
    popular_repos.add_argument("--json", action="store_true")

    rosetta = subparsers.add_parser(
        "rosetta-import",
        help="import Rosetta Code tasks into the code knowledge graph",
    )
    rosetta.add_argument("--limit", type=int, default=20, help="number of tasks to import")
    rosetta.add_argument("--output-dir", default="artifacts/codegraph", help="output directory")
    rosetta.add_argument("--pause", type=float, default=0.5, help="seconds between task fetches")
    rosetta.add_argument("--json", action="store_true")

    query = subparsers.add_parser(
        "rosetta-query",
        help="query the loaded Rosetta code corpus",
    )
    query.add_argument("--dir", default="artifacts/codegraph", help="corpus directory")
    query.add_argument(
        "--action",
        choices=["stats", "languages", "chunks", "feature", "category", "search", "top", "features"],
        default="stats",
    )
    query.add_argument("--task", help="task title (for languages/chunks actions)")
    query.add_argument("--language", help="filter chunks to one language")
    query.add_argument("--feature", help="task feature to filter on")
    query.add_argument("--category", help="task category to filter on")
    query.add_argument("--query", help="free-text search over task titles/descriptions")
    query.add_argument("--limit", type=int, default=10)
    query.add_argument("--json", action="store_true")

    analyze = subparsers.add_parser(
        "analyze-python",
        help="Phase-2 tree-sitter analysis of a Python repository",
    )
    analyze.add_argument("--root", default=".", help="repository root to analyze")
    analyze.add_argument("--glob", default="**/*.py", help="file glob relative to root")
    analyze.add_argument(
        "--snapshot-file",
        help="JSON snapshot cache to read and refresh for incremental analysis",
    )
    analyze.add_argument("--json", action="store_true")

    sync = subparsers.add_parser(
        "codegraph-sync",
        help="refresh the incremental code graph snapshot for a repository",
    )
    sync.add_argument("--repo", default=".", help="repository path")
    sync.add_argument("--glob", default="**/*.py", help="file glob relative to the repository")
    sync.add_argument(
        "--snapshot-file",
        default=".gither/codegraph.snapshot.json",
        help="snapshot cache path relative to the repository",
    )
    sync.add_argument("--json", action="store_true")

    hook = subparsers.add_parser(
        "install-codegraph-hook",
        help="install or update the repository post-commit codegraph hook",
    )
    hook.add_argument("--repo", default=".", help="repository path")


def _add_peer_commands(subparsers) -> None:
    peer = subparsers.add_parser("peer", help="show or create this node's peer identity")
    peer.add_argument("--repo", default=".", help="repository path holding .gither")
    peer.add_argument("--new", action="store_true", help="generate a fresh identity, overwriting any existing key")
    peer.add_argument("--json", action="store_true")

    rad_id = subparsers.add_parser("rad-id", help="init or show the repository identity (RID)")
    rad_id.add_argument("--repo", default=".", help="repository path holding .gither")
    rad_id.add_argument("--name", help="repository name (required to initialize)")
    rad_id.add_argument("--description", default="", help="repository description")
    rad_id.add_argument("--delegate", action="append", default=[], help="delegate DID (repeatable; defaults to this node)")
    rad_id.add_argument("--threshold", type=int, default=1, help="delegate signatures required for updates")
    rad_id.add_argument("--json", action="store_true")

    sigrefs = subparsers.add_parser("sigrefs", help="sign or verify this node's published refs")
    sigrefs.add_argument("--repo", default=".", help="repository path holding .gither")
    sigrefs.add_argument("--pattern", default="refs/heads/", help="ref pattern to publish")
    sigrefs.add_argument("--verify", action="store_true", help="verify the stored sigrefs instead of signing")
    sigrefs.add_argument("--json", action="store_true")

    announce = subparsers.add_parser("announce", help="emit the signed gossip announcements for this repo")
    announce.add_argument("--repo", default=".", help="repository path holding .gither")
    announce.add_argument("--pattern", default="refs/heads/", help="ref pattern to publish")


def _add_misc_commands(subparsers) -> None:
    subparsers.add_parser("benchmark-plan", help="print benchmark plan")
    subparsers.add_parser("value-model", help="print knowledge ownership model")

    enrichment = subparsers.add_parser(
        "enrichment-score",
        help="score contributors from merged pull-request evidence",
    )
    enrichment.add_argument("--input", required=True, help="JSON pull-request export")
    enrichment.add_argument("--json", action="store_true")

    web3_fork = subparsers.add_parser("web3-fork-feature", help="print the web3 fork feature spec")
    web3_fork.add_argument("--json", action="store_true")
    p2p_manifest = subparsers.add_parser(
        "p2p-manifest",
        help="export workspace repositories as a content-addressed p2p manifest",
    )
    p2p_manifest.add_argument("--workspace", default="examples/knitweb.workspace.json")
    p2p_manifest.add_argument("--output", help="write manifest JSON to this path")
    p2p_manifest.add_argument("--json", action="store_true")

    p2p_verify = subparsers.add_parser(
        "p2p-verify",
        help="verify a p2p repository manifest offline",
    )
    p2p_verify.add_argument("--manifest", required=True)
    p2p_verify.add_argument("--json", action="store_true")


def handle_discover(args: argparse.Namespace) -> int:
    """Discover repositories and optionally write the workspace manifest."""
    workspace = discover_workspace(Path(args.root).resolve(), name=args.name)
    if args.output:
        save_workspace(workspace, Path(args.output))
    if args.json or not args.output:
        print(json.dumps(workspace.to_json(), indent=2, sort_keys=True))
    else:
        print(f"wrote {args.output} with {len(workspace.repos)} repositories")
    return 0


def handle_route(args: argparse.Namespace) -> int:
    """Route a natural-language request to likely repositories."""
    workspace = load_workspace(Path(args.workspace))
    scores = route_change(workspace, " ".join(args.query), limit=args.limit)
    if args.json:
        print(json.dumps([score.to_json() for score in scores], indent=2, sort_keys=True))
        return 0
    if not scores:
        print("No route found. Add keywords or repo roles to the workspace manifest.")
        return 1
    for score in scores:
        print(f"{score.repo.name}: score {score.score}")
        print(f"  path: {score.repo.path}")
        print(f"  matched: {', '.join(score.matched_terms)}")
        print(f"  tests: {', '.join(score.repo.test_commands) or '(none)'}")
    return 0


def handle_test_plan(args: argparse.Namespace) -> int:
    """Print repository test commands from the workspace manifest."""
    workspace = load_workspace(Path(args.workspace))
    for repo in workspace.repos:
        print(f"{repo.name} ({repo.path})")
        if repo.optional:
            print("  optional: true")
        for command in repo.test_commands:
            print(f"  - {command}")
    return 0


def handle_graph(args: argparse.Namespace) -> int:
    """Export the workspace relation graph."""
    workspace = load_workspace(Path(args.workspace))
    output = graph_json(workspace)
    if args.output:
        Path(args.output).write_text(output)
        print(f"wrote {args.output}")
    else:
        print(output, end="")
    return 0


def handle_index(args: argparse.Namespace) -> int:
    """Index a repository (plus any ``--extra-repo``), write the graph and report its root."""
    repo = Path(args.repo).resolve()
    index = index_repository(repo, repo_name=args.name, license_name=args.license_name)
    for extra in args.extra_repos:
        extra_index = index_repository(Path(extra).resolve(), license_name=args.license_name)
        index = merge_indices(index, extra_index)
    output = write_index(index, Path(args.output) if args.output else repo / ".gither" / "index")
    summary = {"output": str(output), "root": index["root"], "atoms": len(index["atoms"]),
               "edges": len(index["edges"]), "externals": len(index.get("externals", [])),
               "call_resolution": call_resolution(index), "import_resolution": import_resolution(index),
               "errors": verify_index(index)}
    checkpoint("index", summary)
    if args.json:
        print(json.dumps(summary, indent=2, sort_keys=True))
    else:
        print(f"indexed {summary['atoms']} atoms / {summary['edges']} edges")
        print("calls resolved to atoms: {resolved}/{calls} ({rate:.1%})".format(**summary["call_resolution"]))
        for relation, counts in summary["import_resolution"].items():
            print(f"{relation} resolved to atoms: " + "{resolved}/{in_repo} in-repo ({rate:.1%}), "
                  "{external} to external nodes".format(in_repo=counts["resolved"] + counts["unresolved"], **counts))
        print(f"root: {summary['root']}")
        print(f"wrote {output}")
    return 1 if summary["errors"] else 0


def handle_verify_index(args: argparse.Namespace) -> int:
    """Check an exported code graph's atom, implementation, edge and root identities."""
    index = json.loads(Path(args.index).read_text(encoding="utf-8"))
    errors = verify_index(index)
    result = {"ok": not errors, "root": index.get("root"), "errors": errors}
    print(json.dumps(result, indent=2, sort_keys=True) if args.json else ("index: ok" if not errors else "index: invalid\n" + "\n".join(errors)))
    return 0 if not errors else 1


def handle_verify_vank_market_release(args: argparse.Namespace) -> int:
    """Run the independent Gither gate on a Vank Base market release."""
    errors = verify_vank_market_release(Path(args.release), require_enabled=args.require_enabled)
    result = {"ok": not errors, "errors": errors, "release": args.release}
    print(json.dumps(result, indent=2, sort_keys=True) if args.json else ("Vank market release: ok" if not errors else "Vank market release: invalid\n" + "\n".join(errors)))
    return 0 if not errors else 1


def handle_import_bt_message(args: argparse.Namespace) -> int:
    """Verify a BT message file and store it in the local CAS."""
    message = json.loads(Path(args.record).read_text(encoding="utf-8"))
    result = import_bt_message(message, cas=LocalCas(Path(args.cas) / "records"))
    output = {"ok": True, "record_cid": result.stored_cid, "kind": result.record.kind, "verified": True}
    checkpoint("bt-import", output)
    print(json.dumps(output, indent=2, sort_keys=True) if args.json else f"verified BT message → {result.stored_cid}")
    return 0


def handle_import_bt_artifact(args: argparse.Namespace) -> int:
    """Verify a BT artifact manifest and payload and store both in the local CAS."""
    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    root = Path(args.cas)
    result = import_bt_artifact(manifest, Path(args.payload).read_bytes(), cas=LocalCas(root / "records"), payload_cas=BinaryCas(root / "payloads"))
    output = {"ok": True, "record_cid": result.stored_cid, "payload_cid": result.payload_cid, "kind": result.record.kind, "verified": True}
    checkpoint("bt-import", output)
    print(json.dumps(output, indent=2, sort_keys=True) if args.json else f"verified BT artifact → {result.stored_cid}")
    return 0


def handle_query(args: argparse.Namespace) -> int:
    """Search a verified index; with ``--bundle``, print the top hit's pattern bundle."""
    index = load_index(Path(args.index))
    results = search(index, args.query, limit=args.limit)
    if args.bundle:
        if not results:
            print(json.dumps({"index_root": index["root"], "results": []}, indent=2, sort_keys=True))
            return 1
        result: object = pattern_bundle(index, results[0]["atom"]["atom_id"])
    else:
        result = {"index_root": index["root"], "results": results}
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if results else 1


def handle_refs(args: argparse.Namespace) -> int:
    """Answer one graph query from a verified index; refuse unknown ids and out-of-window depths."""
    index = load_index(Path(args.index))
    try:
        result = graph_query(index, args.graph_query, args.atom_id, depth=args.depth)
    except (KeyError, ValueError) as exc:
        reason = "unknown atom id" if isinstance(exc, KeyError) else str(exc)
        print(json.dumps({"refused": reason, "subject": args.atom_id, "index_root": index["root"]}, sort_keys=True),
              file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def handle_serve(args: argparse.Namespace) -> int:
    """Serve the REST API and web console for one verified index."""
    import uvicorn
    from .web import create_app
    uvicorn.run(create_app(Path(args.index)), host=args.host, port=args.port)
    return 0


def handle_mcp(args: argparse.Namespace) -> int:
    """Run the MCP server for one verified index over stdio."""
    from .mcp_server import create_mcp
    create_mcp(Path(args.index)).run()
    return 0


def handle_run_status(_args: argparse.Namespace) -> int:
    """Print the crash-resumable run-state checkpoints."""
    print(json.dumps(load_state(), indent=2, sort_keys=True))
    return 0


def handle_verify_chemfield_release(args: argparse.Namespace) -> int:
    """Check a ChemField release manifest against Gither's release gate."""
    errors = verify_chemfield_release(Path(args.release), require_minimum=args.require_minimum)
    result = {"ok": not errors, "release": str(Path(args.release)), "errors": errors}
    print(json.dumps(result, indent=2, sort_keys=True) if args.json else ("ChemField release: ok" if not errors else "ChemField release: blocked\n" + "\n".join(errors)))
    return 0 if not errors else 1


def handle_repo_snapshot(args: argparse.Namespace) -> int:
    """Print a repository state snapshot."""
    snapshot = snapshot_repo(Path(args.repo))
    if args.json:
        print(json.dumps(snapshot.to_json(), indent=2, sort_keys=True))
    else:
        _print_repo_snapshot(snapshot.to_json())
    return 0


def handle_python_audit(args: argparse.Namespace) -> int:
    """Audit Python source quality and optionally fail on issues."""
    audit = audit_python(Path(args.root))
    if args.json:
        print(json.dumps(audit.to_json(), indent=2, sort_keys=True))
    else:
        _print_python_audit(audit.to_json())
    return 1 if args.strict and not audit.ok else 0


def handle_change_note(args: argparse.Namespace) -> int:
    """Write a versioned Gither change note."""
    note = write_change_note(
        repo_path=Path(args.repo),
        summary=args.summary,
        why=args.why,
        tests=tuple(args.test),
        programmer_notes=args.programmer_notes,
    )
    print(f"wrote {note}")
    return 0


def handle_gate(args: argparse.Namespace) -> int:
    """Run the local repository review gate."""
    repo = Path(args.repo).resolve()
    snapshot = snapshot_repo(repo)
    python_root = repo / args.python_root
    audit = audit_python(python_root if python_root.exists() else repo)
    result = {"repo": snapshot.to_json(), "python_audit": audit.to_json(), "ok": audit.ok}
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        _print_repo_snapshot(result["repo"])
        _print_python_audit(result["python_audit"])
        print(f"gate: {'ok' if result['ok'] else 'blocked'}")
    return 1 if args.strict and not result["ok"] else 0


def handle_review_pack(args: argparse.Namespace) -> int:
    """Build a portable review packet for the current repository state."""
    pack = build_review_pack(
        Path(args.repo),
        python_root=args.python_root,
        max_change_notes=args.max_change_notes,
    )
    if args.json:
        output = json.dumps(pack.to_json(), indent=2, sort_keys=True) + "\n"
    else:
        output = review_pack_markdown(pack)
    if args.output:
        Path(args.output).write_text(output)
        print(f"wrote {args.output}")
    else:
        print(output, end="")
    return 1 if args.strict and not pack.ok else 0


def handle_init(args: argparse.Namespace) -> int:
    """Create the minimal, reviewable Gither metadata directory."""
    result = initialize_repository(Path(args.repo), name=args.name)
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(f"initialized Gither repository: {result['repo']}")
        print(f"metadata: {result['config']}")
    return 0


def handle_benchmark_plan(_args: argparse.Namespace) -> int:
    """Print the benchmark plan."""
    print(benchmark_plan())
    return 0


def handle_license_protocol(args: argparse.Namespace) -> int:
    """Print the Gither license mirror protocol."""
    if args.json:
        print(license_protocol_json_text(), end="")
    else:
        print(license_protocol_markdown())
    return 0


def handle_popular_repos(args: argparse.Namespace) -> int:
    """Run the repository popularity scan and build local artifacts."""
    outputs = popular_repo_report(
        Path(args.output_dir),
        limit=args.limit,
        summary_limit=args.summary_limit,
        min_python_share=args.min_python_share,
        pause_seconds=args.pause_seconds,
    )
    if args.json:
        print(json.dumps({key: str(value) for key, value in outputs.items()}, indent=2, sort_keys=True))
    else:
        for key, value in outputs.items():
            print(f"{key}: {value}")
    return 0


def handle_rosetta_import(args: argparse.Namespace) -> int:
    """Import Rosetta Code tasks into the content-addressed code graph."""
    summary = rosetta_run_import(
        limit=args.limit,
        output_dir=args.output_dir,
        pause=args.pause,
    )
    if args.json:
        print(json.dumps(summary, indent=2, sort_keys=True))
    else:
        for key, value in summary.items():
            if isinstance(value, list):
                print(f"{key}: {len(value)}")
                for item in value:
                    print(f"  - {item}")
            else:
                print(f"{key}: {value}")
    return 0


def handle_rosetta_query(args: argparse.Namespace) -> int:
    """Answer queries against the loaded code corpus."""
    corpus = Corpus.load(args.dir)
    if args.action == "stats":
        result = corpus.stats()
    elif args.action == "languages":
        if not args.task:
            print("--task is required for languages", file=sys.stderr)
            return 2
        result = corpus.languages_for_task(args.task)
    elif args.action == "chunks":
        if not args.task:
            print("--task is required for chunks", file=sys.stderr)
            return 2
        chunks = corpus.chunks_for_task(args.task, language=args.language)
        result = [chunk.to_json() for chunk in chunks[: args.limit]]
    elif args.action == "feature":
        if not args.feature:
            print("--feature is required for feature", file=sys.stderr)
            return 2
        result = [concept.to_json() for concept in corpus.tasks_by_feature(args.feature)]
    elif args.action == "category":
        if not args.category:
            print("--category is required for category", file=sys.stderr)
            return 2
        result = [concept.to_json() for concept in corpus.tasks_by_category(args.category)]
    elif args.action == "search":
        if not args.query:
            print("--query is required for search", file=sys.stderr)
            return 2
        result = [concept.to_json() for concept in corpus.search_tasks(args.query, limit=args.limit)]
    elif args.action == "top":
        result = corpus.top_tasks_by_language_count(limit=args.limit)
    elif args.action == "features":
        result = corpus.features_index()
    else:
        print(f"unknown action: {args.action}", file=sys.stderr)
        return 2
    if args.json or isinstance(result, (list, dict)):
        print(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False))
    else:
        print(result)
    return 0


def handle_analyze_python(args: argparse.Namespace) -> int:
    """Run Phase-2 tree-sitter analysis on a repository and print stats."""
    try:
        if args.snapshot_file:
            snapshot_path = Path(args.snapshot_file)
            previous = load_repo_snapshot(snapshot_path) if snapshot_path.exists() else None
            snapshot = build_repo_snapshot(args.root, glob=args.glob, previous=previous)
            save_repo_snapshot(snapshot, snapshot_path)
            stats = snapshot.stats()
            stats["snapshot_file"] = str(snapshot_path)
        else:
            repo = analyze_python_repo(args.root, glob=args.glob)
            stats = repo.stats()
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(stats, indent=2, sort_keys=True))
    else:
        for key, value in stats.items():
            print(f"{key}: {value}")
    return 0


def handle_codegraph_sync(args: argparse.Namespace) -> int:
    """Refresh the persisted incremental codegraph snapshot."""
    repo = Path(args.repo).resolve()
    snapshot_path = Path(args.snapshot_file)
    if not snapshot_path.is_absolute():
        snapshot_path = repo / snapshot_path
    root = repo
    try:
        previous = load_repo_snapshot(snapshot_path) if snapshot_path.exists() else None
        snapshot = build_repo_snapshot(str(root), glob=args.glob, previous=previous)
        save_repo_snapshot(snapshot, snapshot_path)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"codegraph sync failed: {exc}", file=sys.stderr)
        return 1
    result = snapshot.stats()
    result["root"] = str(root)
    result["snapshot_file"] = str(snapshot_path)
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(
            f"codegraph sync: {result['reanalyzed_files']} reanalyzed, "
            f"{result['reused_files']} reused, {result['snapshot_files']} total"
        )
    return 0


_HOOK_START = "# >>> gither codegraph hook >>>"
_HOOK_END = "# <<< gither codegraph hook <<<"


def handle_install_codegraph_hook(args: argparse.Namespace) -> int:
    """Install a repeatable post-commit hook without replacing other hooks."""
    repo = Path(args.repo).resolve()
    git_dir = repo / ".git"
    if not git_dir.is_dir():
        print(f"not a Git working tree: {repo}", file=sys.stderr)
        return 1
    hook_path = git_dir / "hooks" / "post-commit"
    hook_path.parent.mkdir(parents=True, exist_ok=True)
    existing = hook_path.read_text() if hook_path.exists() else "#!/bin/sh\n"
    start = existing.find(_HOOK_START)
    end = existing.find(_HOOK_END)
    if start >= 0 and end >= start:
        end += len(_HOOK_END)
        existing = existing[:start].rstrip() + "\n" + existing[end:].lstrip("\n")
    command = shutil.which("gither") or f"{shlex_quote(sys.executable)} -m gither"
    block = (
        f"{_HOOK_START}\n"
        "# Keep commit success independent from optional analysis dependencies.\n"
        f"{command} codegraph-sync --repo \"$(git rev-parse --show-toplevel)\" || "
        "echo 'gither: codegraph sync failed; commit was created' >&2\n"
        f"{_HOOK_END}"
    )
    content = existing.rstrip() + "\n\n" + block + "\n"
    hook_path.write_text(content)
    hook_path.chmod(hook_path.stat().st_mode | 0o111)
    print(f"installed codegraph post-commit hook: {hook_path}")
    return 0


def handle_value_model(_args: argparse.Namespace) -> int:
    """Print the Gither knowledge ownership model."""
    print(value_model())
    return 0


def handle_enrichment_score(args: argparse.Namespace) -> int:
    """Score contributors from a pull-request evidence export."""
    scores = score_contributors(load_pull_request_evidence(Path(args.input)))
    if args.json:
        print(json.dumps([score.to_json() for score in scores], indent=2, sort_keys=True))
        return 0
    if not scores:
        print("no merged pull-request evidence found")
        return 1
    for score in scores:
        repos = ", ".join(score.repos) or "(unscoped)"
        print(
            f"{score.author}: {score.score} points, "
            f"{score.merged_prs} merged PR(s), repos: {repos}"
        )
    return 0


def handle_peer(args: argparse.Namespace) -> int:
    """Show this node's peer identity, creating one on first use or with --new."""
    key_path = Path(args.repo).resolve() / ".gither" / "identity" / "node.key"
    created = False
    if args.new or not key_path.exists():
        identity = PeerIdentity.generate()
        key_path.parent.mkdir(parents=True, exist_ok=True)
        key_path.write_text(identity.seed_hex() + "\n")
        key_path.chmod(0o600)
        created = True
    else:
        identity = PeerIdentity.from_seed_hex(key_path.read_text())
    payload = {
        "did": identity.did(),
        "node_id": identity.node_id(),
        "public_key": identity.public.hex(),
        "key_path": str(key_path),
        "created": created,
    }
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
        return 0
    print(f"{'created' if created else 'loaded'} peer identity at {key_path}")
    print(f"did:      {payload['did']}")
    print(f"node id:  {payload['node_id']}")
    return 0


def _load_or_create_node(repo: Path) -> PeerIdentity:
    """Load this node's identity from .gither/identity/node.key, creating it if absent."""
    key_path = repo / ".gither" / "identity" / "node.key"
    if key_path.exists():
        return PeerIdentity.from_seed_hex(key_path.read_text())
    identity = PeerIdentity.generate()
    key_path.parent.mkdir(parents=True, exist_ok=True)
    key_path.write_text(identity.seed_hex() + "\n")
    key_path.chmod(0o600)
    return identity


def handle_rad_id(args: argparse.Namespace) -> int:
    """Initialize the repository identity (with --name) or show the existing one."""
    repo = Path(args.repo).resolve()
    rad_path = repo / ".gither" / "identity" / "rad.json"
    node = _load_or_create_node(repo)
    if args.name:
        delegates = tuple(args.delegate) or (node.did(),)
        doc = IdentityDoc(args.name, args.description, delegates, args.threshold)
        signers = (node,) if node.did() in delegates else ()
        signed = collect_signatures(doc, signers)
        rad_path.write_text(json.dumps(signed.to_json(), indent=2, sort_keys=True) + "\n")
    elif rad_path.exists():
        signed = SignedIdentity.from_json(json.loads(rad_path.read_text()))
    else:
        print("no repository identity yet; initialize with: gither rad-id --name <name>")
        return 1
    payload = {
        "rid": signed.doc.rid(),
        "name": signed.doc.name,
        "delegates": list(signed.doc.delegates),
        "threshold": signed.doc.threshold,
        "valid_signatures": signed.valid_signature_count(),
        "verified": signed.is_verified(),
    }
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
        return 0
    print(f"rid:       {payload['rid']}")
    print(f"name:      {payload['name']}")
    print(f"delegates: {payload['threshold']}-of-{len(payload['delegates'])} threshold")
    print(f"verified:  {payload['verified']} ({payload['valid_signatures']} valid signature(s))")
    return 0 if payload["verified"] else 1


def handle_sigrefs(args: argparse.Namespace) -> int:
    """Sign this node's published refs, or verify the stored signed-ref set."""
    repo = Path(args.repo).resolve()
    sigrefs_path = repo / ".gither" / "identity" / "sigrefs.json"
    if args.verify:
        if not sigrefs_path.exists():
            print("no sigrefs yet; publish with: gither sigrefs")
            return 1
        signed = SignedRefs.from_json(json.loads(sigrefs_path.read_text()))
    else:
        node = _load_or_create_node(repo)
        signed = sign_repo_refs(repo, node, args.pattern)
        sigrefs_path.write_text(json.dumps(signed.to_json(), indent=2, sort_keys=True) + "\n")
    payload = {
        "node_id": signed.node_id,
        "ref_count": len(signed.refs),
        "refs": signed.as_dict(),
        "verified": signed.is_verified(),
    }
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
        return 0
    print(f"node id:  {signed.node_id}")
    print(f"refs:     {payload['ref_count']} published")
    for name, oid in signed.refs:
        print(f"  {name} {oid[:12]}")
    print(f"verified: {payload['verified']}")
    return 0 if payload["verified"] else 1


def handle_announce(args: argparse.Namespace) -> int:
    """Emit the signed gossip announcements (inventory + refs) a peer would broadcast."""
    repo = Path(args.repo).resolve()
    rad_path = repo / ".gither" / "identity" / "rad.json"
    if not rad_path.exists():
        print("no repository identity yet; initialize with: gither rad-id --name <name>")
        return 1
    rid = SignedIdentity.from_json(json.loads(rad_path.read_text())).doc.rid()
    node = _load_or_create_node(repo)
    signed = sign_repo_refs(repo, node, args.pattern)
    timestamp = int(time.time())
    refs_ann = announce_refs(signed, rid, node, timestamp)
    inv_ann = announce_inventory((rid,), node, timestamp)
    print(json.dumps({"refs": refs_ann.to_json(), "inventory": inv_ann.to_json()}, indent=2, sort_keys=True))
    return 0


def handle_web3_fork_feature(args: argparse.Namespace) -> int:
    """Print the named Web3 fork feature spec."""
    if args.json:
        print(web3_fork_feature_json(), end="")
    else:
        print(web3_fork_feature_markdown())
    return 0


def handle_p2p_manifest(args: argparse.Namespace) -> int:
    """Export a content-addressed p2p repository manifest."""
    workspace = load_workspace(Path(args.workspace))
    manifest = build_p2p_manifest(workspace)
    if args.output:
        write_p2p_manifest(Path(args.output), manifest)
    if args.json or not args.output:
        print(json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False))
    else:
        available = sum(1 for record in manifest["records"] if record["state"]["available"])
        print(
            f"wrote {args.output}: {manifest['count']} repos, "
            f"{available} available, id {manifest['manifestId']}"
        )
    return 0


def handle_p2p_verify(args: argparse.Namespace) -> int:
    """Verify a content-addressed p2p repository manifest."""
    report = verify_p2p_manifest(load_p2p_manifest(Path(args.manifest)))
    if args.json:
        print(json.dumps(report.to_json(), indent=2, sort_keys=True))
    else:
        print(f"manifest: {report.manifest_id or '(missing)'}")
        print(f"records: {report.record_count}")
        print(f"verify: {'ok' if report.ok else 'FAILED'}")
        for error in report.errors:
            print(f"  - {error}")
    return 0 if report.ok else 1


def handle_explain(_args: argparse.Namespace) -> int:
    """Print the Gither workflow explanation."""
    print(EXPLAIN_TEXT)
    return 0


def _print_repo_snapshot(value: dict[str, object]) -> None:
    print(f"repo: {value['name']}")
    print(f"path: {value['path']}")
    print(f"branch: {value['branch']}")
    print(f"head: {str(value['head'])[:12]}")
    print(f"dirty: {value['dirty']}")
    changed = value.get("changed_files", [])
    if changed:
        print("changed files:")
        for item in changed:
            print(f"  - {item}")


def _print_python_audit(value: dict[str, object]) -> None:
    print(f"python root: {value['root']}")
    print(f"files checked: {value['files_checked']}")
    print(f"python audit: {'ok' if value['ok'] else 'issues'}")
    for error in value["syntax_errors"]:
        print(f"  syntax: {error}")
    for symbol in value["symbols"]:
        if symbol["ok"]:
            continue
        missing = ", ".join(symbol["missing_annotations"]) or "none"
        print(
            f"  {symbol['file']}:{symbol['line']} {symbol['kind']} {symbol['name']} "
            f"docstring={symbol['has_docstring']} missing_annotations={missing} "
            f"body_lines={symbol['body_lines']}"
        )


EXPLAIN_TEXT = """Gither workflow:

1. Own the codebase in Gither, not in GitHub or GitLab.
2. Discover or maintain a workspace manifest.
3. Route a user request to the most likely repository.
4. Inspect the repository state before editing.
5. Make the smallest coherent code change.
6. Write a versioned change note with background and tests.
7. Run repo-local tests and the Gither gate.
8. Attach accepted code to Knitweb dependency records and Pulse usage receipts.
9. Mirror outward only after Gither accepts the change.

Git remains a low-level object store and transport for now.
GitHub and GitLab are optional mirrors, not the source of authority.
Gither rewards actual software usage, not commit volume.
"""


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
