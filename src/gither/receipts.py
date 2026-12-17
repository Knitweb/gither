"""Signed, content-addressed review, verification and usage receipts."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from . import canonical

RECEIPT_KINDS = frozenset({"review", "verification", "usage", "royalty", "dispute"})

__all__ = ["Receipt", "RECEIPT_KINDS", "public_from_private", "sign_record", "verify_record"]


def public_from_private(private_key: str) -> str:
    """Return the compressed secp256k1 public key (hex) for a hex private key."""
    key = ec.derive_private_key(int(private_key, 16), ec.SECP256K1())
    return key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.CompressedPoint,
    ).hex()


def _sign(private_key: str, record: dict[str, Any]) -> str:
    key = ec.derive_private_key(int(private_key, 16), ec.SECP256K1())
    return key.sign(canonical.encode(record), ec.ECDSA(hashes.SHA256())).hex()


def _verify(public_key: str, record: dict[str, Any], signature: str) -> bool:
    try:
        key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256K1(), bytes.fromhex(public_key))
        key.verify(bytes.fromhex(signature), canonical.encode(record), ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


sign_record = _sign
verify_record = _verify


@dataclass(frozen=True)
class Receipt:
    """One attributable event; evidence is content-addressed outside the receipt."""

    kind: str
    subject: str
    index_root: str
    actor_pub: str
    occurred_at: int
    evidence: tuple[str, ...] = ()
    payload: dict[str, Any] = field(default_factory=dict)
    signature: str | None = None

    def signing_record(self) -> dict[str, Any]:
        """Validate the receipt and return the canonical record that is signed and addressed."""
        if self.kind not in RECEIPT_KINDS:
            raise ValueError("unknown receipt kind")
        if not self.subject or not self.index_root or not self.actor_pub:
            raise ValueError("receipt subject, root and actor are required")
        if not isinstance(self.occurred_at, int) or isinstance(self.occurred_at, bool) or self.occurred_at < 0:
            raise ValueError("occurred_at must be a non-negative integer")
        return {
            "kind": f"gither.{self.kind}-receipt.v1", "subject": self.subject,
            "index_root": self.index_root, "actor": self.actor_pub, "occurred_at": self.occurred_at,
            "evidence": list(self.evidence), "payload": self.payload,
        }

    @property
    def cid(self) -> str:
        """CIDv1 of the signing record; the signature is not part of it."""
        return canonical.cid(self.signing_record())

    def to_record(self) -> dict[str, Any]:
        """Return the signing record plus the signature."""
        return {**self.signing_record(), "signature": self.signature}

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> "Receipt":
        """Parse a ``gither.<kind>-receipt.v1`` record back into a Receipt."""
        prefix = "gither."
        suffix = "-receipt.v1"
        kind_value = record.get("kind", "")
        if not isinstance(kind_value, str) or not kind_value.startswith(prefix) or not kind_value.endswith(suffix):
            raise ValueError("not a Gither receipt record")
        return cls(
            kind=kind_value[len(prefix):-len(suffix)], subject=record["subject"], index_root=record["index_root"],
            actor_pub=record["actor"], occurred_at=record["occurred_at"], evidence=tuple(record.get("evidence", [])),
            payload=dict(record.get("payload", {})), signature=record.get("signature"),
        )

    def verifies(self) -> bool:
        """Return whether the receipt carries a valid signature by ``actor_pub``."""
        return self.signature is not None and _verify(self.actor_pub, self.signing_record(), self.signature)

    @classmethod
    def issue(cls, private_key: str, *, kind: str, subject: str, index_root: str,
              occurred_at: int, evidence: tuple[str, ...] = (), payload: dict[str, Any] | None = None) -> "Receipt":
        """Create a receipt signed with ``private_key``; the actor is the matching public key."""
        actor_pub = public_from_private(private_key)
        receipt = cls(kind, subject, index_root, actor_pub, occurred_at, evidence, payload or {})
        return cls(**{**asdict(receipt), "signature": _sign(private_key, receipt.signing_record())})
