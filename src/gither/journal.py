"""Append-only local journal for validated Gither signed receipts."""
from __future__ import annotations

import json
from pathlib import Path

from .receipts import Receipt


class ReceiptJournal:
    """Append-only JSONL file of signed receipts; unreadable or invalid lines are skipped on read."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def append(self, receipt: Receipt) -> str:
        """Append a receipt whose signature verifies and return its CID."""
        if not receipt.verifies():
            raise ValueError("refusing invalid receipt")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(receipt.to_record(), sort_keys=True, separators=(",", ":")) + "\n")
        return receipt.cid

    def receipts(self, *, index_root: str | None = None) -> list[Receipt]:
        """Return the verifying receipts, optionally only those bound to ``index_root``."""
        if not self.path.exists():
            return []
        output: list[Receipt] = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                receipt = Receipt.from_record(json.loads(line))
            except (ValueError, KeyError, TypeError, json.JSONDecodeError):
                continue
            if receipt.verifies() and (index_root is None or receipt.index_root == index_root):
                output.append(receipt)
        return output
