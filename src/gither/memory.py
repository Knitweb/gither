"""Five-layer, adapter-based memory fabric for verified Gither artifacts.

The core has no database dependency.  Each production adapter is loaded only
when configured, preserving local/CAS operation for an independent node.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from . import canonical
from .receipts import Receipt


@dataclass(frozen=True)
class MemoryRecord:
    """A typed, canonically encodable record addressed by the CIDv1 of ``to_record()``."""
    kind: str
    body: dict[str, Any]

    def __post_init__(self) -> None:
        if not self.kind or not isinstance(self.body, dict):
            raise ValueError("memory record needs kind and object body")
        canonical.encode(self.to_record())

    def to_record(self) -> dict[str, Any]:
        """Return the canonical record that is encoded and addressed."""
        return {"body": self.body, "kind": self.kind, "schema": "gither.memory-record.v1"}

    @property
    def cid(self) -> str:
        """CIDv1 (dag-cbor, sha2-256) of the canonical record."""
        return canonical.cid(self.to_record())


class ObjectStore(Protocol):
    """A content-addressed store of memory records."""

    def put(self, record: MemoryRecord) -> str:
        """Store a record and return its CID."""

    def get(self, cid: str) -> MemoryRecord | None:
        """Return the record stored under ``cid``, or None."""


class LocalCas:
    """Filesystem CAS usable by an offline Gither or BT node."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, cid: str) -> Path:
        return self.root / cid[:3] / f"{cid}.cbor"

    def put(self, record: MemoryRecord) -> str:
        """Write the record's canonical bytes atomically under its CID; refuse a colliding object."""
        path = self._path(record.cid)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = canonical.encode(record.to_record())
        if path.exists() and path.read_bytes() != data:
            raise ValueError("CAS collision with different bytes")
        if not path.exists():
            temp = path.with_suffix(".tmp")
            temp.write_bytes(data)
            temp.replace(path)
        return record.cid

    def get(self, cid: str) -> MemoryRecord | None:
        """Load a record by CID, checking that the stored bytes still hash to it; None if absent."""
        path = self._path(cid)
        if not path.exists():
            return None
        decoded = canonical.decode(path.read_bytes())
        if canonical.cid(decoded) != cid:
            raise ValueError("CAS object CID mismatch")
        return MemoryRecord(str(decoded["kind"]), dict(decoded["body"]))


class BinaryCas:
    """Immutable SHA-256 payload store for BT artifacts.

    The bytes stay separate from canonical Gither metadata: a numeric file may
    legitimately contain IEEE-754 values, but that must never leak into a
    consensus or identity record.
    """

    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, digest: str) -> Path:
        if not digest.startswith("sha256:") or len(digest) != 71:
            raise ValueError("payload digest must be sha256:<64 hex characters>")
        return self.root / digest[7:10] / digest[7:]

    def put(self, payload: bytes) -> str:
        """Store payload bytes under their sha256 digest and return the digest."""
        if not isinstance(payload, bytes):
            raise TypeError("binary payload must be bytes")
        digest = "sha256:" + hashlib.sha256(payload).hexdigest()
        path = self._path(digest)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.read_bytes() != payload:
            raise ValueError("binary CAS collision with different bytes")
        if not path.exists():
            temporary = path.with_suffix(".tmp")
            temporary.write_bytes(payload)
            temporary.replace(path)
        return digest

    def get(self, digest: str) -> bytes | None:
        """Return the payload for ``digest`` after re-checking its hash, or None if absent."""
        path = self._path(digest)
        if not path.exists():
            return None
        payload = path.read_bytes()
        if "sha256:" + hashlib.sha256(payload).hexdigest() != digest:
            raise ValueError("binary CAS payload digest mismatch")
        return payload


class PostgresMetadataStore:
    """PostgreSQL projection for filters, permissions and operational metadata."""

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    def _connect(self):
        try:
            import psycopg
        except ImportError as exc:
            raise RuntimeError("PostgreSQL support requires: pip install 'knitweb-gither[memory]'") from exc
        return psycopg.connect(self.dsn)

    def ensure_schema(self) -> None:
        """Create the record table if it does not exist."""
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute("CREATE TABLE IF NOT EXISTS gither_memory_record (cid TEXT PRIMARY KEY, kind TEXT NOT NULL, cbor BYTEA NOT NULL)")

    def put(self, record: MemoryRecord) -> str:
        """Insert the record's canonical bytes keyed by CID (idempotent) and return the CID."""
        self.ensure_schema()
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute("INSERT INTO gither_memory_record (cid, kind, cbor) VALUES (%s, %s, %s) ON CONFLICT (cid) DO NOTHING", (record.cid, record.kind, canonical.encode(record.to_record())))
        return record.cid


class KuzuGraphStore:
    """Kùzu projection for typed, traversable provenance relations."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def put_relation(self, source: str, relation: str, target: str, authority: str) -> None:
        """Record a typed edge between two CIDs; authority must be hard, curated or learned."""
        if authority not in {"hard", "curated", "learned"}:
            raise ValueError("unknown graph authority")
        try:
            import kuzu
        except ImportError as exc:
            raise RuntimeError("Kùzu support requires: pip install 'knitweb-gither[memory]'") from exc
        db = kuzu.Database(str(self.directory)); conn = kuzu.Connection(db)
        conn.execute("CREATE NODE TABLE IF NOT EXISTS GitherNode(cid STRING, PRIMARY KEY(cid))")
        conn.execute("CREATE REL TABLE IF NOT EXISTS GitherEdge(FROM GitherNode TO GitherNode, relation STRING, authority STRING)")
        conn.execute("MERGE (n:GitherNode {cid: $cid})", {"cid": source})
        conn.execute("MERGE (n:GitherNode {cid: $cid})", {"cid": target})
        conn.execute("MATCH (a:GitherNode {cid: $source}), (b:GitherNode {cid: $target}) CREATE (a)-[:GitherEdge {relation: $relation, authority: $authority}]->(b)", {"source": source, "target": target, "relation": relation, "authority": authority})


class QdrantVectorStore:
    """Candidate-recall projection. Vectors are never graph facts or identities."""

    def __init__(self, url: str, collection: str = "gither-memory") -> None:
        self.url, self.collection = url, collection

    def upsert(self, record: MemoryRecord, vector: list[float]) -> str:
        """Store a candidate-recall vector for the record under a CID-derived point id."""
        if not vector or not all(isinstance(item, float) for item in vector):
            raise ValueError("vector must contain finite Python floats")
        try:
            from qdrant_client import QdrantClient
            from qdrant_client.models import PointStruct
        except ImportError as exc:
            raise RuntimeError("Qdrant support requires: pip install 'knitweb-gither[memory]'") from exc
        point_id = int.from_bytes(hashlib.sha256(record.cid.encode()).digest()[:8], "big") & ((1 << 63) - 1)
        client = QdrantClient(url=self.url)
        client.upsert(self.collection, points=[PointStruct(id=point_id, vector=vector, payload={"cid": record.cid, "kind": record.kind})])
        return record.cid


class PulseReceiptAnchor:
    """Validates signed Gither receipts before a Pulse feed publisher anchors them."""

    def publishable(self, receipt: Receipt, expected_root: str) -> dict[str, Any]:
        """Return the Pulse anchor payload for a valid receipt bound to ``expected_root``."""
        if not receipt.verifies():
            raise ValueError("receipt signature is invalid")
        if receipt.index_root != expected_root:
            raise ValueError("receipt does not bind the expected Gither root")
        return {"kind": "pulse.gither-anchor.v1", "receipt_cid": receipt.cid, "root": expected_root, "subject": receipt.subject}
