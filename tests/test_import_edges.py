"""Typed import edges (#53): DEPENDS_ON and IMPORTS_FROM, external nodes, and atom-id stability."""
import sys
from pathlib import Path

import pytest

from gither.knowledge import (
    canonical_hash, external_node, index_python_repository, index_repository, merge_indices, verify_index,
)
from gither.retrieval import ancestry, dependencies, dependents, import_resolution, pattern_bundle


def _write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def _labels(index: dict) -> dict[str, str]:
    """``path:symbol`` per atom, ``external:name`` per external node."""
    labels = {atom["atom_id"]: f"{atom['path']}:{atom['symbol'] or '<module>'}" for atom in index["atoms"]}
    labels.update((node["node_id"], f"external:{node['name']}") for node in index["externals"])
    return labels


def _typed(index: dict, relation: str) -> set[tuple[str, str]]:
    """``(source, target)`` labels of one relation; an unresolved target reads ``?name``."""
    labels = _labels(index)
    return {(labels[edge["source"]], labels.get(edge["target"], "?" + edge["evidence"][2]))
            for edge in index["edges"] if edge["relation"] == relation}


def test_relative_imports_resolve_through_packages_and_never_loop(tmp_path: Path):
    index = index_python_repository(_write(tmp_path / "repo", {
        "src/app/__init__.py": "from . import core\nfrom .core import run\n",
        "src/app/core.py": "from .util.text import slug\nfrom ...beyond import x\nimport app.missing\n\n"
                           "def run():\n    return slug(1)\n",
        "src/app/util/__init__.py": "",
        "src/app/util/text.py": "from .. import core\nfrom . import missing\n\ndef slug(value):\n    return value\n",
    }), repo_name="app")
    assert verify_index(index) == []
    assert all(edge["source"] != edge["target"] for edge in index["edges"])  # ``from . import core`` in __init__
    assert _typed(index, "DEPENDS_ON") == {
        ("src/app/__init__.py:<module>", "src/app/core.py:<module>"),
        ("src/app/core.py:<module>", "src/app/util/text.py:<module>"),
        ("src/app/core.py:<module>", "?...beyond"),  # past the top-level package: unresolved, not external
        ("src/app/core.py:<module>", "?app.missing"),  # under an in-repo top-level name: unresolved
        ("src/app/util/text.py:<module>", "src/app/core.py:<module>"),
        ("src/app/util/text.py:<module>", "src/app/util/__init__.py:<module>"),
    }
    assert _typed(index, "IMPORTS_FROM") == {
        ("src/app/__init__.py:<module>", "src/app/core.py:<module>"),
        ("src/app/__init__.py:<module>", "src/app/core.py:run"),
        ("src/app/core.py:<module>", "src/app/util/text.py:slug"),
        ("src/app/core.py:<module>", "?...beyond.x"),
        ("src/app/util/text.py:<module>", "src/app/core.py:<module>"),
        ("src/app/util/text.py:<module>", "?app.util.missing"),
    }
    assert index["externals"] == []


def test_star_imports_expand_to_all_or_public_atoms(tmp_path: Path):
    index = index_python_repository(_write(tmp_path / "repo", {
        "pkg/__init__.py": "",
        "pkg/listed.py": "__all__ = ['a', 'B']\n\ndef a():\n    pass\n\nclass B:\n    pass\n\ndef c():\n    pass\n",
        "pkg/open.py": "import json\nfrom .listed import c\n\nLIMIT = 3\n\ndef d():\n    pass\n\ndef _hidden():\n    pass\n",
        "pkg/computed.py": "__all__ = ['x'] + ['y']\n\ndef x():\n    pass\n",
        "pkg/user.py": "from .listed import *\nfrom .open import *\nfrom .computed import *\nfrom os.path import *\n",
    }), repo_name="star")
    user = {(source, target) for source, target in _typed(index, "IMPORTS_FROM") if source == "pkg/user.py:<module>"}
    # A literal __all__ decides; without one, public names bound to an atom (``c`` re-exported, not json,
    # LIMIT or _hidden); a computed __all__ cannot be read, so it yields nothing.
    assert {target for _, target in user} == {"pkg/listed.py:a", "pkg/listed.py:B", "pkg/listed.py:c", "pkg/open.py:d"}
    assert {target for source, target in _typed(index, "DEPENDS_ON") if source == "pkg/user.py:<module>"} == {
        "pkg/listed.py:<module>", "pkg/open.py:<module>", "pkg/computed.py:<module>", "external:os.path",
    }


