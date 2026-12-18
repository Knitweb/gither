import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gither.cli import main
from gither.knowledge import canonical_hash, index_python_repository, merge_indices, write_index
from gither.mcp_server import create_mcp
from gither.retrieval import (
    GRAPH_QUERIES, MAX_QUERY_DEPTH, ancestry, callees, callers, dependencies, dependents, graph_query, load_index,
)
from gither.web import create_app
from test_references import write_pkg


def _index(root: Path) -> dict:
    return index_python_repository(write_pkg(root), repo_name="pkg")


def _id(index: dict, path: str, symbol: str | None) -> str:
    return next(atom["atom_id"] for atom in index["atoms"]
                if atom["path"] == f"src/pkg/{path}" and atom["symbol"] == symbol)


def _label(row: dict) -> str:
    if row["kind"] == "external":
        return f"external:{row['symbol']}"
    return f"{row['path'].removeprefix('src/pkg/')}:{row['symbol'] or '<module>'}"


def _rows(answer: dict) -> list[tuple[int, str, str]]:
    return [(row["distance"], row["relation"], _label(row)) for row in answer["results"]]


def _external(index: dict, name: str) -> str:
    return next(node["node_id"] for node in index["externals"] if node["name"] == name)


def test_callers_and_callees_are_find_references(tmp_path: Path):
    index = _index(tmp_path / "repo")
    helper = _id(index, "impl.py", "helper")
    found = callers(index, helper)
    assert _rows(found) == [(1, "CALLS", "app.py:local_import"), (1, "CALLS", "app.py:run")]
    assert found["index_root"] == index["root"] and found["subject"] == helper
    assert _rows(callees(index, _id(index, "app.py", "run"))) == [
        (1, "CALLS", "impl.py:Shape"), (1, "CALLS", "impl.py:Shape.describe"),
        (1, "CALLS", "impl.py:Shape.make"), (1, "CALLS", "impl.py:helper"),
    ]
    rebound = callees(index, _id(index, "app.py", "rebound"))
    assert rebound["results"] == []
    assert [(row["name"], len(row["edge_ids"])) for row in rebound["unresolved"]] == [("helper", 1)]


def test_dependents_walk_callers_and_importers_within_the_depth_window(tmp_path: Path):
    index = _index(tmp_path / "repo")
    helper = _id(index, "impl.py", "helper")
    # ``local_import`` both imports and calls helper; it appears once, cited by the first edge in id order.
    assert _rows(dependents(index, helper, depth=1)) == [
        (1, "IMPORTS_FROM", "__init__.py:<module>"), (1, "IMPORTS_FROM", "app.py:<module>"),
        (1, "IMPORTS_FROM", "app.py:local_import"), (1, "CALLS", "app.py:run"),
    ]
    assert _rows(dependents(index, helper, depth=3))[4:] == [(2, "CALLS", "app.py:main")]
    assert _rows(dependents(index, _id(index, "impl.py", None), depth=1)) == [
        (1, "DEPENDS_ON", "__init__.py:<module>"), (1, "DEPENDS_ON", "app.py:<module>"),
        (1, "DEPENDS_ON", "app.py:local_import"),
    ]
    # An external package is a node too: its dependents are the atoms importing it.
    assert _rows(dependents(index, _external(index, "json"), depth=2)) == [
        (1, "DEPENDS_ON", "impl.py:<module>"), (2, "DEPENDS_ON", "__init__.py:<module>"),
        (2, "DEPENDS_ON", "app.py:<module>"), (2, "DEPENDS_ON", "app.py:local_import"),
    ]


def test_ancestry_is_the_defines_chain_then_imports(tmp_path: Path):
    index = _index(tmp_path / "repo")
    describe = ancestry(index, _id(index, "impl.py", "Shape.describe"), depth=1)
    assert _rows(describe) == [(1, "DEFINES", "impl.py:Shape"), (2, "DEFINES", "impl.py:<module>"),
                               (3, "DEPENDS_ON", "external:json")]
    assert describe["unresolved"] == []  # external packages are nodes now, not unresolved names
    run = ancestry(index, _id(index, "app.py", "run"), depth=1)
    assert _rows(run) == [
        (1, "DEFINES", "app.py:<module>"), (2, "DEPENDS_ON", "external:fast"), (2, "IMPORTS_FROM", "external:fast.speed"),
        (2, "DEPENDS_ON", "__init__.py:<module>"), (2, "DEPENDS_ON", "impl.py:<module>"),
        (2, "IMPORTS_FROM", "impl.py:Shape"), (2, "IMPORTS_FROM", "impl.py:helper"),
    ]
    assert _rows(ancestry(index, _id(index, "app.py", "run"), depth=2))[7:] == [(3, "DEPENDS_ON", "external:json")]
    # A function-local import is the function's own: its ancestry starts there.
    local = ancestry(index, _id(index, "app.py", "local_import"), depth=1)
    assert (2, "IMPORTS_FROM", "impl.py:helper") in _rows(local)


