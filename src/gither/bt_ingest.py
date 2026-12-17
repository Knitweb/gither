"""Verified import boundary between BT transport and Gither memory.

BT remains the short-range carrier.  Gither retains only verifiable metadata,
content identities and an optional local payload copy.  This module deliberately
does not match orders, infer ownership or perform token settlement.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import canonical
from .memory import BinaryCas, LocalCas, MemoryRecord

BT_PROTOCOL = "bt.bluetooth.v1"
BT_MESSAGE_TYPES = frozenset({
    "capability", "inventory", "want", "record", "chunk",
    "presence", "offer", "dm-invite", "dm-accept", "dm-ciphertext",
})
BT_NUMERIC_MODES = frozenset({"integer", "vfloat", "ieee754-payload"})


def _peer_id(public_key: str) -> str:
    try:
        raw = bytes.fromhex(public_key)
    except ValueError as exc:
        raise ValueError("BT public key must be hexadecimal") from exc
    if len(raw) != 32:
        raise ValueError("BT public key must be 32 bytes")
    return "bt:" + hashlib.sha256(raw).hexdigest()[:32]


def _bt_canonical_bytes(value: dict[str, Any]) -> bytes:
    """BT v1 deliberately signs canonical JSON, not Gither's canonical CBOR."""
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode("utf-8")


def _require_int(value: Any, name: str, *, positive: bool = False) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or (positive and value == 0):
        raise ValueError(f"{name} must be a {'positive ' if positive else 'non-negative '}integer")
    return value


def _manifest_record(manifest: dict[str, Any]) -> dict[str, Any]:
    required = {"cid", "media_type", "schema", "numeric_mode", "producer", "created_at", "byte_length"}
    if not required.issubset(manifest):
        raise ValueError("incomplete BT artifact manifest")
    value = {name: manifest[name] for name in required}
    if not isinstance(value["cid"], str) or not value["cid"].startswith("sha256:") or len(value["cid"]) != 71:
        raise ValueError("BT artifact cid must be sha256:<64 hex characters>")
    if not all(isinstance(value[name], str) and value[name] for name in ("media_type", "schema", "producer")):
        raise ValueError("BT artifact manifest text fields are required")
    if value["numeric_mode"] not in BT_NUMERIC_MODES:
        raise ValueError("unknown BT numeric mode")
    _require_int(value["created_at"], "created_at")
    _require_int(value["byte_length"], "byte_length")
    if value["numeric_mode"] == "vfloat":
        value["scale"] = _require_int(manifest.get("scale"), "scale", positive=True)
    elif manifest.get("scale") is not None:
        raise ValueError("BT artifact scale is only valid for vfloat")
    observed_from, observed_to = manifest.get("observed_from"), manifest.get("observed_to")
    if (observed_from is None) != (observed_to is None):
        raise ValueError("BT artifact observed range requires both endpoints")
    if observed_from is not None:
        _require_int(observed_from, "observed_from")
        _require_int(observed_to, "observed_to")
        if observed_to < observed_from:
            raise ValueError("BT artifact observed_to precedes observed_from")
        value["observed_from"], value["observed_to"] = observed_from, observed_to
    return value


def verified_bt_message(message: dict[str, Any]) -> MemoryRecord:
    """Verify an exported BT signed-message envelope without importing BT itself."""
    required = {"message_type", "sender", "public_key", "created_at", "nonce", "payload", "signature"}
    if not required.issubset(message) or not isinstance(message.get("payload"), dict):
        raise ValueError("incomplete BT signed message")
    message_type = message["message_type"]
    if message_type not in BT_MESSAGE_TYPES:
        raise ValueError("unknown BT message type")
    created_at = _require_int(message["created_at"], "created_at")
    if not isinstance(message["nonce"], str) or not message["nonce"]:
        raise ValueError("BT nonce is required")
    if message.get("protocol", BT_PROTOCOL) != BT_PROTOCOL:
        raise ValueError("unsupported BT protocol")
    public_key, sender = str(message["public_key"]), str(message["sender"])
    if sender != _peer_id(public_key):
        raise ValueError("BT sender does not match public key")
    unsigned = {"created_at": created_at, "message_type": message_type, "nonce": message["nonce"],
                "payload": message["payload"], "protocol": BT_PROTOCOL, "sender": sender}
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key)).verify(bytes.fromhex(str(message["signature"])), _bt_canonical_bytes(unsigned))
    except (InvalidSignature, ValueError, TypeError) as exc:
        raise ValueError("BT message signature is invalid") from exc
    expected_id = "btmsg_" + hashlib.sha256(_bt_canonical_bytes(unsigned)).hexdigest()[:32]
    if message.get("message_id") not in (None, expected_id):
        raise ValueError("BT message ID does not match signed content")
    return MemoryRecord("bt.signed-message.v1", {"message": {**unsigned, "message_id": expected_id, "public_key": public_key, "signature": str(message["signature"])}, "verified": True})


def verified_bt_artifact(manifest: dict[str, Any], payload: bytes, *, payload_cas: BinaryCas | None = None) -> MemoryRecord:
    """Check artifact bytes against manifest then retain canonical metadata."""
    value = _manifest_record(manifest)
    digest = "sha256:" + hashlib.sha256(payload).hexdigest()
    if digest != value["cid"]:
        raise ValueError("BT artifact payload does not match manifest digest")
    if len(payload) != value["byte_length"]:
        raise ValueError("BT artifact payload length does not match manifest")
    if payload_cas is not None and payload_cas.put(payload) != value["cid"]:
        raise ValueError("BT artifact payload CAS digest mismatch")
    return MemoryRecord("bt.artifact-manifest.v1", {"manifest": value, "payload_cid": value["cid"], "verified": True})


@dataclass(frozen=True)
class BtImportResult:
    """A verified BT record, its CAS address and, for artifacts, the payload digest."""
    record: MemoryRecord
    stored_cid: str
    payload_cid: str | None = None


def import_bt_message(message: dict[str, Any], *, cas: LocalCas) -> BtImportResult:
    """Verify a BT message and store the resulting record in the local CAS."""
    record = verified_bt_message(message)
    return BtImportResult(record, cas.put(record))


def import_bt_artifact(manifest: dict[str, Any], payload: bytes, *, cas: LocalCas, payload_cas: BinaryCas) -> BtImportResult:
    """Verify a BT artifact manifest against its payload, then store payload and record."""
    record = verified_bt_artifact(manifest, payload, payload_cas=payload_cas)
    return BtImportResult(record, cas.put(record), record.body["payload_cid"])
