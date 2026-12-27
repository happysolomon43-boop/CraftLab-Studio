"""S0-S5 asset sculpting: the one home for every sculpting route.

rungs         gated S0-S5 manifest, canonical collections and sculpt brushes
recipe        immutable SculptGL-style stroke recipes (`recipe_scene` saves .blend)
foundation    bounded regional editing of an existing base mesh
assembly      multi-component sculpted props
native_edit   portable vertex/triangle/UV record and its validator
rig_contract  sculpted rig recipes and receipts (`rig_scene` authors in Blender)
body          native R6 body-part sculpting

The `rungs` names are re-exported lazily, so importing one submodule costs no
more than importing the module it replaced and cannot create an import cycle.
"""
from importlib import import_module

_RUNG_EXPORTS = frozenset((
    'SCHEMA', 'MANIFEST', 'COLLECTIONS', 'GATES', 'RUNGS', 'master_name',
    'ensure_collections', 'load_manifest', 'submit_rung', 'falloff',
    'vertex_normals', 'brush', 'apply_brush',
))


def __getattr__(name):
    if name not in _RUNG_EXPORTS:
        raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
    return getattr(import_module('.rungs', __name__), name)


def __dir__():
    return sorted(set(globals()) | _RUNG_EXPORTS)
