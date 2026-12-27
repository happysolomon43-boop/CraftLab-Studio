"""Turn ``{"asset_id": "world_x", ...}`` into the pinned world block of a SceneRevision.

The result names the published master, its hash and, for each shot tier, which
collections to link: proxy shots get terrain, shell and vistas under grey clay,
production shots get every resident layer. Zone residency is solved here, once,
so a tier swap only picks the other selection.

A shot's world block may give one camera or a list of them (the key frusta of a
moving camera). Without a camera every zone stays resident. A single camera also
places the shot camera when the shot declares no camera track.
"""
from fabrication_engine.contracts import fields, require
from production_engine import world_library

from .assembly_plan import shot_selection
from .kits_and_assembly import RESIDENCY_SCHEMA, frustum_planes, solve_zone_residency

SHOT_COLLECTION = 'WORLD_SHOT'
TIER_PROFILES = {'proxy': 'proxy', 'production_native': 'hero'}
MAX_CAMERAS = 64
OPTIONS = ('revision', 'camera', 'active_portals', 'sun_dir', 'reflection_probes', 'portal_depth')


def sun_direction(manifest):
    """Scene-to-sun unit vector of the first sun in the world, or ``None``."""
    for light in manifest.get('lights', []):
        if light.get('kind') == 'SUN':
            rows = light['matrix']                    # a sun shines down its local -Z
            return [rows[0][2], rows[1][2], rows[2][2]]
    return None


def _cameras(spec):
    cameras = spec.get('camera')
    if cameras is None:
        return []
    cameras = cameras if isinstance(cameras, list) else [cameras]
    require(1 <= len(cameras) <= MAX_CAMERAS, f'Give 1..{MAX_CAMERAS} cameras')
    for camera in cameras:
        frustum_planes(camera)                        # reject a bad camera even in a zoneless world
    return cameras


def _residency(manifest, spec, cameras):
    zones = [zone['id'] for zone in manifest['zones']]
    opened = spec.get('active_portals', [])
    known = {portal for zone in manifest['zones'] for portal in zone.get('portals', [])}
    unknown = sorted(set(opened) - known)
    require(not unknown, f"No zone in this world has the portal(s): {', '.join(unknown)}")
    if not cameras or not zones:
        return {'schema': RESIDENCY_SCHEMA, 'primary_zones': zones, 'indirect_zones': [], 'culled_zones': []}
    sun = spec.get('sun_dir', sun_direction(manifest))
    primary, indirect = set(), set()
    for camera in cameras:
        solved = solve_zone_residency(manifest, camera, opened, sun, spec.get('reflection_probes', ()),
                                      spec.get('portal_depth', 2))
        primary.update(solved['primary_zones'])
        indirect.update(solved['indirect_zones'])
    indirect -= primary
    return {'schema': RESIDENCY_SCHEMA, 'primary_zones': [z for z in zones if z in primary],
            'indirect_zones': [z for z in zones if z in indirect],
            'culled_zones': [z for z in zones if z not in primary and z not in indirect]}


def expand(spec, *, root=None):
    """Pin a published world for a shot. Specs that name no ``asset_id`` pass through."""
    if not isinstance(spec, dict) or 'asset_id' not in spec or 'selections' in spec:
        return spec
    fields(spec, ('asset_id',), OPTIONS, 'shot world')
    world = world_library.resolve_world(spec['asset_id'], root=root)
    require(world is not None, f"No published world called {spec['asset_id']}")
    require(spec.get('revision', world.revision) == world.revision,
            f"{spec['asset_id']}: the shot pins a different revision of this world")
    cameras = _cameras(spec)
    residency = _residency(world.manifest, spec, cameras)
    return {'asset_id': world.asset_id, 'revision': world.revision, 'collection': SHOT_COLLECTION,
            'blend_path': str(world.blend_path), 'sha256': world.files[world.manifest['blend']['name']],
            'residency': residency, 'view': cameras[0] if len(cameras) == 1 else None,
            'selections': {tier: shot_selection(world.manifest, residency, profile)
                           for tier, profile in TIER_PROFILES.items()}}


def for_shot(project_dir, shot_id, *, root=None):
    """The expanded world of one shot in ``project_snapshot.json``, or ``None`` to keep the default."""
    from pathlib import Path

    from studio_core.io import read_json_strict

    snapshot = Path(project_dir) / 'project_snapshot.json'
    if not snapshot.is_file():
        return None
    spec = ((read_json_strict(snapshot).get('shots') or {}).get(shot_id) or {}).get('world')
    return expand(spec, root=root) if isinstance(spec, dict) and 'asset_id' in spec else None
