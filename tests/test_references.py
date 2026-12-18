from pathlib import Path

from gither.knowledge import canonical_hash, index_python_repository, verify_index

_INIT = "from .impl import helper\n"

_IMPL = '''import json


def helper(value):
    return json.dumps(value)


class Base:
    def ping(self):
        return 1


class Shape(Base):
    def __init__(self, size):
        self.size = size
        self.callback = None

    def area(self):
        return self.size * self.size

    def describe(self):
        self.ping()
        self.callback()
        return self.area()

    @classmethod
    def unit(cls):
        return cls.make(1)

    @classmethod
    def make(cls, size):
        return cls(size)


class Error(ValueError):
    def explain(self):
        return self.args_text()
'''

_APP = '''from . import impl
from .impl import Shape
from pkg import helper as exported_helper
import pkg.impl


def run(size):
    shape = Shape(size)
    shape.describe()
    impl.helper(size)
    pkg.impl.helper(size)
    exported_helper(size)
    return Shape.make(size)


def shadowed(helper):
    return helper(1)


def rebound():
    helper = len
    return helper([])


def local_import():
    from .impl import helper
    return helper(2)


try:
    from fast import speed
except ImportError:
    def speed():
        return 0


def fallback():
    return speed()


def main():
    return run(3)


if __name__ == "__main__":
    main()
'''


def write_pkg(root: Path) -> Path:
    """A src-layout package exercising every resolution rule (shared with the query tests)."""
    package = root / "src" / "pkg"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(_INIT, encoding="utf-8")
    (package / "impl.py").write_text(_IMPL, encoding="utf-8")
    (package / "app.py").write_text(_APP, encoding="utf-8")
    return root


def _label(atom: dict) -> str:
    return f"{atom['path'].removeprefix('src/pkg/')}:{atom['symbol'] or '<module>'}"


def _edges(index: dict, relation: str) -> tuple[set[tuple[str, str]], dict[str, set[str]]]:
    """Resolved (source, target) label pairs, and unresolved target hashes per source label."""
    labels = {atom["atom_id"]: _label(atom) for atom in index["atoms"]}
    resolved: set[tuple[str, str]] = set()
    unresolved: dict[str, set[str]] = {}
    for edge in index["edges"]:
        if edge["relation"] != relation:
            continue
        if edge["target"] in labels:
            resolved.add((labels[edge["source"]], labels[edge["target"]]))
        else:
            unresolved.setdefault(labels[edge["source"]], set()).add(edge["target"])
    return resolved, unresolved


def _name(call: str) -> str:
    return canonical_hash({"repo": "pkg", "symbol_reference": call})


def test_calls_resolve_by_scope_imports_and_receiver(tmp_path: Path):
    index = index_python_repository(write_pkg(tmp_path / "repo"), repo_name="pkg")
    assert verify_index(index) == []
    resolved, unresolved = _edges(index, "CALLS")
    assert resolved == {
        ("app.py:run", "impl.py:Shape"), ("app.py:run", "impl.py:Shape.describe"),
        ("app.py:run", "impl.py:helper"), ("app.py:run", "impl.py:Shape.make"),
        ("app.py:local_import", "impl.py:helper"), ("app.py:main", "app.py:run"),
        ("app.py:<module>", "app.py:main"),
        ("impl.py:Shape.describe", "impl.py:Base.ping"), ("impl.py:Shape.describe", "impl.py:Shape.area"),
        ("impl.py:Shape.unit", "impl.py:Shape.make"),
    }
    # Never guessed: parameters, local rebinding, a def/import clash, instance
    # attributes, external bases, ``cls(...)`` and third-party or builtin calls.
    assert unresolved == {
        "app.py:shadowed": {_name("helper")},
        "app.py:rebound": {_name("helper")},
        "app.py:fallback": {_name("speed")},
        "impl.py:helper": {_name("dumps")},
        "impl.py:Shape.describe": {_name("callback")},
        "impl.py:Shape.make": {_name("cls")},
        "impl.py:Error.explain": {_name("args_text")},
    }


def test_imports_become_typed_depends_on_and_imports_from_edges(tmp_path: Path):
    index = index_python_repository(write_pkg(tmp_path / "repo"), repo_name="pkg")
    resolved, outside = _edges(index, "DEPENDS_ON")
    assert resolved == {
        ("__init__.py:<module>", "impl.py:<module>"), ("app.py:<module>", "__init__.py:<module>"),
        ("app.py:<module>", "impl.py:<module>"), ("app.py:local_import", "impl.py:<module>"),
    }
    external = {node["node_id"]: node["name"] for node in index["externals"]}
    assert {source: {external[target] for target in targets} for source, targets in outside.items()} == {
        "impl.py:<module>": {"json"}, "app.py:<module>": {"fast"},
    }
    resolved, outside = _edges(index, "IMPORTS_FROM")
    assert resolved == {
        ("__init__.py:<module>", "impl.py:helper"), ("app.py:<module>", "impl.py:<module>"),
        ("app.py:<module>", "impl.py:Shape"), ("app.py:<module>", "impl.py:helper"),
        ("app.py:local_import", "impl.py:helper"),
    }
    assert {source: {external[target] for target in targets} for source, targets in outside.items()} == {
        "app.py:<module>": {"fast.speed"},
    }


def test_reference_edges_are_marked_and_unresolved_ids_are_unchanged(tmp_path: Path):
    index = index_python_repository(write_pkg(tmp_path / "repo"), repo_name="pkg")
    atoms = {atom["atom_id"]: atom for atom in index["atoms"]}
    externals = {node["node_id"] for node in index["externals"]}
    for edge in index["edges"]:
        if edge["relation"] == "DEFINES":
            assert edge["evidence"] == ("python-ast",)
            continue
        resolved = edge["target"] in atoms
        status = "resolved" if resolved else "external" if edge["target"] in externals else "unresolved"
        if edge["relation"] == "CALLS":
            assert edge["evidence"] == ("python-ast", status)
        else:  # import edges also carry the imported name, outside edge identity
            assert edge["evidence"][:2] == ("python-ast", status) and edge["evidence"][2]
        if resolved and edge["relation"] == "CALLS":  # the target is what the source names
            source, target = atoms[edge["source"]], atoms[edge["target"]]
            assert target["symbol"].rsplit(".", 1)[-1] in source["calls"]
    ids = [edge["edge_id"] for edge in index["edges"]]
    assert len(ids) == len(set(ids))
    helper = next(atom for atom in index["atoms"] if atom["symbol"] == "helper")
    dumps = {"source": helper["atom_id"], "target": _name("dumps"), "relation": "CALLS", "authority": "hard"}
    assert canonical_hash(dumps) in ids  # the pre-resolution edge id of an unresolved call


def test_resolution_is_location_independent(tmp_path: Path):
    first = index_python_repository(write_pkg(tmp_path / "a"), repo_name="pkg")
    second = index_python_repository(write_pkg(tmp_path / "b" / "elsewhere"), repo_name="pkg")
    assert first["root"] == second["root"]
    assert first["edges"] == second["edges"]
