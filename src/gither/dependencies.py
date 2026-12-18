"""Import edges for the tree-sitter pilot languages: TypeScript, Go, Rust and Java.

These languages are indexed as module atoms only (see
:func:`gither.knowledge.index_repository`), so every edge here is a
``DEPENDS_ON`` from one module atom to another module atom or to an external
node. The atoms themselves are never touched: their identity stays exactly as
before, and the edges are added beside them.

Each import has one of three outcomes, as for Python:

* resolved to the in-repo module file(s) it names;
* external: a package from outside the repository (an npm specifier, a Go
  import path outside every ``go.mod`` module, a Rust crate, a Java type
  outside every in-repo package);
* unresolved: it points into the repository, but no indexed file answers.

Resolution rules, deliberately small and never guessing:

* TypeScript: relative specifiers (``./x``, ``../y``) resolve to ``x.ts``,
  ``x.tsx``, ``x.d.ts`` or ``x/index.ts(x)``; a ``.js`` suffix is read as its
  ``.ts`` source. Bare specifiers are external. ``import``/``export ... from``,
  ``import x = require()``, ``require()`` and ``import()`` with a string literal count.
* Go: an import path under a ``go.mod`` module path (or a ``./`` path)
  names a package directory; the edge goes to each non-test ``.go`` file in it.
* Rust: ``crate::``, ``self::`` and ``super::`` paths, and paths starting at a
  module the file declares, resolve to the longest module prefix that has a
  file (``a/b.rs`` or ``a/b/mod.rs``) inside the crate's ``src``. ``mod x;``
  resolves to its file. Any other first segment is an external crate.
* Java: the ``package`` declaration plus the file name give each file's
  fully qualified name. ``import a.b.C`` (also static or nested) resolves to
  the file of ``a.b.C``; ``import a.b.*`` to every file of package ``a.b``.

A language whose grammar the tree-sitter pack cannot load yields no edges; the
index records the parser capability, so the gap is visible, never silent.
"""
from __future__ import annotations

import posixpath
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Iterator

from .references import Reference

__all__ = ["SourceModule", "resolve_dependencies"]

_GRAMMARS = {".ts": "typescript", ".tsx": "tsx", ".go": "go", ".rs": "rust", ".java": "java"}
_GO_MODULE = re.compile(r"^\s*module\s+(\S+)", re.MULTILINE)


@dataclass(frozen=True)
class SourceModule:
    """One non-Python source file and the atom id its module occurrence received."""

    path: str
    language: str
    source: bytes
    atom_id: str


def resolve_dependencies(modules: list[SourceModule], manifests: dict[str, str]) -> list[Reference]:
    """Return the ``DEPENDS_ON`` references of every module, resolved where deterministic.

    ``manifests`` maps repo-relative paths of ``go.mod`` and ``Cargo.toml``
    files to their text; it supplies Go module paths and Rust crate roots.
    """
    resolver = _Resolver(modules, manifests)
    references: list[Reference] = []
    for module in sorted(modules, key=lambda item: item.path):
        tree = resolver.parse(module)
        if tree is None:
            continue
        for spec, targets, external in resolver.imports(module, tree):
            if targets:
                references.extend(Reference(module.atom_id, "DEPENDS_ON", spec, target)
                                  for target in targets if target != module.atom_id)
            else:
                references.append(Reference(module.atom_id, "DEPENDS_ON", spec, None, external))
    return references


def _walk(node: Any) -> Iterator[Any]:
    """Every node of a tree-sitter tree, in source order."""
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(current.children))


def _text(node: Any) -> str:
    return node.text.decode("utf-8", errors="replace")


def _string(node: Any) -> str:
    """The value of a string literal node, without its quotes."""
    return _text(node)[1:-1]


def _directory(path: str) -> str:
    """Normalised directory of a repo-relative path; the repository root is ``""``."""
    directory = posixpath.normpath(posixpath.dirname(path) or ".")
    return "" if directory == "." else directory