def test_aliases_do_not_change_targets(tmp_path: Path):
    index = index_python_repository(_write(tmp_path / "repo", {
        "lib/__init__.py": "from .impl import tool as exported\n",
        "lib/impl.py": "def tool():\n    pass\n",
        "main.py": "import lib.impl as li\nfrom lib.impl import tool as t\nfrom lib import exported as e\n"
                   "import numpy as np\nimport os.path as osp\n",
    }), repo_name="alias")
    main = {target for source, target in _typed(index, "DEPENDS_ON") if source == "main.py:<module>"}
    assert main == {"lib/impl.py:<module>", "lib/__init__.py:<module>", "external:numpy", "external:os.path"}
    tool = [edge for edge in index["edges"] if edge["relation"] == "IMPORTS_FROM"
            and _labels(index)[edge["source"]] == "main.py:<module>"]
    # ``t`` and ``e`` (re-exported as ``exported``) both bind lib.impl.tool: one edge, alias-free identity.
    assert [_labels(index)[edge["target"]] for edge in tool] == ["lib/impl.py:tool"]


def test_import_cycles_are_edges_and_queries_terminate(tmp_path: Path):
    index = index_python_repository(_write(tmp_path / "repo", {
        "cyc/__init__.py": "",
        "cyc/a.py": "from . import b\n\ndef fa():\n    return b.fb()\n",
        "cyc/b.py": "from .a import fa\n\ndef fb():\n    return fa()\n",
    }), repo_name="cyc")
    assert {("cyc/a.py:<module>", "cyc/b.py:<module>"), ("cyc/b.py:<module>", "cyc/a.py:<module>")} <= \
        _typed(index, "DEPENDS_ON")
    module_a = next(atom["atom_id"] for atom in index["atoms"] if atom["path"] == "cyc/a.py" and not atom["symbol"])
    for answer in (dependents(index, module_a, depth=8), ancestry(index, module_a, depth=8)):
        ids = [row["atom_id"] for row in answer["results"]]
        assert len(ids) == len(set(ids)) and module_a not in ids
        assert any(_labels(index)[item] == "cyc/b.py:<module>" for item in ids)


def test_external_packages_are_shared_content_addressed_nodes(tmp_path: Path):
    first = index_python_repository(_write(tmp_path / "one", {"a.py": "import numpy\nfrom numpy import linalg\n"}),
                                    repo_name="one")
    second = index_python_repository(_write(tmp_path / "two", {"b.py": "import numpy as np\n"}), repo_name="two")
    numpy = external_node("python", "numpy")
    assert numpy == {"node_id": canonical_hash({"kind": "external", "language": "python", "name": "numpy"}),
                     "kind": "external", "language": "python", "name": "numpy"}
    assert numpy in first["externals"] and numpy in second["externals"]  # repo-independent identity
    merged = merge_indices(first, second)
    assert verify_index(merged) == []
    assert [node["name"] for node in merged["externals"]] == sorted(["numpy", "numpy.linalg"], key=lambda name:
                                                                    external_node("python", name)["node_id"])
    assert sorted(row["path"] for row in dependents(merged, numpy["node_id"], depth=1)["results"]) == ["a.py", "b.py"]
    module = next(atom["atom_id"] for atom in first["atoms"] if atom["path"] == "a.py")
    assert {row["symbol"] for row in dependencies(first, module)["results"]} == {"numpy", "numpy.linalg"}
    assert numpy in pattern_bundle(first, module)["externals"]  # a bundle carries the external nodes it cites
    assert import_resolution(first)["DEPENDS_ON"] == {"edges": 1, "resolved": 0, "external": 1, "unresolved": 0,
                                                      "rate": 0.0}


def test_external_nodes_are_verified(tmp_path: Path):
    index = index_python_repository(_write(tmp_path / "repo", {"a.py": "import numpy\n"}), repo_name="one")
    forged = {**index, "externals": [{**index["externals"][0], "name": "scipy"}]}
    assert "external node identity mismatch: scipy" in verify_index(forged)
    assert any(error.startswith("external edge target is not an external node")
               for error in verify_index({**index, "externals": []}))
    padded = {**index, "externals": index["externals"] + [external_node("python", "unused")]}
    assert any(error.startswith("external node is not an edge target") for error in verify_index(padded))
    shapeless = {key: value for key, value in index["externals"][0].items() if key != "language"}
    shapeless["node_id"] = canonical_hash({key: value for key, value in shapeless.items() if key != "node_id"})
    assert any(error.startswith("malformed external node") for error in verify_index({**index, "externals": [shapeless]}))


