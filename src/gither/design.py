"""Recursive DesignAtom hierarchy: domain -> platform -> ... -> code atom.

This models the recursive refinement graph described in the Gither/Knitweb
architecture notes: every level (category/usage domain, platform/OS/runtime,
product, architecture, subsystem, service/module, component, design pattern,
function/class/script, code atom) repeats the same shape — goal, interface,
assumptions, constraints, children, tests, proof obligations, implementation
candidates, approval state, provenance.

A ``DesignAtom`` does not replace ``CodeAtom`` (see ``knowledge.py``); it sits
above it. A leaf DesignAtom points at one or more CodeAtom ids via
``implementation_candidates``. The edge vocabulary reuses ``GraphEdge`` and
its ``hard``/``curated``/``learned`` authority split from ``knowledge.py`` —
this module only adds the DesignAtom-specific relation names:

* ``REFINES``  — a child DesignAtom satisfies its parent's contract. Always
  ``curated``: no parser can prove a refinement, only a reviewer or an agent
  assertion with evidence can.
* ``CONTAINS`` — a parent DesignAtom decomposes into a child. ``hard`` when
  derived mechanically (e.g. from an indexer), ``curated`` otherwise.
* ``VERIFIES`` — one DesignAtom (or CodeAtom) checks another, e.g. a release
  gate verifying a producer's output. Always ``curated`` here: Fase A has no
  automated verifier for this relation, only human/agent-asserted evidence
  (see the chemfield producer/gatekeeper example this module ships with).

DesignAtom identity uses ``canonical.cid()`` (CIDv1), not the plain
``sha256:``-prefixed ``canonical_hash`` that existing CodeAtoms use — this is
a new layer, free to start on the stronger content-addressing convention
without touching CodeAtom's already-tested identity scheme.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Iterable

from knitweb_knitfield import VERIFICATION_UNIFORM, register_job_class

from .canonical import cid
from .knowledge import Authority, GraphEdge

__all__ = [
    "DESIGN_LAYERS",
    "DESIGN_ATOM_JOB_CLASS",
    "DesignAtom",
    "make_design_atom",
    "refines_edge",
    "contains_edge",
    "verifies_edge",
    "verify_design_graph",
    "ensure_registered",
]

#: knitfield job class for DesignAtom proof-obligation verification — the fourth
#: domain on the shared knitfield registry, alongside Pulse's synaptic-compile,
#: Vank's pq-path-integral, and RTS's rts-pathfind. UNIFORM because
#: verify_design_graph() is pure and deterministic (re-derives cid() per atom,
#: checks structural edge invariants) — no non-deterministic component that
#: would need a challenge-window settlement.
DESIGN_ATOM_JOB_CLASS = "gither-design-atom"

register_job_class(DESIGN_ATOM_JOB_CLASS, VERIFICATION_UNIFORM)


def ensure_registered() -> None:
    """Confirm the job class is registered (a no-op after import side effect)."""
    register_job_class(DESIGN_ATOM_JOB_CLASS, VERIFICATION_UNIFORM)

#: The recursive hierarchy's layer names, outermost first. A DesignAtom's
#: ``layer`` must be one of these; "code_atom" is the leaf that hands off to
#: ``knowledge.CodeAtom`` via ``implementation_candidates``.
DESIGN_LAYERS = (
    "domain", "platform", "product", "architecture", "subsystem",
    "service", "component", "pattern", "unit", "code_atom",
)


@dataclass(frozen=True)
class DesignAtom:
    """One node in the recursive design hierarchy (domain -> ... -> code atom)."""

    atom_id: str
    layer: str
    name: str
    goal: str
    interface: str = ""
    assumptions: tuple[str, ...] = ()
    constraints: tuple[str, ...] = ()
    tests: tuple[str, ...] = ()
    proof_obligations: tuple[str, ...] = ()
    implementation_candidates: tuple[str, ...] = ()
    approval_state: str = "draft"
    provenance: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.layer not in DESIGN_LAYERS:
            raise ValueError(f"unknown design layer {self.layer!r} (expected one of {DESIGN_LAYERS})")
        if self.approval_state not in {"draft", "proposed", "accepted"}:
            raise ValueError(f"unknown approval_state {self.approval_state!r}")

    def identity(self) -> dict[str, Any]:
        """Return the fields hashed into ``atom_id``: all but the id and provenance."""
        value = asdict(self)
        value.pop("atom_id", None)
        value.pop("provenance", None)
        return value


def make_design_atom(*, provenance: dict[str, Any] | None = None, **values: Any) -> DesignAtom:
    """Attach non-identity provenance after deriving the immutable DesignAtom id."""
    draft = DesignAtom(atom_id="", provenance=provenance or {}, **values)
    return DesignAtom(atom_id=cid(draft.identity()), provenance=provenance or {}, **values)


def refines_edge(child_id: str, parent_id: str, *, evidence: Iterable[str] = ()) -> GraphEdge:
    """A child DesignAtom satisfies its parent's contract. Always curated."""
    return GraphEdge(source=child_id, target=parent_id, relation="REFINES",
                      authority="curated", evidence=tuple(evidence))


def contains_edge(parent_id: str, child_id: str, *, authority: Authority = "curated",
                   evidence: Iterable[str] = ()) -> GraphEdge:
    """A parent DesignAtom decomposes into a child."""
    return GraphEdge(source=parent_id, target=child_id, relation="CONTAINS",
                      authority=authority, evidence=tuple(evidence))


def verifies_edge(verifier_id: str, subject_id: str, *, evidence: Iterable[str] = ()) -> GraphEdge:
    """One atom checks another (e.g. a release gate verifying a producer). Always curated."""
    return GraphEdge(source=verifier_id, target=subject_id, relation="VERIFIES",
                      authority="curated", evidence=tuple(evidence))


def verify_design_graph(atoms: Iterable[DesignAtom], edges: Iterable[GraphEdge]) -> list[str]:
    """Return invariant failures; an empty list means the graph is self-consistent."""
    errors: list[str] = []
    atoms = list(atoms)
    edges = list(edges)
    atom_ids = {atom.atom_id for atom in atoms}
    for atom in atoms:
        expected = cid(atom.identity())
        if atom.atom_id != expected:
            errors.append(f"design atom identity mismatch: {atom.layer}/{atom.name}")
    for edge in edges:
        if edge.authority not in {"hard", "curated", "learned"}:
            errors.append(f"invalid edge authority: {edge.authority}")
        if edge.source not in atom_ids:
            errors.append(f"edge source is not a known design atom: {edge.source}")
        if edge.relation == "REFINES" and edge.target not in atom_ids:
            errors.append(f"REFINES edge points at an unknown parent atom: {edge.target}")
    return errors
