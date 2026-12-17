"""Deterministic reference resolution for the Python code-knowledge index.

The parser knows *what name* a call or an import uses. This module turns that
name into an atom id when exactly one in-repo definition is reachable through
plain Python scoping, and otherwise keeps the bare name, marked unresolved.
Builtins, third-party code, dynamic receivers and locally rebound or ambiguous
names are never guessed. The result is a pure function of the parsed sources.

Call rules, in lookup order:

* ``name()``: the enclosing function's own bindings first. A local import is
  followed; any other local binding leaves the call unresolved. Then the
  module's top-level bindings: definitions, imports and re-exports. Class
  scope is skipped inside methods, as Python skips it.
* ``self.m()`` / ``cls.m()``, where the receiver is the method's first
  parameter and is never rebound: the enclosing class's member ``m``, then the
  member of its single in-repo base class, and so on up the chain.
* ``x.m()``, where the function's only binding of ``x`` is ``x = Cls(...)`` for
  an in-repo class: ``Cls.m`` by the same member lookup.
* ``alias.f()`` / ``Cls.m()`` / ``pkg.mod.f()``: the receiver resolves to an
  in-repo module or class and the attribute to one of its members.

Imports resolve to the in-repo module atom they name, relative imports
included. Module names come from package directories (``__init__.py``), so a
``src/`` layout maps ``src/pkg/mod.py`` to ``pkg.mod``.
"""
from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Iterator

__all__ = ["ParsedModule", "Reference", "resolve_references"]

_Binding = tuple[str, ...]  # ("atom", id) | ("module", path) | ("from", path, name) | ("other",)
_OTHER: _Binding = ("other",)
_DEFINITION = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
_FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)


@dataclass(frozen=True)
class ParsedModule:
    """One parsed source file and the atom ids its module and definitions received.

    ``definitions`` holds ``(enclosing class or None, definition node, atom id)``
    for every addressable symbol, in the order the indexer produced them.
    """

    path: str
    tree: ast.Module
    atom_id: str
    definitions: tuple[tuple[ast.ClassDef | None, ast.AST, str], ...]


@dataclass(frozen=True)
class Reference:
    """One CALLS or IMPORTS reference from an atom.

    ``name`` is the bare call name or imported module name, exactly as the
    atom's ``calls``/``imports`` identity fields record it. ``target`` is an atom
    id when the reference resolved deterministically, otherwise ``None``.
    """

    source: str
    relation: str
    name: str
    target: str | None = None


@dataclass
class _Module:
    parsed: ParsedModule
    dotted: str | None
    is_package: bool
    bindings: dict[str, set[_Binding]] = field(default_factory=dict)


@dataclass
class _Class:
    path: str
    node: ast.ClassDef
    members: dict[str, set[_Binding]]
    instance_attrs: set[str]
    scope: dict[str, set[_Binding]] | None = None  # enclosing class body, for a nested class's bases


@dataclass
class _Context:
    """Lookup scope of one call site: the innermost atom that contains it."""

    path: str
    atom_id: str
    class_id: str | None = None
    receiver: str | None = None
    params: set[str] = field(default_factory=set)
    locals: set[str] = field(default_factory=set)
    local_imports: dict[str, set[_Binding]] = field(default_factory=dict)
    instances: dict[str, ast.expr] = field(default_factory=dict)
    class_scope: dict[str, set[_Binding]] | None = None


def resolve_references(modules: list[ParsedModule]) -> list[Reference]:
    """Return every IMPORTS and CALLS reference of ``modules``, resolved where deterministic.

    Each call is attributed to the innermost atom that contains it: a method's
    calls belong to the method, not to its class, and module-level calls to
    the module atom.
    """
    resolver = _Resolver(modules)
    references: list[Reference] = []
    for module in modules:
        references.extend(resolver.imports(module))
        references.extend(resolver.calls(module))
    return references


def _dotted_names(paths: list[str]) -> dict[str, tuple[str | None, bool]]:
    """Map each path to its importable dotted name (``None`` if not unique) and package flag."""
    packages = {path.rpartition("/")[0] for path in paths if path.endswith("/__init__.py")}
    names: dict[str, tuple[str, bool]] = {}
    for path in paths:
        directory, _, filename = path.rpartition("/")
        is_package = filename == "__init__.py"
        parts = [] if is_package else [filename.removesuffix(".py")]
        while directory and directory in packages:
            directory, _, package = directory.rpartition("/")
            parts.insert(0, package)
        names[path] = (".".join(parts), is_package)
    counts: dict[str, int] = defaultdict(int)
    for dotted, _ in names.values():
        counts[dotted] += 1
    return {path: (dotted if dotted and counts[dotted] == 1 else None, is_package)
            for path, (dotted, is_package) in names.items()}


