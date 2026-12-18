import sys
from pathlib import Path

import pytest

from gither.knowledge import (
    index_python_repository, index_repository, merge_indices, verify_index, write_index,
)


def test_python_index_is_content_addressed_and_verifiable(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "example.py").write_text("import json\n\ndef encode(value):\n    return json.dumps(value)\n", encoding="utf-8")
    index = index_python_repository(repo, repo_name="example", license_name="Apache-2.0")
    assert len(index["atoms"]) == 2
    assert any(edge["relation"] == "DEFINES" and edge["authority"] == "hard" for edge in index["edges"])
    assert any(edge["relation"] == "CALLS" for edge in index["edges"])
    assert verify_index(index) == []
    graph = write_index(index, tmp_path / "index")
    assert graph.exists()
    assert len(index["implementations"]) == 2
    assert [node["name"] for node in index["externals"]] == ["json"]
    assert len(list((tmp_path / "index" / "objects").glob("*.json"))) == 5  # 2 atoms, 2 implementations, json


def test_merge_indices_combines_two_repo_graphs_without_id_collisions(tmp_path: Path):
    repo_a = tmp_path / "repo_a"
    repo_a.mkdir()
    (repo_a / "shared_name.py").write_text("def handler():\n    return 1\n", encoding="utf-8")
    repo_b = tmp_path / "repo_b"
    repo_b.mkdir()
    (repo_b / "shared_name.py").write_text("def handler():\n    return 2\n", encoding="utf-8")

    index_a = index_python_repository(repo_a, repo_name="repo_a")
    index_b = index_python_repository(repo_b, repo_name="repo_b")
    merged = merge_indices(index_a, index_b)

    assert len(merged["atoms"]) == len(index_a["atoms"]) + len(index_b["atoms"])
    atom_ids = {atom["atom_id"] for atom in merged["atoms"]}
    assert len(atom_ids) == len(merged["atoms"])  # no collisions despite identical function name
    assert verify_index(merged) == []


def test_merge_indices_is_idempotent_for_overlapping_input(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "example.py").write_text("def handler():\n    return 1\n", encoding="utf-8")
    index = index_python_repository(repo, repo_name="repo")

    merged_once = merge_indices(index)
    merged_twice = merge_indices(index, index)

    assert merged_once["atoms"] == merged_twice["atoms"]
    assert merged_once["root"] == merged_twice["root"]


def test_pilot_language_modules_are_admitted_without_fake_semantic_edges(tmp_path: Path):
    repo = tmp_path / "polyglot"
    repo.mkdir()
    for suffix in ("ts", "go", "rs", "java"):
        (repo / f"example.{suffix}").write_text("// source fixture\n", encoding="utf-8")
    index = index_repository(repo, repo_name="polyglot")
    languages = {atom["language"] for atom in index["atoms"]}
    assert {"typescript", "go", "rust", "java"} <= languages
    assert index["parser_capabilities"]["typescript"] is True
    assert verify_index(index) == []


_SHAPES = '''import math


def area(radius):
    return math.pi * radius ** 2


class Circle:
    def __init__(self, radius):
        self.radius = radius

    def area(self):
        return area(self.radius)

    async def grow(self, factor):
        return Circle(self.radius * factor)

    class Unit:
        def scale(self):
            return 1
'''


def _shapes_repo(root: Path) -> Path:
    root.mkdir(parents=True)
    (root / "shapes.py").write_text(_SHAPES, encoding="utf-8")
    return root


def test_methods_and_nested_classes_get_one_qualified_atom_each(tmp_path: Path):
    index = index_python_repository(_shapes_repo(tmp_path / "repo"), repo_name="shapes")
    symbols = [atom["symbol"] for atom in index["atoms"]]
    assert sorted(symbols, key=str) == sorted([
        None, "area", "Circle", "Circle.__init__", "Circle.area", "Circle.grow",
        "Circle.Unit", "Circle.Unit.scale",
    ], key=str)
    assert len(symbols) == len(set(symbols))  # exactly one atom per symbol
    by_symbol = {atom["symbol"]: atom for atom in index["atoms"]}
    assert by_symbol["Circle.grow"]["kind"] == "function"
    assert by_symbol["Circle.grow"]["signature"] == "grow(self, factor)"
    assert by_symbol["Circle.Unit"]["kind"] == "class"
    assert by_symbol["area"]["atom_id"] != by_symbol["Circle.area"]["atom_id"]
    assert verify_index(index) == []


