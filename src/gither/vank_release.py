"""Independent Gither gate for a Vank Base market release document."""

from __future__ import annotations

import json
from pathlib import Path

from .canonical import cid


def verify_vank_market_release(path: Path, *, require_enabled: bool = False) -> list[str]:
    """Return why a Vank Base market release must not go live; an empty list means it passes."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"unreadable Vank release: {type(exc).__name__}"]
    errors: list[str] = []
    if document.get("schema") != "vank.base-market-release.v1":
        return ["unexpected Vank market release schema"]
    release, listings = document.get("release"), document.get("listings")
    if not isinstance(release, dict) or not isinstance(listings, list):
        return ["release and listings are required"]
    try:
        expected_root = cid({"kind": "vank.base-asset-registry-root.v1", "listings": sorted(listings, key=lambda item: item["contract"])})
    except (KeyError, TypeError, ValueError):
        return ["invalid listing records"]
    if release.get("registry_root") != expected_root:
        errors.append("registry root does not match supplied listing records")
    contracts = {item.get("contract", "").lower(): item for item in listings if item.get("active")}
    for side in ("base_contract", "quote_contract"):
        if release.get(side, "").lower() not in contracts:
            errors.append(f"{side} is not an active reviewed listing")
    if not release.get("audit_reference"):
        errors.append("release lacks independent audit reference")
    if not release.get("gither_release_root"):
        errors.append("release lacks Gither index root")
    if not release.get("escrow_bytecode_sha256", "").startswith("sha256:"):
        errors.append("release lacks escrow bytecode hash")
    if not isinstance(release.get("finality_confirmations"), int) or release.get("finality_confirmations", 0) <= 0:
        errors.append("release has no positive finality threshold")
    if require_enabled and release.get("enabled") is not True:
        errors.append("release is not explicitly enabled")
    return errors
