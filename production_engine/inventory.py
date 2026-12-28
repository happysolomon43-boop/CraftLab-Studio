"""Layer-2 read-only asset discovery across AssetRegistry and installed library manifests.

Zero upward imports from reference_engine, director_engine, or higher domain layers.
Optional runtime plugins (e.g. roblox_adapter in P02) attach via ``register_provider()``.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
import importlib
import os
from pathlib import Path
import re
from typing import Any, Callable, Sequence

from studio_core.io import read_json_strict, sha256_file, studio_root

from .asset_registry import AssetRegistry

ProviderFn = Callable[[Path], list[dict[str, Any]]]
_PROVIDERS: list[ProviderFn] = []
_ADAPTER_MOD_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_.]*$")


@dataclass(frozen=True)
class AdapterHandle:
    """Optional external domain adapter registered via discover_adapters()."""

    name: str
    namespaces: tuple[str, ...] = ()
    importers: dict[str, Callable[..., Any]] = field(default_factory=dict)
    unit_converters: dict[str, Callable[[float], float]] = field(default_factory=dict)
    cli_commands: dict[str, Callable[[Sequence[str]], Any]] = field(default_factory=dict)
    story_loader: Any = None
    inventory_provider: ProviderFn | None = None
    hooks: dict[str, Any] = field(default_factory=dict)


class AdapterRegistry:
    """In-memory registry for optional adapters (empty/off by default in pure RRS mode)."""

    def __init__(self) -> None:
        self._adapters: dict[str, AdapterHandle] = {}

    def register(self, handle: AdapterHandle) -> AdapterHandle:
        if not isinstance(handle, AdapterHandle) or not handle.name:
            raise ValueError("Expected AdapterHandle with non-empty name")
        self._adapters[handle.name] = handle
        return handle

    def unregister(self, name: str) -> AdapterHandle | None:
        return self._adapters.pop(name, None)

    def clear(self) -> None:
        self._adapters.clear()

    def get(self, name: str) -> AdapterHandle | None:
        return self._adapters.get(name)

    def list_adapters(self) -> list[AdapterHandle]:
        return list(self._adapters.values())

    def get_story_loader(self) -> Any | None:
        for handle in self._adapters.values():
            if handle.story_loader is not None:
                return handle.story_loader
        return None

    def get_hook(self, name: str, default: Any = None) -> Any:
        for handle in self._adapters.values():
            if name in handle.hooks:
                return handle.hooks[name]
        return default

    def get_cli_commands(self) -> dict[str, Callable[[Sequence[str]], Any]]:
        commands: dict[str, Callable[[Sequence[str]], Any]] = {}
        for handle in self._adapters.values():
            commands.update(handle.cli_commands)
        return commands

    def snapshot(self) -> dict[str, AdapterHandle]:
        return dict(self._adapters)

    def restore(self, snap: dict[str, AdapterHandle]) -> None:
        self._adapters = dict(snap)


ADAPTER_REGISTRY = AdapterRegistry()


def discover_adapters(
    allowlist: Sequence[str] | None = None,
    *,
    registry: AdapterRegistry | None = None,
) -> list[AdapterHandle]:
    """Dynamically load allowlisted adapters from STUDIO_ADAPTERS (empty -> off by default)."""
    reg = ADAPTER_REGISTRY if registry is None else registry
    if allowlist is None:
        raw = os.environ.get("STUDIO_ADAPTERS", "")
        names = [part.strip() for part in raw.split(",") if part.strip()]
    else:
        names = [str(part).strip() for part in allowlist if str(part).strip()]
    loaded: list[AdapterHandle] = []
    for mod_name in names:
        if not _ADAPTER_MOD_RE.fullmatch(mod_name):
            raise ValueError(f"Invalid adapter module name: {mod_name!r}")
        mod = importlib.import_module(mod_name)
        register_fn = getattr(mod, "register_adapter", None)
        if not callable(register_fn):
            raise ValueError(f"Adapter module {mod_name!r} missing callable register_adapter(registry)")
        handle = register_fn(reg)
        if isinstance(handle, AdapterHandle):
            loaded.append(handle)
    return loaded


def register_provider(fn: ProviderFn) -> None:
    """Register an optional adapter/domain inventory provider."""
    if fn not in _PROVIDERS:
        _PROVIDERS.append(fn)


def clear_providers() -> None:
    _PROVIDERS.clear()


def _static_value(node: ast.expr) -> Any:
    """A literal, also allowing ``dict(key=literal)`` calls. Nothing is executed."""
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "dict"
            and not node.args and all(k.arg for k in node.keywords)):
        return {k.arg: _static_value(k.value) for k in node.keywords}
    if isinstance(node, ast.Dict) and all(k is not None for k in node.keys):
        return {ast.literal_eval(k): _static_value(v) for k, v in zip(node.keys, node.values)}
    return ast.literal_eval(node)


def _parse_static_dict(py_path: Path, var_name: str) -> dict[str, Any]:
    """Safely read top-level literal dict assignments (e.g. SETS/PROPS) without importing."""
    if not py_path.is_file():
        return {}
    try:
        tree = ast.parse(py_path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id == var_name:
                        val = _static_value(node.value)
                        if isinstance(val, dict):
                            return val
    except (OSError, SyntaxError, ValueError):
        return {}
    return {}


def _read_registry_rows(root: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    reg = AssetRegistry(root)
    for entry in reg.list_assets():
        rev = entry["revisions"][entry["latest_revision"]]
        rows.append(
            {
                "kind": "registry_asset",
                "id": entry["asset_id"],
                "tags": entry.get("tags", []),
                "license": entry.get("source_license"),
                "epistemic_tag": entry.get("epistemic_tag"),
                "revision_descriptor": {
                    "kind": "registry_asset",
                    "id": entry["asset_id"],
                    "revision": rev["primary_sha256"],
                    "capabilities": list(entry.get("tags", [])),
                },
            }
        )
    return rows


def _read_avatar_rows(root: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    base = root / "assets" / "avatars_classic"
    if not base.is_dir():
        return rows
    for p in sorted(base.iterdir()):
        avatar_json = p / "avatar.json"
        if not avatar_json.is_file():
            continue
        try:
            doc = read_json_strict(avatar_json)
            row: dict[str, Any] = {
                "kind": "character",
                "id": p.name,
                "managed": bool(doc.get("schema") in (1, 2) or doc.get("identity")),
            }
            if doc.get("identity"):
                row["identity"] = doc["identity"]
            if "version" in doc:
                row["version"] = doc["version"]
            if "description" in doc:
                row["description"] = doc["description"]
            info = doc.get("atelier")
            if isinstance(info, dict):
                portrait = info.get("portrait")
                portrait_faces: list[str] = []
                portrait_caps: dict[str, Any] = {}
                if isinstance(portrait, dict) and portrait.get("schema") == "portrait-composition/v2":
                    artwork = portrait.get("artwork") or {}
                    portrait_faces = list(artwork)
                    portrait_caps = {k: v.get("capabilities", {}) for k, v in artwork.items() if isinstance(v, dict)}
                row["atelier"] = {
                    "foundation": info.get("foundation"),
                    "needs": info.get("needs", []),
                    "portrait": bool(portrait),
                    "portrait_faces": portrait_faces,
                    "portrait_capabilities": portrait_caps,
                    "private_only": bool(info.get("private_only", False)),
                }
            rows.append(row)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            rows.append({"kind": "invalid_asset", "id": p.name, "error": str(exc)})
    return rows


def _read_prop_and_set_rows(root: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    # Read legacy set/prop metadata statically without importing the adapter or reference_engine.
    props = _parse_static_dict(root / "roblox_adapter" / "stages" / "propinfo.py", "PROPS")
    for name, meta in props.items():
        rows.append({"kind": "prop", "id": name, "metadata": meta})

    sets = _parse_static_dict(root / "roblox_adapter" / "stages" / "setinfo.py", "SETS")
    setlib = root / "roblox_adapter" / "stages" / "setlib"
    seen_sets: set[str] = set()
    for name, meta in sets.items():
        seen_sets.add(name)
        desc = str(meta.get("use", "")) if isinstance(meta, dict) else ""
        row: dict[str, Any] = {"kind": "set", "id": name, "description": desc}
        meta_file = setlib / f"{name}.json"
        if meta_file.is_file():
            try:
                doc = read_json_strict(meta_file)
                if "architecture" in doc:
                    row["description"] = (row["description"] + " · authored architecture").strip(" ·")
                row["revision_descriptor"] = {
                    "kind": "set",
                    "id": name,
                    "revision": sha256_file(meta_file),
                }
            except (OSError, ValueError):
                pass
        rows.append(row)
    if setlib.is_dir():
        for meta_file in sorted(setlib.glob("*.json")):
            sid = meta_file.stem
            if sid in seen_sets:
                continue
            try:
                doc = read_json_strict(meta_file)
                desc = str(doc.get("description") or doc.get("use") or "")
                rows.append(
                    {
                        "kind": "set",
                        "id": sid,
                        "description": desc,
                        "revision_descriptor": {
                            "kind": "set",
                            "id": sid,
                            "revision": sha256_file(meta_file),
                        },
                    }
                )
            except (OSError, ValueError) as exc:
                rows.append({"kind": "invalid_asset", "id": sid, "error": str(exc)})
    return rows


def _read_premium_and_media_rows(root: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    prop_lib = root / "assets" / "premium_library"
    if prop_lib.is_dir():
        for p in sorted(prop_lib.iterdir()):
            manifest_path = p / "manifest.json"
            if not p.is_dir() or p.name.startswith(".") or not manifest_path.is_file():
                continue
            try:
                m = read_json_strict(manifest_path)
                if m.get("schema") == 3 and m.get("native_kind") == "set":
                    continue
                row: dict[str, Any] = {
                    "kind": "prop",
                    "id": p.name,
                    "metadata": m,
                    "description": f"{m.get('category', 'prop')} (managed geometry)",
                    "revision_descriptor": {
                        "kind": "prop",
                        "id": p.name,
                        "revision": sha256_file(manifest_path),
                    },
                }
                rows.append(row)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                rows.append({"kind": "invalid_asset", "id": p.name, "error": str(exc)})

    portrait_catalog = root / "assets" / "private_starter" / "portrait_catalog.json"
    if portrait_catalog.is_file():
        try:
            doc = read_json_strict(portrait_catalog)
            entries = doc.get("faces", doc.get("portraits", [])) if isinstance(doc, dict) else doc
            if isinstance(entries, list):
                for entry in entries:
                    if isinstance(entry, dict):
                        rows.append({"kind": "portrait_face", **entry})
        except (OSError, ValueError, KeyError, TypeError) as exc:
            rows.append({"kind": "invalid_asset", "id": "portrait_collection", "error": str(exc)})

    return rows


def catalog(query: str = "", *, root: Path | str | None = None) -> list[dict[str, Any]]:
    """Discover registered and installed assets without mutating sources or importing upward."""
    base = Path(root).resolve() if root is not None else studio_root()
    rows: list[dict[str, Any]] = []
    rows.extend(_read_registry_rows(base))
    rows.extend(_read_avatar_rows(base))
    from .world_library import legacy_library, world_rows

    rows.extend(world_rows(base))
    if legacy_library() is not None:  # stud sets and built-in props belong to the adapter
        rows.extend(_read_prop_and_set_rows(base))
    rows.extend(_read_premium_and_media_rows(base))
    for provider in list(_PROVIDERS):
        rows.extend(provider(base))
    for handle in ADAPTER_REGISTRY.list_adapters():
        if handle.inventory_provider is not None:
            rows.extend(handle.inventory_provider(base))
    q = query.casefold()
    return [r for r in rows if q in str(r).casefold()]
