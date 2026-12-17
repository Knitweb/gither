from pathlib import Path

from gither.knowledge import index_python_repository
from gither.retrieval import pattern_bundle, search, verify_bundle


def test_search_returns_a_citable_bundle(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "sample.py").write_text("def render_bundle(value):\n    return value\n", encoding="utf-8")
    index = index_python_repository(repo, repo_name="example", license_name="Apache-2.0")
    results = search(index, "render bundle")
    assert len(results) == 1
    bundle = pattern_bundle(index, results[0]["atom"]["atom_id"])
    assert bundle["index_root"] == index["root"]
    assert verify_bundle(bundle, index)
    bundle["atoms"][0]["symbol"] = "forged"
    assert not verify_bundle(bundle, index)


def test_method_atoms_are_searchable_and_bundle_their_class(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "shapes.py").write_text(
        "class Circle:\n    def grow(self, factor):\n        return Circle()\n\n\ndef shrink(value):\n    return value\n",
        encoding="utf-8")
    index = index_python_repository(repo, repo_name="shapes")
    results = search(index, "grow")
    assert results[0]["atom"]["symbol"] == "Circle.grow"
    assert results[0]["score"] == 30  # one matched term plus the exact-name bonus
    method_id = results[0]["atom"]["atom_id"]
    bundle = pattern_bundle(index, method_id)
    class_id = next(atom["atom_id"] for atom in index["atoms"] if atom["symbol"] == "Circle")
    assert class_id in {atom["atom_id"] for atom in bundle["atoms"]}
    assert any(edge["relation"] == "DEFINES" and edge["source"] == class_id and edge["target"] == method_id
               for edge in bundle["edges"])
    assert verify_bundle(bundle, index)
