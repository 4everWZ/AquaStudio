"""Read data shipped alongside extensions without loading any implementation."""

import json
from functools import cache
from pathlib import Path

from .validation import linked


@cache
def bundled_manifests():
    result, failures = [], []
    root = Path(__file__).parents[1] / "plugins"
    if not root.is_dir():
        return (), ()
    for folder in sorted(root.iterdir()):
        manifest = folder / "manifest.json"
        if not manifest.is_file() or not folder.name.isidentifier() or folder.name.startswith("_"):
            continue
        try:
            if any(linked(path) for path in (root, folder, manifest, folder / "backend", folder / "backend/__init__.py")):
                raise ValueError("linked package")
            meta = json.loads(manifest.read_text(encoding="utf-8"))
            if meta["id"] != folder.name or meta["protocol_version"] != 2:
                raise ValueError("invalid package identity or protocol")
            result.append(meta)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            failures.append((folder.name, type(exc).__name__))
    return tuple(result), tuple(failures)
