"""Stud sets and built-in props, served to core readers through ``legacy_library``."""
from pathlib import Path

from roblox_adapter.stages import setinfo
from roblox_adapter.stages.propinfo import PROPS
from studio_core.types import need, token
from reference_engine.common import ROOT, digest, read

from . import recipes, set_builder, studs, studs_layout

__all__ = ['recipes', 'set_builder', 'studs', 'studs_layout']

SHARED_SET_SOURCES = ('roblox_adapter/stages/sets.py', 'roblox_adapter/stages/sets_school.py',
                      'roblox_adapter/stages/setinfo.py')


def prop_revision(asset):
    need(asset in PROPS, 'unknown prop ' + asset)
    return {'revision': token([PROPS[asset], digest(ROOT / 'roblox_adapter/stages/propinfo.py'),
                               digest(ROOT / 'roblox_adapter/stages/proplib.py')]), 'files': {}, 'capabilities': []}


def set_meta(name):
    """Metadata of a saved declarative set; built-in procedural sets have none."""
    path = set_builder.LIB / (name + '.json')
    return read(path) if path.is_file() else {}


def set_revision(asset, revision):
    """Pinned identity of a stud set. ``revision(kind, id)`` resolves its dependencies."""
    need(asset in setinfo.SETS, 'unknown set ' + asset)
    paths = [set_builder.LIB / (asset + suffix) for suffix in ('.json', '.py')]
    files = {_relative(p): digest(p) for p in paths if p.is_file()}
    if not files:
        files = {name: digest(ROOT / name) for name in SHARED_SET_SOURCES if (ROOT / name).is_file()}
    caps = []
    if paths[0].is_file():
        meta = read(paths[0])
        if 'native_collection' in meta:
            from visual_asset_engine.construction.publication import native_metadata
            native = native_metadata('set', asset)
            need(native is not None, 'Missing native set collection')
            directory, _, receipt = native
            need(meta['native_collection'] == digest(directory / 'manifest.json'), 'Native set collection revision changed')
            need(meta.get('reference_geometry') == [{'kind': 'library', 'prop': asset, 'pos': [0, 0, 0]}],
                 'Native set placement changed')
            files['native:' + asset] = meta['native_collection']
            return {'revision': token(files), 'files': files, 'capabilities': receipt['capabilities']}
        if 'architecture' in meta:
            need(meta['architecture']['recipe']['name'] == asset, 'Architectural set identity mismatch')
            evidence = studs.validate(meta, meta['reference_geometry'])
            caps = ['authored_architecture']
            if evidence['openings']:
                caps.append('structural_openings')
            if evidence.get('forms'):
                caps.append('measured_architectural_forms')
            if any(f.get('reconstruction') for f in evidence.get('forms', [])):
                caps.append('calibrated_architectural_reconstruction')
            for prop in evidence['dependencies']:
                files['prop:' + prop] = revision('prop', prop)['revision']
            if evidence.get('dressing'):
                caps.append('constraint_dressed_environment')
            placements = meta['architecture']['recipe'].get('assets', []) + [
                x['placement'] for x in evidence.get('dressing', {}).get('decisions', []) if 'placement' in x]
            if any('mapped_graphic_surface' in a.get('required_capabilities', []) and 'wall_mount' in a
                   for a in placements):
                caps.append('architectural_graphic_mounts')
        for row in meta.get('reference_geometry', []):
            if row['kind'] == 'library':
                files['prop:' + row['prop']] = revision('prop', row['prop'])['revision']
    return {'revision': token(files), 'files': files, 'capabilities': caps}


def _relative(path):
    try:
        return str(path.relative_to(ROOT))
    except ValueError:          # tests and tools may point the library elsewhere
        return 'setlib/' + path.name


def set_receipt(asset):
    return studs.expected_receipt(read(set_builder.LIB / (asset + '.json')))


def set_mount(asset, mount_id, surface):
    """The prop mounted at ``mount_id`` and the instance name the renderer gives it."""
    meta = read(set_builder.LIB / (asset + '.json'))
    need('architecture' in meta, 'Set content requires authored architecture')
    found = [o for o in meta['reference_geometry'] if o.get('id') == mount_id and o['kind'] == 'library']
    need(len(found) == 1, 'Required mount absent')
    mount = next((m for m in meta['architecture']['evidence']['mounts'] if m['id'] == mount_id), None)
    if mount and mount['kind'] == 'wall':
        need(mount.get('surface') == surface, 'Required content is not outward wall-mount surface')
    return found[0]['prop'], asset + '_' + found[0]['id']


def set_dependencies(name):
    """Files that decide this set's render, and the prop ids it places."""
    files = [p for p in (set_builder.LIB / (name + suffix) for suffix in ('.json', '.py')) if p.is_file()]
    props = set()
    meta_path = set_builder.LIB / (name + '.json')
    if meta_path.is_file():
        try:
            meta = read(meta_path)
            props.update(str(g['prop']) for g in meta.get('reference_geometry', [])
                         if g.get('kind') == 'library' and g.get('prop'))
            for slot in meta.get('architecture', {}).get('recipe', {}).get('dressing', []):
                props.update(str(a['prop']) for a in slot.get('candidates', []) if a.get('prop'))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass                # the set itself is still hashed, so a change is still seen
    return files, props


def check_new_set(asset):
    need(asset not in setinfo.SETS and not any((set_builder.LIB / (asset + s)).exists() for s in ('.json', '.py')),
         'Set revision already exists')


def register_set(recipe_path):
    result = set_builder.create_set(recipe_path)
    setinfo._load_setlib()
    return result