def _scope_statements(body: list[ast.stmt]) -> Iterator[ast.stmt]:
    """Yield statements of one scope, entering control-flow blocks but not definitions."""
    for node in body:
        yield node
        if isinstance(node, _DEFINITION):
            continue
        for field_name in ("body", "orelse", "finalbody"):
            yield from _scope_statements(getattr(node, field_name, None) or [])
        for block in getattr(node, "handlers", None) or getattr(node, "cases", None) or []:
            yield from _scope_statements(block.body)


def _header(node: ast.stmt) -> list[ast.AST]:
    """Return the parts of a statement evaluated in its own scope, without nested blocks."""
    if isinstance(node, (ast.For, ast.AsyncFor)):
        return [node.target, node.iter]
    if isinstance(node, (ast.With, ast.AsyncWith)):
        return list(node.items)
    if isinstance(node, (ast.If, ast.While)):
        return [node.test]
    if isinstance(node, (ast.Try, ast.TryStar)):
        return [ast.Name(id=handler.name, ctx=ast.Store()) for handler in node.handlers if handler.name]
    if isinstance(node, ast.Match):
        return [node.subject, *(case.pattern for case in node.cases), *(case.guard for case in node.cases if case.guard)]
    return [node]


def _bound_names(nodes: list[ast.AST], *, stores: bool = True) -> set[str]:
    """Names any assignment-like construct inside ``nodes`` binds (``stores=False``: all but plain names)."""
    names: set[str] = set()
    for root in nodes:
        for node in ast.walk(root):
            if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                if stores:
                    names.add(node.id)
            elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
                names.add(node.name)
            elif isinstance(node, ast.MatchMapping) and node.rest:
                names.add(node.rest)
            elif isinstance(node, (ast.Global, ast.Nonlocal)):
                names.update(node.names)
            elif isinstance(node, ast.arg):
                names.add(node.arg)
            elif isinstance(node, _DEFINITION):
                names.add(node.name)
    return names


def _call_name(call: ast.Call) -> str | None:
    """The bare name the identity tuple records for a call (see ``knowledge``)."""
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


