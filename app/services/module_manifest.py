"""Load + validate ``module-manifest.json`` (startup, /module/v1/manifest, CI).

Validation is dependency-free (no jsonschema; Vercel size budget): required
keys, types, and path shape are checked by hand. Invalid manifests fail loudly
in tests/CI and log an error at startup — the manifest is a published contract
and must never drift silently.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

MANIFEST_PATH = Path(__file__).resolve().parents[2] / "module-manifest.json"

_REQUIRED_TOP_LEVEL = {
    "schema_version": str,
    "module_id": str,
    "name": str,
    "version": str,
    "description": str,
    "core_compatibility": dict,
    "integration": dict,
    "capabilities": list,
    "permissions": list,
    "events_published": list,
    "events_consumed": list,
}
_REQUIRED_INTEGRATION_PATHS = (
    "api_base_path", "sync_base_path", "health_path", "capabilities_path",
    "webhook_receiver_path",
)


def validate_manifest(manifest: dict) -> list[str]:
    """Return a list of problems (empty = valid)."""
    problems: list[str] = []
    for key, typ in _REQUIRED_TOP_LEVEL.items():
        if key not in manifest:
            problems.append(f"missing required key: {key}")
        elif not isinstance(manifest[key], typ):
            problems.append(f"key {key!r} must be {typ.__name__}")
    integration = manifest.get("integration") or {}
    for key in _REQUIRED_INTEGRATION_PATHS:
        path = integration.get(key)
        if not isinstance(path, str) or not path.startswith("/"):
            problems.append(f"integration.{key} must be an absolute path")
    version = manifest.get("version", "")
    if isinstance(version, str) and version.count(".") != 2:
        problems.append(f"version {version!r} is not semver (x.y.z)")
    for lst in ("capabilities", "permissions", "events_published", "events_consumed"):
        items = manifest.get(lst)
        if isinstance(items, list) and not all(isinstance(i, str) for i in items):
            problems.append(f"{lst} must contain only strings")
    return problems


@lru_cache
def load_manifest() -> dict:
    with open(MANIFEST_PATH, encoding="utf-8") as fh:
        manifest = json.load(fh)
    problems = validate_manifest(manifest)
    if problems:
        raise ValueError("Invalid module-manifest.json: " + "; ".join(problems))
    return manifest
