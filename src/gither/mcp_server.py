"""MCP tools backed by the exact same verified index as REST and the web UI."""
from __future__ import annotations

from pathlib import Path

try:  # mcp>=2 renamed FastMCP to MCPServer with the same constructor, tool() and run()
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:  # mcp<2
    from mcp.server.fastmcp import FastMCP

from .retrieval import DEFAULT_QUERY_DEPTH, graph_query, load_index, pattern_bundle, search, verify_bundle


def _graph_answer(index_path: Path, query: str, atom_id: str, depth: int = DEFAULT_QUERY_DEPTH) -> dict:
    """Run one graph query on a freshly verified index; refuse unknown ids and bad depths as data."""
    index = load_index(index_path)
    try:
        return graph_query(index, query, atom_id, depth=depth)
    except (KeyError, ValueError) as exc:
        reason = "unknown atom id" if isinstance(exc, KeyError) else str(exc)
        return {"refused": reason, "query": query, "subject": atom_id, "index_root": index["root"]}


def create_mcp(index_path: Path) -> FastMCP:
    """Create an MCP server whose tools reload and verify the index at ``index_path`` on every call."""
    server = FastMCP(
        "gither",
        instructions=("Search verified Gither CodeAtoms and walk their resolved call/import graph. "
                      "Vector-like candidates are never facts; cite bundle or result_id and index root."),
    )

    @server.tool()
    def search_code(query: str, limit: int = 10) -> dict:
        """Find lexical candidates in the current verified Gither index."""
        index = load_index(index_path)
        return {"index_root": index["root"], "results": search(index, query, limit=limit)}

    @server.tool()
    def get_pattern_bundle(atom_id: str) -> dict:
        """Return a citation-first atom bundle and its local graph neighbourhood."""
        return pattern_bundle(load_index(index_path), atom_id)

    @server.tool()
    def verify_pattern_bundle(atom_id: str) -> dict:
        """Verify the pattern bundle against the current content-addressed index."""
        index = load_index(index_path)
        bundle = pattern_bundle(index, atom_id)
        return {"valid": verify_bundle(bundle, index), "bundle_id": bundle["bundle_id"], "index_root": index["root"]}

    @server.tool()
    def find_callers(atom_id: str) -> dict:
        """Find references: atoms whose resolved CALLS edges target this atom."""
        return _graph_answer(index_path, "callers", atom_id)

    @server.tool()
    def find_callees(atom_id: str) -> dict:
        """Atoms this atom calls, plus the calls left unresolved (builtins, third-party, dynamic)."""
        return _graph_answer(index_path, "callees", atom_id)

    @server.tool()
    def find_dependents(atom_id: str, depth: int = DEFAULT_QUERY_DEPTH) -> dict:
        """Transitive callers and importers of this atom or external package, up to ``depth`` hops."""
        return _graph_answer(index_path, "dependents", atom_id, depth)

    @server.tool()
    def get_ancestry(atom_id: str, depth: int = DEFAULT_QUERY_DEPTH) -> dict:
        """The atom's DEFINES chain (method, class, module), then what that chain imports (DEPENDS_ON, IMPORTS_FROM)."""
        return _graph_answer(index_path, "ancestry", atom_id, depth)

    @server.tool()
    def find_dependencies(atom_id: str) -> dict:
        """What this atom imports: in-repo modules and symbols, external packages, and unresolved imports."""
        return _graph_answer(index_path, "dependencies", atom_id)

    return server