def test_adding_an_import_leaves_edges_of_other_modules_unchanged(tmp_path: Path):
    files = {"pkg/__init__.py": "", "pkg/a.py": "def fa():\n    return 1\n",
             "pkg/b.py": "from .a import fa\n\ndef fb():\n    return fa()\n"}
    before = index_python_repository(_write(tmp_path / "before", files), repo_name="pkg")
    after = index_python_repository(_write(tmp_path / "after", {**files, "pkg/b.py": "import json\n" + files["pkg/b.py"]}),
                                    repo_name="pkg")
    changed = {atom["atom_id"] for atom in before["atoms"]} ^ {atom["atom_id"] for atom in after["atoms"]}
    assert {atom["path"] for atom in before["atoms"] + after["atoms"] if atom["atom_id"] in changed} == {"pkg/b.py"}
    untouched = lambda index: {edge["edge_id"] for edge in index["edges"]  # noqa: E731
                               if edge["source"] not in changed and edge["target"] not in changed}
    assert untouched(before) == untouched(after)
    new = {(edge["relation"], edge["evidence"][2]) for edge in after["edges"]
           if edge["edge_id"] not in {item["edge_id"] for item in before["edges"]} and edge["relation"] != "DEFINES"}
    assert ("DEPENDS_ON", "json") in new


def test_pilot_language_imports_become_depends_on_edges(tmp_path: Path):
    repo = _write(tmp_path / "repo", {
        **_STABLE,
        "web/view.tsx": "import React from 'react';\nimport { x } from './util.js';\nimport './nested';\n"
                        "export const V = () => <div>{x}</div>;\n",
        "web/nested/index.ts": "const pkg = require('@scope/pkg/sub');\nexport * from '../missing';\n",
        "java/com/ex/C.java": "package com.ex.sub;\n\nimport com.ex.*;\nimport com.ex.Gone;\n"
                              "import static org.junit.Assert.assertEquals;\n\nclass C {}\n",
        # Nested declarations count: in an inline module (``super`` is the file's module) and in a function.
        "rs/src/net/wire.rs": "mod inner {\n    use super::super::Client;\n}\n\n"
                              "fn send() {\n    use std::io::Write;\n}\n",
        # A library and a binary root: ``crate`` itself is ambiguous for shared submodules.
        "two/Cargo.toml": '[package]\nname = "two"\n',
        "two/src/lib.rs": "pub mod util;\n", "two/src/main.rs": "use crate::util::helper;\n",
        "two/src/util.rs": "use crate::Thing;\npub fn helper() {}\n",
    })
    index = index_repository(repo, repo_name="stable")
    if not all(index["parser_capabilities"][language] for language in ("typescript", "tsx", "go", "rust", "java")):
        pytest.skip("tree-sitter grammars unavailable")
    assert verify_index(index) == []
    edges = {(source, target) for source, target in _typed(index, "DEPENDS_ON") if not source.startswith("py/")}
    assert edges == {
        ("web/main.ts:<module>", "web/util.ts:<module>"), ("web/main.ts:<module>", "external:lodash"),
        ("web/view.tsx:<module>", "external:react"), ("web/view.tsx:<module>", "web/util.ts:<module>"),
        ("web/view.tsx:<module>", "web/nested/index.ts:<module>"),
        ("web/nested/index.ts:<module>", "external:@scope/pkg/sub"), ("web/nested/index.ts:<module>", "?../missing"),
        ("main.go:<module>", "external:fmt"), ("main.go:<module>", "lib/lib.go:<module>"),
        ("rs/src/lib.rs:<module>", "rs/src/net/mod.rs:<module>"), ("rs/src/lib.rs:<module>", "external:serde"),
        ("rs/src/net/mod.rs:<module>", "rs/src/lib.rs:<module>"),
        ("rs/src/net/wire.rs:<module>", "rs/src/net/mod.rs:<module>"), ("rs/src/net/wire.rs:<module>", "external:std"),
        ("two/src/lib.rs:<module>", "two/src/util.rs:<module>"), ("two/src/main.rs:<module>", "two/src/util.rs:<module>"),
        ("two/src/util.rs:<module>", "?crate::Thing"),
        ("java/com/ex/A.java:<module>", "external:java.util.List"), ("java/com/ex/A.java:<module>", "java/com/ex/B.java:<module>"),
        ("java/com/ex/C.java:<module>", "java/com/ex/A.java:<module>"), ("java/com/ex/C.java:<module>", "java/com/ex/B.java:<module>"),
        ("java/com/ex/C.java:<module>", "?com.ex.Gone"), ("java/com/ex/C.java:<module>", "external:org.junit.Assert"),
    }
    assert {node["language"] for node in index["externals"]} == {"python", "typescript", "go", "rust", "java"}
    assert all(edge["evidence"][0] == "tree-sitter" for edge in index["edges"]
               if edge["relation"] == "DEPENDS_ON" and not _labels(index)[edge["source"]].startswith("py/"))