def test_dependencies_list_in_repo_external_and_unresolved_imports(tmp_path: Path):
    index = _index(tmp_path / "repo")
    answer = dependencies(index, _id(index, "app.py", None))
    assert _rows(answer) == [
        (1, "DEPENDS_ON", "external:fast"), (1, "IMPORTS_FROM", "external:fast.speed"),
        (1, "DEPENDS_ON", "__init__.py:<module>"), (1, "DEPENDS_ON", "impl.py:<module>"),
        (1, "IMPORTS_FROM", "impl.py:<module>"), (1, "IMPORTS_FROM", "impl.py:Shape"),
        (1, "IMPORTS_FROM", "impl.py:helper"),
    ]
    assert answer["unresolved"] == []
    assert dependencies(index, _id(index, "impl.py", "helper"))["results"] == []


def test_answers_are_deterministic_across_replicas(tmp_path: Path):
    full = _index(tmp_path / "a")
    replica = _index(tmp_path / "b" / "replica")
    other = tmp_path / "other"
    other.mkdir()
    (other / "tool.py").write_text("def helper():\n    return 1\n", encoding="utf-8")
    node = merge_indices(full, index_python_repository(other, repo_name="other"))
    subjects = (_id(full, "impl.py", "helper"), _id(full, "app.py", None), _external(full, "json"))
    for query, subject in ((query, subject) for query in GRAPH_QUERIES for subject in subjects):
        local = graph_query(replica, query, subject)
        assert local == graph_query(full, query, subject)
        on_node = graph_query(node, query, subject)
        assert on_node["result_id"] == local["result_id"] and on_node["results"] == local["results"]
        assert on_node["index_root"] != local["index_root"]  # the graph it came from is still named
        body = {key: value for key, value in local.items() if key not in {"result_id", "index_root"}}
        assert local["result_id"] == canonical_hash(body)


def test_unknown_ids_and_out_of_window_depths_are_refused(tmp_path: Path):
    index = _index(tmp_path / "repo")
    helper = _id(index, "impl.py", "helper")
    unresolved_name = canonical_hash({"repo": "pkg", "symbol_reference": "dumps"})
    for query in GRAPH_QUERIES:
        with pytest.raises(KeyError):
            graph_query(index, query, unresolved_name)
    for depth in (0, MAX_QUERY_DEPTH + 1, True):
        with pytest.raises(ValueError):
            dependents(index, helper, depth=depth)
        with pytest.raises(ValueError):
            ancestry(index, helper, depth=depth)
    with pytest.raises(ValueError):
        graph_query(index, "callers-of-callers", helper)
    with pytest.raises(ValueError):  # every query shares the window, also those that ignore depth
        graph_query(index, "callers", helper, depth=MAX_QUERY_DEPTH + 1)


def test_pre_resolution_indexes_still_load_and_answer(tmp_path: Path):
    # A v2 index written before resolution: every CALLS/IMPORTS edge targets a hashed name.
    index = _index(tmp_path / "repo")
    atoms = {atom["atom_id"]: atom for atom in index["atoms"]}
    old_edges = [edge for edge in index["edges"] if edge["relation"] == "DEFINES"]
    for atom in index["atoms"]:
        for relation, key, names in (("IMPORTS", "external_module", atom["imports"] if atom["kind"] == "module" else ()),
                                     ("CALLS", "symbol_reference", atom["calls"] if atom["kind"] != "module" else ())):
            for name in names:
                target = canonical_hash({"repo": "pkg", key: name})
                edge = {"source": atom["atom_id"], "target": target, "relation": relation, "authority": "hard"}
                old_edges.append({**edge, "evidence": ["python-ast"], "confidence": None, "edge_id": canonical_hash(edge)})
    old = {**{key: value for key, value in index.items() if key != "externals"}, "edges": old_edges, "root": canonical_hash({
        "atoms": sorted(atoms), "implementations": sorted(item["implementation_id"] for item in index["implementations"]),
        "edges": sorted(edge["edge_id"] for edge in old_edges)})}
    loaded = load_index(write_index(old, tmp_path / "old"))
    run = _id(loaded, "app.py", "run")
    assert callers(loaded, _id(loaded, "impl.py", "helper"))["results"] == []
    answer = callees(loaded, run)
    assert answer["results"] == []
    assert [row["name"] for row in answer["unresolved"]] == ["Shape", "describe", "exported_helper", "helper", "make"]
    assert _rows(ancestry(loaded, run)) == [(1, "DEFINES", "app.py:<module>")]
    # Legacy ``IMPORTS`` edges are still followed, their names recovered from the module's ``imports``.
    assert [row["name"] for row in ancestry(loaded, run)["unresolved"]] == ["fast", "impl", "pkg", "pkg.impl"]


