"""Layer-2 read access to published worlds and the optional legacy set library.

A published world is an immutable ``world_<id>`` asset in the registry. Every
reader resolves it here first. The stud-scale set system that the Roblox
renderer uses is reachable only through the ``legacy_library`` adapter hook, so
nothing in the core imports ``bounce/`` or ``roblox_adapter/``.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
import re
from typing import Any

from studio_core.io import IntegrityError, read_json_strict, studio_root

from .asset_registry import AssetRegistry
from .inventory import ADAPTER_REGISTRY, discover_adapters

WORLD_ID = re.compile(r'world_[a-z0-9_]{1,58}')
MANIFEST = 'world_assembly.json'
PLAN = 'plan.json'
ENABLE_HINT = 'publish it as a world, or set STUDIO_ADAPTERS=roblox_adapter for stud sets'


@dataclass(frozen=True)
class PublishedWorld:
    asset_id: str
    revision: str                 # SHA-256 over every published file
    manifest: dict[str, Any]
    files: dict[str, str]         # published name -> SHA-256
    paths: dict[str, Path]        # published name -> immutable CAS blob

    @property
    def blend_path(self) -> Path:
        return self.paths[self.manifest['blend']['name']]

    def capabilities(self) -> list[str]:
        m = self.manifest
        layers = m.get('layer_counts', {})
        evidence = [
            ('published_world', True),
            ('authored_architecture', layers.get('W1_SHELL')),
            ('structural_openings', m.get('openings')),
            ('measured_architectural_forms', m.get('forms')),
            ('calibrated_architectural_reconstruction', (m.get('reconstruction') or {}).get('observed_vertices')),
            ('constraint_dressed_environment', layers.get('W4_DRESSING')),
            ('architectural_graphic_mounts', m.get('mounts')),
        ]
        return [name for name, present in evidence if present]

    def mount(self, mount_id: str) -> dict[str, Any] | None:
        return next((m for m in self.manifest.get('mounts', []) if m['id'] == mount_id), None)

    def load_receipt(self) -> dict[str, str]:
        """What a renderer must report after linking this exact world."""
        name = self.manifest['blend']['name']
        return {'asset_id': self.asset_id, 'revision': self.revision, 'blend_sha256': self.files[name]}


def resolve_world(name: str, *, root: Path | str | None = None) -> PublishedWorld | None:
    """The registered world called ``name``, or ``None``. A damaged world raises."""
    if not isinstance(name, str) or not WORLD_ID.fullmatch(name):
        return None
    registry = AssetRegistry(Path(root) if root is not None else studio_root())
    entry = registry.load_index()['assets'].get(name)
    if entry is None or entry.get('provenance', {}).get('kind') != 'world':
        return None
    registry.verify_asset(name)
    members = entry['revisions'][entry['latest_revision']]['files']
    files = {rel: meta['sha256'] for rel, meta in members.items()}
    paths = {rel: registry.blob_path(sha) for rel, sha in files.items()}
    if MANIFEST not in paths or PLAN not in paths:
        raise IntegrityError(f'{name}: published world is missing its manifest or plan')
    manifest = read_json_strict(paths[MANIFEST])
    blend = manifest.get('blend', {})
    if manifest.get('schema') != 'world-assembly/v1' or files.get(blend.get('name')) != blend.get('sha256'):
        raise IntegrityError(f'{name}: manifest does not describe the published master')
    digest = hashlib.sha256(''.join(f'{k}\0{v}\n' for k, v in sorted(files.items())).encode()).hexdigest()
    return PublishedWorld(name, digest, manifest, files, paths)


def list_worlds(*, root: Path | str | None = None) -> list[str]:
    registry = AssetRegistry(Path(root) if root is not None else studio_root())
    return [e['asset_id'] for e in registry.list_assets()
            if WORLD_ID.fullmatch(e['asset_id']) and e.get('provenance', {}).get('kind') == 'world']


def world_rows(root: Path) -> list[dict[str, Any]]:
    """Catalogue rows for published worlds: a world binds wherever a set does."""
    rows = []
    for name in list_worlds(root=root):
        try:
            world = resolve_world(name, root=root)
        except (OSError, ValueError) as exc:
            rows.append({'kind': 'invalid_asset', 'id': name, 'error': str(exc)})
            continue
        rows.append({'kind': 'set', 'id': name, 'description': 'published metric world',
                     'revision_descriptor': {'kind': 'set', 'id': name, 'revision': world.revision,
                                             'capabilities': world.capabilities()}})
    return rows


def legacy_library() -> Any | None:
    """The adapter's stud-set module, or ``None`` while the adapter is off."""
    hook = ADAPTER_REGISTRY.get_hook('legacy_library')
    if hook is None:            # honor STUDIO_ADAPTERS from entry points that never discover adapters
        discover_adapters()
        hook = ADAPTER_REGISTRY.get_hook('legacy_library')
    return hook() if hook else None


def require_legacy_library(what: str) -> Any:
    library = legacy_library()
    if library is None:
        raise ValueError(f'{what} is not a published world; {ENABLE_HINT}')
    return library


