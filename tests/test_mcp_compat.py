import asyncio
import json
from pathlib import Path

from gither.knowledge import index_python_repository, write_index
from gither.mcp_server import create_mcp


def _call(server, name: str, arguments: dict) -> dict:
    result = asyncio.run(server.call_tool(name, arguments))
    if isinstance(result, tuple):  # mcp 1.x may return (content, structured)
        result = result[0]
    content = getattr(result, "content", result)  # mcp 2.x returns CallToolResult
    return json.loads(content[0].text)


def test_mcp_server_serves_the_verified_index(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "example.py").write_text("def render_bundle(value):\n    return value\n", encoding="utf-8")
    index = index_python_repository(repo, repo_name="demo")
    server = create_mcp(write_index(index, tmp_path / "index"))
    found = _call(server, "search_code", {"query": "render"})
    assert found["index_root"] == index["root"]
    atom_id = found["results"][0]["atom"]["atom_id"]
    assert _call(server, "get_pattern_bundle", {"atom_id": atom_id})["subject"] == atom_id
    assert _call(server, "verify_pattern_bundle", {"atom_id": atom_id})["valid"] is True