def test_graph_queries_over_rest(tmp_path: Path):
    index = _index(tmp_path / "repo")
    client = TestClient(create_app(write_index(index, tmp_path / "index")))
    helper = _id(index, "impl.py", "helper")
    response = client.get(f"/v1/atoms/{helper}/callers")
    assert response.status_code == 200
    assert response.json() == json.loads(json.dumps(callers(index, helper)))
    assert client.get(f"/v1/atoms/{helper}/dependents", params={"depth": 2}).json()["depth"] == 2
    assert client.get(f"/v1/atoms/{helper}/ancestry").json()["query"] == "ancestry"
    app = _id(index, "app.py", None)
    assert client.get(f"/v1/atoms/{app}/dependencies").json() == json.loads(json.dumps(dependencies(index, app)))
    assert client.get(f"/v1/atoms/{_external(index, 'json')}/dependents").json()["results"][0]["relation"] == "DEPENDS_ON"
    assert client.get("/v1/atoms/sha256:unknown/callees").status_code == 404
    assert client.get(f"/v1/atoms/{helper}/dependents", params={"depth": 0}).status_code == 422
    assert client.get(f"/v1/atoms/{helper}/dependents", params={"depth": MAX_QUERY_DEPTH + 1}).status_code == 422
    assert client.get(f"/v1/atoms/{helper}/siblings").status_code == 422


def _call(server, name: str, arguments: dict) -> dict:
    result = asyncio.run(server.call_tool(name, arguments))
    if isinstance(result, tuple):  # mcp 1.x may return (content, structured)
        result = result[0]
    content = getattr(result, "content", result)  # mcp 2.x returns CallToolResult
    return json.loads(content[0].text)


def test_graph_queries_over_mcp(tmp_path: Path):
    index = _index(tmp_path / "repo")
    server = create_mcp(write_index(index, tmp_path / "index"))
    helper = _id(index, "impl.py", "helper")
    expected = json.loads(json.dumps(callers(index, helper)))
    assert _call(server, "find_callers", {"atom_id": helper}) == expected
    assert _call(server, "find_callees", {"atom_id": _id(index, "app.py", "run")})["query"] == "callees"
    assert _call(server, "find_dependents", {"atom_id": helper, "depth": 2})["depth"] == 2
    assert _call(server, "get_ancestry", {"atom_id": helper})["results"][0]["relation"] == "DEFINES"
    app = _id(index, "app.py", None)
    assert _call(server, "find_dependencies", {"atom_id": app}) == json.loads(json.dumps(dependencies(index, app)))
    assert _call(server, "find_callers", {"atom_id": "sha256:unknown"})["refused"] == "unknown atom id"
    refused = _call(server, "find_dependents", {"atom_id": helper, "depth": MAX_QUERY_DEPTH + 1})
    assert refused["refused"].startswith("depth must be") and refused["index_root"] == index["root"]


def test_graph_queries_over_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    index = _index(tmp_path / "repo")
    path = str(write_index(index, tmp_path / "index"))
    helper = _id(index, "impl.py", "helper")
    assert main(["refs", "callers", helper, "--index", path]) == 0
    assert json.loads(capsys.readouterr().out) == json.loads(json.dumps(callers(index, helper)))
    assert main(["refs", "dependents", helper, "--index", path, "--depth", "2"]) == 0
    assert json.loads(capsys.readouterr().out)["depth"] == 2
    app = _id(index, "app.py", None)
    assert main(["refs", "dependencies", app, "--index", path]) == 0
    assert json.loads(capsys.readouterr().out) == json.loads(json.dumps(dependencies(index, app)))
    assert main(["refs", "callees", "sha256:unknown", "--index", path]) == 2
    assert json.loads(capsys.readouterr().err)["refused"] == "unknown atom id"
    assert main(["refs", "ancestry", helper, "--index", path, "--depth", "0"]) == 2
    assert "depth must be" in json.loads(capsys.readouterr().err)["refused"]