class _Resolver:
    """Repository-wide lookup tables and the resolution rules over them."""

    def __init__(self, modules: list[ParsedModule]) -> None:
        names = _dotted_names([module.path for module in modules])
        self.modules = {module.path: _Module(module, *names[module.path]) for module in modules}
        self.by_name = {item.dotted: path for path, item in self.modules.items() if item.dotted}
        self.atom_of = {id(node): atom_id for module in modules for _, node, atom_id in module.definitions}
        self.classes: dict[str, _Class] = {}
        self.contexts: dict[int, _Context] = {}
        for item in self.modules.values():
            item.bindings = self._bindings(item.parsed.tree.body, item)
            for node in ast.walk(item.parsed.tree):  # ``global`` lets a function rebind a module name
                for name in node.names if isinstance(node, ast.Global) else ():
                    item.bindings.setdefault(name, set()).add(_OTHER)
            for parent, node, atom_id in item.parsed.definitions:
                self._register(item, parent, node, atom_id)

    # -- tables ---------------------------------------------------------

    def _import_base(self, node: ast.ImportFrom, module: _Module) -> str | None:
        """Dotted module named by ``from X import``; relative levels resolve against ``module``."""
        if not node.level:
            return node.module
        if module.dotted is None:
            return None
        parts = module.dotted.split(".") if module.is_package else module.dotted.split(".")[:-1]
        if node.level - 1 >= len(parts):
            return None
        base = parts[:len(parts) - (node.level - 1)]
        return ".".join(base + ([node.module] if node.module else [])) or None

    def _bindings(self, body: list[ast.stmt], module: _Module) -> dict[str, set[_Binding]]:
        """Bindings of one module or class body, keyed by the bound name."""
        found: dict[str, set[_Binding]] = defaultdict(set)
        for node in _scope_statements(body):
            if isinstance(node, _DEFINITION):
                atom_id = self.atom_of.get(id(node))
                found[node.name].add(("atom", atom_id) if atom_id else _OTHER)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    target = alias.name if alias.asname else alias.name.split(".")[0]
                    path = self.by_name.get(target)
                    found[alias.asname or target].add(("module", path) if path else _OTHER)
            elif isinstance(node, ast.ImportFrom):
                path = self.by_name.get(self._import_base(node, module) or "")
                for alias in node.names:
                    if alias.name != "*":
                        found[alias.asname or alias.name].add(("from", path, alias.name) if path else _OTHER)
            else:
                for name in _bound_names(_header(node)):
                    found[name].add(_OTHER)
        return dict(found)

    def _register(self, module: _Module, parent: ast.ClassDef | None, node: ast.AST, atom_id: str) -> None:
        """Build the lookup context of one atom (and the member table of a class)."""
        path = module.parsed.path
        if isinstance(node, ast.ClassDef):
            members = self._bindings(node.body, module)
            scope = self.classes[self.atom_of[id(parent)]].members if parent is not None else None
            self.classes.setdefault(atom_id, _Class(path, node, members, _instance_attrs(node), scope))
            self.contexts[id(node)] = _Context(path, atom_id, class_scope=members)
            return
        own = [item for item in _scope_statements(node.body) if isinstance(item, (ast.Import, ast.ImportFrom))]
        nested = [item for item in ast.walk(ast.Module(body=list(node.body), type_ignores=[]))
                  if isinstance(item, (ast.Import, ast.ImportFrom)) and all(item is not mine for mine in own)]
        context = _Context(path, atom_id, params={arg.arg for arg in ast.walk(node.args) if isinstance(arg, ast.arg)},
                           locals=_bound_names(list(node.body)) | set(self._bindings(nested, module)),
                           local_imports=self._bindings(own, module), instances=_constructed(node))
        positional = node.args.posonlyargs + node.args.args
        if parent is not None and positional and positional[0].arg in {"self", "cls"}:
            context.class_id = self.atom_of.get(id(parent))
            context.receiver = positional[0].arg
        self.contexts[id(node)] = context

    # -- lookups ----------------------------------------------------------

    def _lookup(self, path: str | None, name: str, seen: frozenset = frozenset()) -> _Binding | None:
        """Resolve ``name`` at the top level of the module at ``path`` to an atom or module."""
        module = self.modules.get(path or "")
        if module is None or (path, name) in seen:
            return None
        bindings = module.bindings.get(name)
        if not bindings:
            submodule = self.by_name.get(f"{module.dotted}.{name}") if module.is_package and module.dotted else None
            return ("module", submodule) if submodule else None
        if len(bindings) != 1:
            return None
        return self._follow(next(iter(bindings)), seen | {(path, name)})

    def _follow(self, binding: _Binding, seen: frozenset = frozenset()) -> _Binding | None:
        """Turn one binding into its final atom or module, following imports and re-exports."""
        if binding[0] in {"atom", "module"}:
            return binding
        if binding[0] == "from":
            return self._lookup(binding[1], binding[2], seen)
        return None

    def _name(self, name: str, context: _Context) -> _Binding | None:
        """Resolve a bare name used inside ``context``."""
        if context.class_scope is not None and name in context.class_scope:
            return None
        if name in context.params or name in context.locals:
            return None
        local = context.local_imports.get(name)
        if local is not None:
            return self._follow(next(iter(local))) if len(local) == 1 else None
        return self._lookup(context.path, name)

    def _entity(self, expr: ast.AST, context: _Context) -> _Binding | None:
        """Resolve a ``Name`` or dotted ``Attribute`` expression to an atom or module."""
        if isinstance(expr, ast.Name):
            return self._name(expr.id, context)
        if isinstance(expr, ast.Attribute):
            base = self._entity(expr.value, context)
            if base is None:
                return None
            if base[0] == "module":
                return self._lookup(base[1], expr.attr)
            return self._member(base[1], expr.attr)
        return None

    def _member(self, class_id: str | None, name: str, seen: frozenset = frozenset()) -> _Binding | None:
        """Resolve ``Class.name`` on an in-repo class, then on its single in-repo base."""
        cls = self.classes.get(class_id or "")
        if cls is None or class_id in seen or name in cls.instance_attrs:
            return None
        bindings = cls.members.get(name)
        if bindings:
            only = next(iter(bindings))
            return only if len(bindings) == 1 and only[0] == "atom" else None
        if len(cls.node.bases) != 1 or cls.node.keywords:
            return None
        base = self._entity(cls.node.bases[0], _Context(cls.path, "", class_scope=cls.scope))
        return self._member(base[1], name, seen | {class_id}) if base and base[0] == "atom" else None

    def _resolve_call(self, call: ast.Call, context: _Context) -> str | None:
        """Return the atom id a call reaches deterministically, or ``None``."""
        func = call.func
        receiver = func.value.id if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) else None
        if receiver is not None and receiver == context.receiver and receiver not in context.locals:
            found = self._member(context.class_id, func.attr)
        elif receiver is not None and receiver in context.instances:
            cls = self._entity(context.instances[receiver], context)
            found = self._member(cls[1], func.attr) if cls and cls[0] == "atom" else None
        else:
            found = self._entity(func, context)
        return found[1] if found and found[0] == "atom" else None

    # -- references -------------------------------------------------------

    def _module_atom(self, dotted: str | None) -> str | None:
        """Atom id of the in-repo module called ``dotted``."""
        path = self.by_name.get(dotted or "")
        return self.modules[path].parsed.atom_id if path else None

    def imports(self, parsed: ParsedModule) -> Iterator[Reference]:
        """Yield one IMPORTS reference per imported module, from the module atom."""
        module = self.modules[parsed.path]
        for node in ast.walk(parsed.tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    yield Reference(parsed.atom_id, "IMPORTS", alias.name, self._module_atom(alias.name))
            elif isinstance(node, ast.ImportFrom):
                base = self._import_base(node, module)
                if node.module or self._module_atom(base):
                    yield Reference(parsed.atom_id, "IMPORTS", node.module or "", self._module_atom(base))
                for alias in node.names:
                    submodule = self._module_atom(f"{base}.{alias.name}") if base else None
                    if submodule:
                        yield Reference(parsed.atom_id, "IMPORTS", alias.name, submodule)

    def calls(self, parsed: ParsedModule) -> Iterator[Reference]:
        """Yield one CALLS reference per call site, from the innermost atom containing it.

        Decorators, default values and base classes run in the enclosing scope
        when the definition executes, so their calls belong to the enclosing atom.
        """
        stack: list[tuple[ast.AST, _Context]] = [(parsed.tree, _Context(parsed.path, parsed.atom_id))]
        while stack:
            node, context = stack.pop()
            if isinstance(node, ast.Call) and _call_name(node):
                yield Reference(context.atom_id, "CALLS", _call_name(node), self._resolve_call(node, context))
            inner = self.contexts.get(id(node))
            body = {id(item) for item in getattr(node, "body", [])} if inner else set()
            for child in ast.iter_child_nodes(node):
                stack.append((child, inner if id(child) in body else context))


def _constructed(node: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, ast.expr]:
    """Locals whose only binding in the function is ``name = Callee(...)``: name -> ``Callee``."""
    stores: dict[str, int] = defaultdict(int)
    for item in ast.walk(ast.Module(body=list(node.body), type_ignores=[])):
        if isinstance(item, ast.Name) and isinstance(item.ctx, (ast.Store, ast.Del)):
            stores[item.id] += 1
    params = {arg.arg for arg in ast.walk(node.args) if isinstance(arg, ast.arg)}
    others = _bound_names(list(node.body), stores=False) | {
        (alias.asname or alias.name).split(".")[0] for item in ast.walk(ast.Module(body=list(node.body), type_ignores=[]))
        if isinstance(item, (ast.Import, ast.ImportFrom)) for alias in item.names}
    found: dict[str, ast.expr] = {}
    for item in _scope_statements(node.body):
        target = item.targets[0] if isinstance(item, ast.Assign) and len(item.targets) == 1 else (
            item.target if isinstance(item, ast.AnnAssign) else None)
        if (isinstance(target, ast.Name) and isinstance(item.value, ast.Call) and stores[target.id] == 1
                and target.id not in params and target.id not in others):
            found[target.id] = item.value.func
    return found


def _instance_attrs(node: ast.ClassDef) -> set[str]:
    """Attributes the class's methods assign on ``self``/``cls``; they shadow methods."""
    names: set[str] = set()
    for item in ast.walk(node):
        if (isinstance(item, ast.Attribute) and isinstance(item.ctx, ast.Store)
                and isinstance(item.value, ast.Name) and item.value.id in {"self", "cls"}):
            names.add(item.attr)
    return names