def _join(directory: str, relative: str) -> str | None:
    """Normalised repo-relative join; ``None`` when it leaves the repository."""
    joined = posixpath.normpath(posixpath.join(directory or ".", relative))
    if joined == ".":
        return ""
    return None if joined == ".." or joined.startswith(("../", "/")) else joined


_Found = tuple[str, list[str], str | None]  # (import as written, target atom ids, external ecosystem)


class _Resolver:
    """Repository-wide file tables and the per-language import rules over them."""

    def __init__(self, modules: list[SourceModule], manifests: dict[str, str]) -> None:
        self.by_path = {module.path: module.atom_id for module in modules}
        self.parsers: dict[str, Any] = {}
        self.go_modules = sorted(((_directory(path), match.group(1)) for path, text in manifests.items()
                                  if path.rpartition("/")[2] == "go.mod" and (match := _GO_MODULE.search(text))),
                                 key=lambda item: (-len(item[1]), item))
        self.crates = sorted((_directory(path) for path in manifests if path.rpartition("/")[2] == "Cargo.toml"),
                             key=lambda item: (-len(item), item))
        self.go_packages: dict[str, list[str]] = defaultdict(list)
        for module in sorted(modules, key=lambda item: item.path):
            if module.path.endswith(".go") and not module.path.endswith("_test.go"):
                self.go_packages[_directory(module.path)].append(module.atom_id)
        self.java_types: dict[str, str] = {}
        self.java_packages: dict[str, list[str]] = defaultdict(list)
        for module in sorted(modules, key=lambda item: item.path):
            if module.path.endswith(".java") and (tree := self.parse(module)) is not None:
                package = next((_text(node.named_children[0]) for node in tree.root_node.children
                                if node.type == "package_declaration" and node.named_children), "")
                stem = posixpath.basename(module.path).removesuffix(".java")
                self.java_types[f"{package}.{stem}" if package else stem] = module.atom_id
                self.java_packages[package].append(module.atom_id)

    def parse(self, module: SourceModule) -> Any | None:
        """Parse one module with its tree-sitter grammar; ``None`` if the grammar is unavailable."""
        grammar = _GRAMMARS.get(posixpath.splitext(module.path)[1].lower())
        if grammar not in self.parsers:
            try:
                import tree_sitter
                from tree_sitter_language_pack import get_language
                self.parsers[grammar] = tree_sitter.Parser(get_language(grammar))
            except Exception:  # missing pack, unknown grammar or failed grammar download
                self.parsers[grammar] = None
        parser = self.parsers[grammar]
        return parser.parse(module.source) if parser is not None else None

    def imports(self, module: SourceModule, tree: Any) -> Iterator[_Found]:
        """Every import of one parsed module, with its targets or its external ecosystem."""
        if module.language == "typescript":
            yield from self._typescript(module, tree)
        elif module.language == "go":
            yield from self._go(module, tree)
        elif module.language == "rust":
            yield from self._rust(module, tree)
        elif module.language == "java":
            yield from self._java(tree)

    # -- TypeScript -------------------------------------------------------

    def _typescript(self, module: SourceModule, tree: Any) -> Iterator[_Found]:
        """``import``/``export ... from``, ``import x = require()``, ``require()`` and ``import()``."""
        for node in _walk(tree.root_node):
            spec = None
            if node.type in {"import_statement", "export_statement", "import_require_clause"}:
                source = node.child_by_field_name("source")
                spec = _string(source) if source is not None and source.type == "string" else None
            elif node.type == "call_expression":
                function, arguments = node.child_by_field_name("function"), node.child_by_field_name("arguments")
                literal = arguments.named_children if arguments is not None else []
                if (function is not None and (function.type == "import" or _text(function) == "require")
                        and len(literal) == 1 and literal[0].type == "string"):
                    spec = _string(literal[0])
            if spec:
                yield spec, *self._typescript_target(spec, module.path)

    def _typescript_target(self, spec: str, path: str) -> tuple[list[str], str | None]:
        if not spec.startswith("."):
            return ([], None) if spec.startswith("/") else ([], "typescript")
        base = _join(_directory(path), spec)
        if base is None:
            return [], None
        stem = re.sub(r"\.(?:js|jsx|mjs|cjs)$", "", base)
        for candidate in (base, f"{stem}.ts", f"{stem}.tsx", f"{stem}.d.ts", f"{stem}/index.ts", f"{stem}/index.tsx"):
            if candidate.endswith((".ts", ".tsx")) and candidate in self.by_path:
                return [self.by_path[candidate]], None
        return [], None

    # -- Go ---------------------------------------------------------------

    def _go(self, module: SourceModule, tree: Any) -> Iterator[_Found]:
        """Each ``import_spec``: an in-repo package directory, or an external import path."""
        for node in _walk(tree.root_node):
            path = node.child_by_field_name("path") if node.type == "import_spec" else None
            if path is None:
                continue
            spec = _string(path)
            directory = _join(_directory(module.path), spec) if spec.startswith(".") else next(
                (_join(root, spec[len(name):].lstrip("/")) for root, name in self.go_modules
                 if spec == name or spec.startswith(name + "/")), False)
            if directory is False:
                yield spec, [], "go"
            else:
                yield spec, list(self.go_packages.get(directory, [])) if directory is not None else [], None

    # -- Java -------------------------------------------------------------

    def _java(self, tree: Any) -> Iterator[_Found]:
        """Each ``import`` declaration, static and on-demand (``.*``) included."""
        for node in tree.root_node.children:
            if node.type != "import_declaration" or not node.named_children:
                continue
            name = _text(node.named_children[0])
            wildcard = any(child.type == "asterisk" for child in node.children)
            static = any(child.type == "static" for child in node.children)
            spec = name + (".*" if wildcard else "")
            if wildcard and not static and name in self.java_packages:
                yield spec, list(self.java_packages[name]), None
                continue
            segments = name.split(".")
            found = next((self.java_types[".".join(segments[:end])] for end in range(len(segments), 0, -1)
                          if ".".join(segments[:end]) in self.java_types), None)
            if found:
                yield spec, [found], None
            elif any(name == package or name.startswith(package + ".") for package in self.java_packages if package):
                yield spec, [], None
            else:  # a static member import names a member; the external node is its type
                yield name.rpartition(".")[0] if static and not wildcard and "." in name else name, [], "java"

    # -- Rust -------------------------------------------------------------

    def _rust(self, module: SourceModule, tree: Any) -> Iterator[_Found]:
        """``use`` paths, file modules (``mod x;``) and ``extern crate``, at any depth."""
        yield from self._rust_scope(module, tree.root_node, self._rust_location(module.path), [])

    def _rust_scope(self, module: SourceModule, scope: Any, location: tuple[str, list[str], str | None] | None,
                    inline: list[str]) -> Iterator[_Found]:
        """One module scope: its items, including those in function bodies and blocks; ``mod m { }`` nests."""
        declared = {_text(node.child_by_field_name("name")) for node in scope.named_children
                    if node.type == "mod_item" and node.child_by_field_name("name") is not None}
        here = (location[0], location[1] + inline, location[2]) if location else None
        stack = list(reversed(scope.named_children))
        while stack:
            node = stack.pop()
            name_node = node.child_by_field_name("name")
            if node.type == "mod_item" and name_node is not None:
                body = node.child_by_field_name("body")
                if body is not None:
                    yield from self._rust_scope(module, body, location, inline + [_text(name_node)])
                    continue
                target = self._rust_module_file(module.path, inline + [_text(name_node)])
                yield f"mod {_text(name_node)}", [target] if target else [], None
            elif node.type == "extern_crate_declaration" and name_node is not None:
                if _text(name_node) != "self":
                    yield _text(name_node), [], "rust"
            elif node.type == "use_declaration" and node.child_by_field_name("argument") is not None:
                for segments in _use_paths(node.child_by_field_name("argument"), []):
                    targets, external = self._rust_target(segments, here, declared)
                    # An external node is the crate: ``use`` paths name items, not modules.
                    yield (segments[0] if external else "::".join(segments)), targets, external
            else:
                stack.extend(reversed(node.named_children))

    def _rust_location(self, path: str) -> tuple[str, list[str], str | None] | None:
        """``(crate src directory, module path, crate root file)`` of a Rust file, if it is in a crate's ``src``."""
        for crate in self.crates:
            source = f"{crate}/src" if crate else "src"
            if not path.startswith(source + "/"):
                continue
            parts = path[len(source) + 1:].removesuffix(".rs").split("/")
            if parts[0] == "bin":
                return None  # every binary is a crate of its own
            if parts[-1] == "mod" or parts in (["lib"], ["main"]):
                parts = parts[:-1]
            roots = [root for root in (f"{source}/lib.rs", f"{source}/main.rs") if root in self.by_path]
            if path in roots:
                roots = [path]
            # With both a library and a binary root, ``crate`` itself is ambiguous for their submodules.
            return source, parts, roots[0] if len(roots) == 1 else None
        return None

    def _rust_file(self, source: str, parts: list[str], root: str | None) -> str | None:
        """The atom of the module file for ``parts`` (``a/b.rs`` or ``a/b/mod.rs``); ``[]`` is the crate root."""
        if not parts:
            return self.by_path.get(root or "")
        stem = "/".join([source, *parts])
        return self.by_path.get(f"{stem}.rs") or self.by_path.get(f"{stem}/mod.rs")

    def _rust_module_file(self, path: str, names: list[str]) -> str | None:
        """The file ``mod name;`` declares, next to ``path`` (or in its own directory for ``a.rs``).

        ``names`` is the inline-module path down to the declaration, ending with its name.
        """
        directory, filename = _directory(path), posixpath.basename(path)
        if filename not in {"mod.rs", "lib.rs", "main.rs"}:
            directory = posixpath.join(directory, filename.removesuffix(".rs"))
        stem = posixpath.normpath(posixpath.join(directory or ".", *names))
        return self.by_path.get(f"{stem}.rs") or self.by_path.get(f"{stem}/mod.rs")

    def _rust_target(self, segments: list[str], location: tuple[str, list[str], str | None] | None,
                     declared: set[str]) -> tuple[list[str], str | None]:
        """Resolve one flattened ``use`` path to the longest module prefix that has a file."""
        first = segments[0]
        if first not in {"crate", "self", "super"} and first not in declared:
            return [], "rust"  # an external crate: std, core, alloc or a dependency
        if location is None:
            return [], None
        source, here, root = location
        if first == "crate":
            absolute = segments[1:]
        elif first == "self":
            absolute = here + segments[1:]
        elif first == "super":
            ups = next((index for index, item in enumerate(segments) if item != "super"), len(segments))
            if ups > len(here):
                return [], None
            absolute = here[:len(here) - ups] + segments[ups:]
        else:
            absolute = here + segments
        for end in range(len(absolute), -1, -1):
            target = self._rust_file(source, absolute[:end], root)
            if target:
                return [target], None
        return [], None


def _use_paths(node: Any, prefix: list[str]) -> list[list[str]]:
    """Flatten one ``use`` tree into its paths; ``{self, x}`` and ``*`` name the prefix itself."""
    kind = node.type
    if kind in {"use_list"}:
        return [path for child in node.named_children for path in _use_paths(child, prefix)]
    if kind == "scoped_use_list":
        base = node.child_by_field_name("path")
        items = node.child_by_field_name("list")
        start = prefix + (_segments(base) if base is not None else [])
        return _use_paths(items, start) if items is not None else [start]
    if kind == "use_as_clause":
        return _use_paths(node.child_by_field_name("path"), prefix)
    if kind == "use_wildcard":
        return [prefix + (_segments(node.named_children[0]) if node.named_children else [])]
    if kind == "self":
        return [prefix] if prefix else [["self"]]
    return [prefix + _segments(node)]


def _segments(node: Any) -> list[str]:
    """``a::b::c`` as ``["a", "b", "c"]``; a leading ``::`` is dropped."""
    if node.type == "scoped_identifier":
        path = node.child_by_field_name("path")
        name = node.child_by_field_name("name")
        return (_segments(path) if path is not None else []) + ([_text(name)] if name is not None else [])
    return [_text(node)]
