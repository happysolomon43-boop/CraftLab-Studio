"""One authored JSON file to one published metric world (``world-project/v1``).

This runs the W0-W6 generators in order and hands their records to
``publish_world``. All seeds derive from the world bible, so the same project
publishes the same geometry. Meshes may be written inline or as paths to JSON
files inside the project folder.
"""
import json
from pathlib import Path

from fabrication_engine.contracts import fields, identifier, require
from studio_core.io import studio_root

from . import assembly_plan, dressing as dressing_engine, terrain_env
from .architecture import compile_shell
from .kits_and_assembly import publish_world, validate_kit_asset, validate_world_bible
from .navmesh import NavBVH

SCHEMA = 'world-project/v1'
MAX_PROJECT_BYTES = 64_000_000
OPTIONAL = ('terrain', 'shell', 'kits', 'kit_meshes', 'rocks', 'foliage', 'dressing', 'heroes', 'weathering',
            'vistas', 'materials', 'source_license')


class _Project:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.root = self.path.parent
        self.data = self._json(self.path)
        require(isinstance(self.data, dict) and self.data.get('schema') == SCHEMA, f'Expected schema {SCHEMA}')
        fields(self.data, ('schema', 'bible'), OPTIONAL, 'world project')

    def _json(self, path):
        require(path.is_file() and path.stat().st_size <= MAX_PROJECT_BYTES, f'Missing or oversized file: {path.name}')
        return json.loads(path.read_text(encoding='utf-8'))

    def load(self, value):
        """An inline record, or the JSON file a relative path names."""
        if not isinstance(value, str):
            return value
        path = (self.root / value).resolve()
        require(path.is_relative_to(self.root), f'World project file escapes the project folder: {value}')
        return self._json(path)


def build_inputs(path):
    """Run every generator. Returns ``(bible, root, publish_world keyword arguments)``."""
    project = _Project(path)
    data, load = project.data, project.load
    bible = validate_world_bible(load(data['bible']))
    seed = bible['seed']
    require('terrain' in data or 'shell' in data, 'A world needs terrain or a shell')

    terrain = None
    if 'terrain' in data:
        block = fields(load(data['terrain']), ('spec',), ('splines', 'building_pads'), 'terrain block')
        require(isinstance(block.get('building_pads', True), bool), 'terrain.building_pads is true or false')
        terrain = terrain_env.build_heightmap(block['spec'], seed, project.root)
        if block.get('splines'):
            terrain = terrain_env.carve_splines(terrain, block['splines'])

    kits = {name: validate_kit_asset(load(record)) for name, record in data.get('kits', {}).items()}
    kit_meshes = {name: load(mesh) for name, mesh in data.get('kit_meshes', {}).items()}
    shell = compile_shell(load(data['shell']), kits) if 'shell' in data else None

    if terrain is not None:
        placed = _placed_kits(shell, kits, kit_meshes)
        if block.get('building_pads', True):     # floors meet the ground before anything is placed on it
            terrain = terrain_env.grade_building_pads(terrain, shell, placed)
        # nothing may be scattered through a floor, wall or kit piece
        terrain = terrain.reserve(terrain_env.building_footprints(shell, placed, ground=terrain))

    scatters = []
    for kind, build in (('rocks', terrain_env.build_rock_family), ('foliage', terrain_env.build_foliage_family)):
        for index, raw in enumerate(data.get(kind, [])):
            row = fields(raw, ('id', 'family', 'scatter'), label=f'{kind} entry')
            require(terrain is not None, f'{kind} are scattered on terrain; add a terrain block')
            family = build(row['family'], seed + 101 + index)
            points = terrain_env.scatter_points(
                terrain, {'body_radius_m': terrain_env.family_radius(family), **row['scatter']}, seed + 1 + index)
            scatters.append({'id': identifier(row['id']), 'family': family, 'points': points})

    heroes = []
    for raw in data.get('heroes', []):
        row = fields(raw, ('id', 'mesh'), ('pos_m', 'yaw_rad', 'zone_id', 'asset_id', 'surface'), 'hero')
        heroes.append({**row, 'mesh': load(row['mesh'])})

    dressing, item_meshes = None, None
    if 'dressing' in data:
        block = fields(load(data['dressing']), ('kit', 'rules', 'item_meshes'),
                       ('camera', 'hero_faces', 'actor_paths', 'hand_overrides', 'story_overrides', 'framing',
                        'grounding'), 'dressing block')
        item_meshes = {name: [load(m) for m in family] for name, family in block['item_meshes'].items()}
        world = NavBVH.from_world(terrain=terrain, shell=shell, kits=_placed_kits(shell, kits, kit_meshes),
                                  hero_props=[_placed(h) for h in heroes])
        options = {k: block[k] for k in ('camera', 'hero_faces', 'actor_paths', 'hand_overrides',
                                         'story_overrides', 'framing', 'grounding') if k in block}
        dressing = dressing_engine.dress(block['kit'], block['rules'], world, seed=seed, terrain=terrain, shell=shell,
                                       **options)

    weathering = None
    if 'weathering' in data:
        instances = _placed_kits(shell, kits, kit_meshes)
        weathering = terrain_env.build_weathering_spec(data['weathering'], terrain, shell, instances, seed)
    vistas = terrain_env.build_vista_layer(data['vistas'], seed, terrain) if 'vistas' in data else None

    return bible, project.root, {
        'terrain': terrain, 'shell': shell, 'kits': kits, 'kit_meshes': kit_meshes, 'dressing': dressing,
        'item_meshes': item_meshes, 'scatters': scatters, 'heroes': heroes, 'weathering': weathering,
        'vistas': vistas, 'materials': data.get('materials'),
        'source_license': data.get('source_license', 'unspecified')}


def _transformed(mesh, matrix):
    import numpy as np

    vertices = np.asarray(mesh['vertices'], float) @ matrix[:3, :3].T + matrix[:3, 3]
    return {**mesh, 'vertices': vertices.tolist()}


def _placed_kits(shell, kits, meshes):
    """World-space kit meshes, so dressing and decals see the walls the kits add."""
    placed = []
    for bay in (shell or {}).get('kit_bays', []):
        kit = bay['kit_asset_id']
        require(kit in kits and kit in meshes, f"Kit bay {bay['id']}: missing record or mesh for {kit}")
        for transform in assembly_plan._kit_instances(bay, kits[kit]):
            placed.append(_transformed(meshes[kit], transform))
    return placed


def _placed(hero):
    transform = assembly_plan.matrix(hero.get('pos_m', (0, 0, 0)),
                                     dressing_engine.rotation(hero.get('yaw_rad', 0.0)))
    return _transformed(hero['mesh'], transform)


def publish_project(path, out_dir=None, *, assemble=None, registry=None):
    """Publish the project's world and register it where the studio's readers look."""
    from production_engine.asset_registry import AssetRegistry

    bible, root, inputs = build_inputs(path)
    out_dir = Path(out_dir) if out_dir else root
    if registry is None:
        registry = AssetRegistry(studio_root())
    manifest = publish_world(bible, out_dir, root=root, assemble=assemble, registry=registry, **inputs)
    name = f"world_{bible['world_id']}"
    return {'world': name, 'directory': str(out_dir.resolve() / 'masters' / name),
            'layer_counts': manifest['layer_counts'], 'stats': manifest['stats']}