def test_classes_define_their_methods_and_nested_classes(tmp_path: Path):
    index = index_python_repository(_shapes_repo(tmp_path / "repo"), repo_name="shapes")
    names = {atom["atom_id"]: atom["symbol"] or "<module>" for atom in index["atoms"]}
    defines = {(names[edge["source"]], names[edge["target"]])
               for edge in index["edges"] if edge["relation"] == "DEFINES"}
    assert defines == {
        ("<module>", "area"), ("<module>", "Circle"),
        ("Circle", "Circle.__init__"), ("Circle", "Circle.area"), ("Circle", "Circle.grow"),
        ("Circle", "Circle.Unit"), ("Circle.Unit", "Circle.Unit.scale"),
    }
    assert all(edge["authority"] == "hard" for edge in index["edges"] if edge["relation"] == "DEFINES")
    calls = {(names[edge["source"]], names.get(edge["target"], edge["target"]))
             for edge in index["edges"] if edge["relation"] == "CALLS"}
    # Calls now target atom ids. ``area()`` inside ``Circle.area`` is the
    # module-level function: class scope is not visible inside a method.
    assert calls == {("Circle.grow", "Circle"), ("Circle.area", "area")}


def test_reindexing_is_byte_identical_across_locations(tmp_path: Path):
    first = index_python_repository(_shapes_repo(tmp_path / "a" / "checkout"), repo_name="shapes")
    again = index_python_repository(tmp_path / "a" / "checkout", repo_name="shapes")
    elsewhere = index_python_repository(_shapes_repo(tmp_path / "b" / "other-dir"), repo_name="shapes")
    ids = [atom["atom_id"] for atom in first["atoms"]]
    assert ids == [atom["atom_id"] for atom in again["atoms"]]
    assert ids == [atom["atom_id"] for atom in elsewhere["atoms"]]
    assert first["root"] == again["root"] == elsewhere["root"]


# normalized_ast_hash hashes ast.dump(), whose default output changes in 3.13
# (show_empty) and 3.15 (Load()), so the golden ids are pinned to CI's 3.12.
@pytest.mark.skipif(sys.version_info[:2] != (3, 12), reason="golden ids computed with Python 3.12 ast.dump")
def test_existing_symbol_ids_are_unchanged_by_method_indexing(tmp_path: Path):
    # Golden ids produced before methods were indexed: persisted v2 indexes and
    # receipts that cite module, top-level function or class atoms stay valid.
    index = index_python_repository(_shapes_repo(tmp_path / "repo"), repo_name="golden")
    by_symbol = {atom["symbol"]: atom["atom_id"] for atom in index["atoms"]}
    assert by_symbol[None] == "sha256:4f3bb6b094fff9a53818210ad6939f6351e9aca6d14d0d1c4a503221e472319c"
    assert by_symbol["area"] == "sha256:72d6cef0436ee172ce1057fe409f43b9c6d9c276f50fea4f1411ca7fb6efa1f9"
    assert by_symbol["Circle"] == "sha256:6b486bf73abfc77b92c84b4fa9b6a9667399c15698ae1946965b9303fc90d46f"
    assert index["schema"] == "gither.code-knowledge.v2"


def test_identical_redefinition_yields_one_atom(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "dup.py").write_text("class A:\n    def f(self):\n        return 1\n\n    def f(self):\n        return 1\n",
                                 encoding="utf-8")
    index = index_python_repository(repo, repo_name="dup")
    assert [atom["symbol"] for atom in index["atoms"]].count("A.f") == 1
    assert verify_index(index) == []


def test_conditional_definitions_are_symbols_of_their_scope(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "cond.py").write_text(
        "try:\n    from fast import speed\nexcept ImportError:\n    def speed():\n        return 0\n\n"
        "class Engine:\n    if True:\n        def start(self):\n            return 1\n    else:\n        def stop(self):\n            return 0\n\n"
        "def outer():\n    def closure():\n        return 2\n    return closure\n",
        encoding="utf-8")
    index = index_python_repository(repo, repo_name="cond")
    names = {atom["atom_id"]: atom["symbol"] or "<module>" for atom in index["atoms"]}
    assert sorted(names.values()) == ["<module>", "Engine", "Engine.start", "Engine.stop", "outer", "speed"]
    defines = {(names[edge["source"]], names[edge["target"]])
               for edge in index["edges"] if edge["relation"] == "DEFINES"}
    assert ("Engine", "Engine.start") in defines and ("Engine", "Engine.stop") in defines
    assert ("<module>", "speed") in defines
    assert verify_index(index) == []


def test_redefined_class_keeps_defines_edge_to_identical_method(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "redef.py").write_text(
        "class A:\n    def f(self):\n        return 1\n\n"
        "class A:\n    def f(self):\n        return 1\n\n    def g(self):\n        return 2\n",
        encoding="utf-8")
    index = index_python_repository(repo, repo_name="redef")
    class_ids = [atom["atom_id"] for atom in index["atoms"] if atom["symbol"] == "A"]
    method_id = next(atom["atom_id"] for atom in index["atoms"] if atom["symbol"] == "A.f")
    assert len(class_ids) == 2
    for class_id in class_ids:
        assert any(edge["relation"] == "DEFINES" and edge["source"] == class_id and edge["target"] == method_id
                   for edge in index["edges"])
    edge_ids = [edge["edge_id"] for edge in index["edges"]]
    assert len(edge_ids) == len(set(edge_ids))
    assert verify_index(index) == []
