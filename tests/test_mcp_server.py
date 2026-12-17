import asyncio
import json
from pathlib import Path

import pytest

pytest.importorskip("mcp.server.fastmcp")  # FastMCP was renamed in mcp 2.x

from gither.knowledge import index_python_repository, write_index
from gither.mcp_server import create_mcp


def _call(server, name: str, arguments: dict) -> dict:
    result = asyncio.run(server.call_tool(name, arguments))
    content = result[0] if isinstance(result, tuple) else result
    return json.loads(content[0].text)


def test_mcp_tools_serve_method_atoms(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "shapes.py").write_text("class Circle:\n    def grow(self, factor):\n        return factor\n", encoding="utf-8")
    server = create_mcp(write_index(index_python_repository(repo, repo_name="demo"), tmp_path / "index"))
    found = _call(server, "search_code", {"query": "grow"})
    assert found["results"][0]["atom"]["symbol"] == "Circle.grow"
    atom_id = found["results"][0]["atom"]["atom_id"]
    bundle = _call(server, "get_pattern_bundle", {"atom_id": atom_id})
    assert {atom["symbol"] for atom in bundle["atoms"]} >= {"Circle", "Circle.grow"}
    assert _call(server, "verify_pattern_bundle", {"atom_id": atom_id})["valid"] is True
