"""Crash-resumable state for long-running local Gither work."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def state_path() -> Path:
    """Return the run-state file under ``$XDG_STATE_HOME/gither``, creating the directory."""
    root = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "gither"
    root.mkdir(parents=True, exist_ok=True)
    return root / "run-state.json"


def load_state() -> dict[str, Any]:
    """Return the saved run state, or an empty v1 state."""
    path = state_path()
    if not path.exists():
        return {"schema": "gither.run-state.v1", "checkpoints": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def checkpoint(name: str, value: dict[str, Any]) -> Path:
    """Save ``value`` as the named checkpoint, replacing the state file atomically."""
    state = load_state()
    state.setdefault("checkpoints", {})[name] = value
    path = state_path()
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)
    return path