# -- atom ids are unchanged by import edges -----------------------------------------

_STABLE = {
    "py/pkg/__init__.py": "from . import impl\nfrom .impl import helper\n__all__ = ['helper']\n",
    "py/pkg/impl.py": "import json\nimport os.path as osp\n\ndef helper(x):\n    return json.dumps(x)\n",
    "py/app.py": "from pkg import *\nfrom pkg.impl import helper as h\nimport numpy as np\n\n"
                 "def run():\n    from pkg import impl\n    return h(1)\n",
    "web/util.ts": "export const x = 1;\n",
    "web/main.ts": "import { x } from './util';\nimport * as _ from 'lodash';\n",
    "go.mod": "module example.com/demo\n\ngo 1.22\n",
    "lib/lib.go": "package lib\n\nfunc F() int { return 1 }\n",
    "main.go": 'package main\n\nimport (\n\t"fmt"\n\tl "example.com/demo/lib"\n)\n\nfunc main() { fmt.Println(l.F()) }\n',
    "rs/Cargo.toml": '[package]\nname = "demo"\nversion = "0.1.0"\n',
    "rs/src/lib.rs": "mod net;\nuse crate::net::Client;\nuse serde::Deserialize;\n",
    "rs/src/net/mod.rs": "use super::*;\npub struct Client;\n",
    "java/com/ex/A.java": "package com.ex;\n\nimport java.util.List;\nimport static com.ex.B.helper;\n\npublic class A {}\n",
    "java/com/ex/B.java": "package com.ex;\n\npublic class B { public static void helper() {} }\n",
}
# Computed on main before import edges existed (``index_repository(..., repo_name="stable")``).
# Pilot-language module ids hash raw source only, so they hold on every Python version.
_GOLDEN_POLYGLOT = {
    "java/com/ex/A.java": "sha256:402730b2efd8d96c4741c279633b95eca6278a1ccbe28a9f6f7e53f3f3b4b88a",
    "java/com/ex/B.java": "sha256:0dbc5f34346b353e6bef96c369f916d607f33cdcf90e2e4e6a8a4e9c4c0d2ec0",
    "lib/lib.go": "sha256:f8fa993c5420f59cdc24082a881d91a2ee284e69dba5c87e6f53ac1c44113a6a",
    "main.go": "sha256:70ee62f69acac9f9351edc686ceb2a1b07d1cc4b196e340cba3184c3eecf3a9f",
    "rs/src/lib.rs": "sha256:02a1c3597f2c90ac7012989dfac0c652a40c94475ea29b38c0e0a72c8137a03b",
    "rs/src/net/mod.rs": "sha256:b8869ecd8e777fd65963eec7681cbdaa12bd7aa862bd9bbd169e33dd69ff8799",
    "web/main.ts": "sha256:40e4548e71892410edf771c36f0d9df39f0cf8041a1e95e285facab84a030021",
    "web/util.ts": "sha256:ae8b1c3c28bd6e84803d18cee61cbb033b705b6ba24cecb1db2e1a73f092de4e",
}
# Atom, implementation, DEFINES and CALLS ids of the whole fixture, also computed on main.
_GOLDEN_IDENTITY = "sha256:20a3124effc3346ca5e3e06062033ed349068703fb46ac18c9be3914a73c9c60"


def _identity_digest(index: dict) -> str:
    """One hash over atom ids, implementation ids and DEFINES/CALLS edge ids: what import edges must not move."""
    return canonical_hash({"atoms": sorted(atom["atom_id"] for atom in index["atoms"]),
                           "implementations": sorted(item["implementation_id"] for item in index["implementations"]),
                           "edges": sorted(edge["edge_id"] for edge in index["edges"]
                                           if edge["relation"] in {"DEFINES", "CALLS"})})


def test_pilot_language_module_ids_are_unchanged(tmp_path: Path):
    index = index_repository(_write(tmp_path / "repo", _STABLE), repo_name="stable")
    ids = {atom["path"]: atom["atom_id"] for atom in index["atoms"] if atom["language"] != "python"}
    assert ids == _GOLDEN_POLYGLOT
    assert all(atom["imports"] == () for atom in index["atoms"] if atom["language"] != "python")


@pytest.mark.skipif(sys.version_info[:2] != (3, 12), reason="golden ids computed with Python 3.12 ast.dump")
def test_atom_implementation_defines_and_calls_ids_are_unchanged(tmp_path: Path):
    index = index_repository(_write(tmp_path / "repo", _STABLE), repo_name="stable")
    assert verify_index(index) == []
    assert _identity_digest(index) == _GOLDEN_IDENTITY
