"""Bake and pin every simulated layer of one placed effect.

The host side (:func:`run_bake`) writes a job and runs this file inside Blender
under :func:`blender_runtime.run_managed`. The Blender side (:func:`bake_entry`)
keeps each layer's cache in ``<out>/<node id>/`` and reuses it only while the
recipe, colliders, Blender version and the geometry it was baked from are all
unchanged. Anything stale fails closed until ``rebake`` is asked for.
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

if __package__ in (None, ''):                       # run by Blender as a script
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from studio_core.io import (IntegrityError, PathSafetyError, SchemaError, StudioError, read_json_strict,
                            studio_root, write_json_atomic)
from vfx_engine import caches as K
from vfx_engine.recipe import SIMULATED_BUILDERS, compile_scene_effect, scene_effect

JOB_SCHEMA = 'vfx-bake-job/v1'
INPUTS_NAME = 'inputs.json'                         # what a node was baked from, beside its manifest
SOLVER_BUILDERS = ('volumetric', 'liquid')          # baked from a fluid domain authored in the .blend


class BakeError(IntegrityError):
    """A bake that was refused or did not finish. ``code`` matches the cache codes where one applies."""

    def __init__(self, message, code='VFX_BAKE_ERROR'):
        super().__init__(message, code=code)


def default_out(root, graph) -> Path:
    """Named by the graph hash, so an edited recipe never collides with its earlier bake."""
    return Path(root) / 'vfx_caches' / f'{graph["brief_id"]}-{graph.sha256[:12]}'


def _simulated(graph):
    return [n for n in graph.nodes if n['type'] in SIMULATED_BUILDERS]


def delta_target(graph, *, root, delta_root, shot_id):
    """Where this effect's ``state_delta_out`` goes, or ``None`` when it leaves nothing for the next shot."""
    relative = graph.data.get('state_delta_out')
    if relative is None:
        return None
    if not any(n['type'] == 'destruction' for n in graph.nodes):
        raise SchemaError(f'{graph["brief_id"]}: state_delta_out carries destruction debris; this recipe has none')
    if delta_root is None or not shot_id:
        raise SchemaError(f'{graph["brief_id"]}: state_delta_out needs --delta-root <project folder> and --shot <id>')
    base = resolve_out(root, delta_root, graph)
    target = (base / relative).resolve()
    if not target.is_relative_to(base) or target.suffix != '.json':
        raise PathSafetyError(f'state_delta_out is a .json file inside the project: {relative!r}')
    return target


def check_request(graph, *, domains, blend):
    """Refuse an incomplete request before starting Blender."""
    nodes = _simulated(graph)
    solver = {n['id'] for n in nodes if n['type'] in SOLVER_BUILDERS}
    stray = sorted(set(domains) - solver)
    if stray:
        raise SchemaError(f'--domain names no volumetric or liquid layer: {", ".join(stray)}')
    missing = sorted(solver - set(domains))
    if missing:
        raise SchemaError(f'{graph["brief_id"]}: name the fluid domain of each solver layer with '
                          + ' '.join(f'--domain {n}=<object>' for n in missing))
    needs_scene = solver or graph['anchors'].get('colliders') or any(n['type'] == 'destruction' for n in nodes)
    if needs_scene and blend is None:
        raise SchemaError(f'{graph["brief_id"]}: this bake reads the shot\'s set; pass --blend <file.blend>')


def resolve_out(root, out, graph) -> Path:
    """Caches are referenced by paths relative to the studio root, so they must live inside it."""
    root = Path(root).resolve()
    target = (default_out(root, graph) if out is None else Path(out))
    target = (target if target.is_absolute() else root / target).resolve()
    if target == root or not target.is_relative_to(root):
        raise PathSafetyError(f'Cache directory must be inside the studio: {target}')
    return target


# ---- inside Blender --------------------------------------------------------------
def _authored(obj):
    """Digest of an object's own mesh and placement, without evaluating any modifier or simulation."""
    mesh = obj.data
    mesh.calc_loop_triangles()
    matrix = obj.matrix_world
    return K.mesh_digest([list(matrix @ v.co) for v in mesh.vertices], [list(t.vertices) for t in mesh.loop_triangles])


def _plain_settings(settings):
    """Every scalar and vector solver setting; pointers and cache bookkeeping are not inputs."""
    out = {}
    for prop in settings.bl_rna.properties:
        key = prop.identifier
        if prop.is_readonly or prop.type in ('POINTER', 'COLLECTION') or key.startswith('cache_'):
            continue
        value = getattr(settings, key)
        if isinstance(value, set):
            value = sorted(value)
        elif isinstance(value, float):
            value = round(value, 6)
        elif not isinstance(value, (int, str, bool)):
            value = [round(float(v), 6) for v in value]
        out[key] = value
    return out


def _solver_setup(bpy, domain):
    """The domain plus every inflow and obstacle: moving any of them changes what the solver writes."""
    obj = bpy.data.objects.get(domain)
    if obj is None:
        raise BakeError(f'Fluid domain {domain!r} is not in the scene')
    settings = K._domain(obj)
    bpy.context.view_layer.update()
    others = {}
    for other in sorted(bpy.context.scene.objects, key=lambda o: o.name):
        for modifier in other.modifiers:
            if modifier.type != 'FLUID' or modifier.fluid_type not in ('FLOW', 'EFFECTOR'):
                continue
            part = modifier.flow_settings if modifier.fluid_type == 'FLOW' else modifier.effector_settings
            others[other.name] = {'role': modifier.fluid_type, 'geometry': _authored(other),
                                  'settings': _plain_settings(part)}
    return {'name': domain, 'geometry': _authored(obj), 'settings': _plain_settings(settings), 'bodies': others}


def _scene_inputs(bpy, graph, node, domain):
    """Geometry and solver settings that shape this node's cache but are not part of the graph hash."""
    names = set()
    if node['type'] == 'destruction':
        names.update(graph['anchors'].get('targets', []))
    return {'targets': K.hash_colliders(bpy, sorted(names)),
            'domain': None if domain is None else _solver_setup(bpy, domain)}


def _reusable(node_dir, graph, node_id, snapshot, inputs, blender_version):
    """The pinned manifest if it is still exactly what this request would bake, else raise."""
    report = K.verify_cache(node_dir / K.MANIFEST_NAME, expected_graph=graph,
                            expected_collider_hashes=snapshot, blender_version=blender_version)
    if report['node_id'] != node_id:
        raise BakeError(f'{node_dir} holds the cache of {report["node_id"]}', 'INVALID_MANIFEST')
    receipt = node_dir / INPUTS_NAME
    if not receipt.is_file() or read_json_strict(receipt) != inputs:
        raise BakeError(f'{node_id}: the set it was baked from changed', 'INPUT_DRIFT')
    return report


def _swap_in(fresh: Path, node_dir: Path):
    """Replace ``node_dir`` with a finished bake; the old cache survives any failure."""
    if not node_dir.exists():
        fresh.rename(node_dir)
        return
    old = Path(tempfile.mkdtemp(dir=node_dir.parent, prefix='.old-'))
    node_dir.rename(old / 'cache')
    try:
        fresh.rename(node_dir)
    except BaseException:
        (old / 'cache').rename(node_dir)
        raise
    finally:
        if not (old / 'cache').exists() or node_dir.exists():
            shutil.rmtree(old, ignore_errors=True)


def _write_state_delta(bpy, graph, manifests: dict, target: Path, shot_id: str) -> dict:
    """The ``state-delta/v1`` that carries the resting debris into the next shot.

    Residue files are copied beside the delta, which is where the scene worker
    resolves them. A destroyed target is listed as removed only when the set
    tracks it (``studio_entity_id``): the next shot must bind every removed id.
    """
    removed, untracked = [], []
    for name in graph['anchors'].get('targets', []):
        obj = bpy.data.objects.get(name)
        entity = None if obj is None else obj.get('studio_entity_id')
        (removed if entity else untracked).append(str(entity or name))
    residues, delta = [], None
    for node_id, manifest in sorted(manifests.items()):
        end = graph.node(node_id)['end_frame']
        delta = K.state_delta_record(manifest, source_shot_id=shot_id, end_frame=end - 1,
                                     removed=removed if delta is None else ())
        for row in delta['sim_residues']:
            source = manifest.base_dir / row['artifact_uri']
            destination = target.parent / row['artifact_uri']
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
            # Two effects with the same layer layout must not claim one residue object.
            residues.append({**row, 'id': f'res_{graph["brief_id"]}_{node_id}'})
    record = {**delta, 'removed': sorted(removed), 'sim_residues': residues,
              'end_frame': max(graph.node(n)['end_frame'] for n in manifests) - 1}
    target.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(target, record)
    return {'removed': sorted(removed), 'untracked_targets': untracked, 'residues': len(residues)}


def bake_entry(bpy, entry: dict, fps, *, root, out, domains=None, rebake=False, delta_root=None,
               shot_id=None) -> dict:
    """``{caches, layers}`` for every simulated layer of ``entry``, baked against the loaded scene."""
    entry = scene_effect(entry)
    graph = compile_scene_effect(entry, fps)
    domains = dict(domains or {})
    root, out = Path(root).resolve(), resolve_out(root, out, graph)
    delta_path = delta_target(graph, root=root, delta_root=delta_root, shot_id=shot_id)
    snapshot = K.hash_colliders(bpy, [row['object_id'] for row in graph['anchors']['colliders']])
    K.check_collider_snapshot(graph, snapshot)
    version = bpy.app.version_string

    # Decide everything before baking anything, so a stale layer cannot leave a half-updated effect.
    plan = []
    for node in _simulated(graph):
        node_dir = out / node['id']
        inputs = _scene_inputs(bpy, graph, node, domains.get(node['id']))
        report = None
        if node_dir.exists() and not rebake:
            try:
                report = _reusable(node_dir, graph, node['id'], snapshot, inputs, version)
            except (StudioError, ValueError, OSError) as error:
                code = getattr(error, 'code', 'INVALID_MANIFEST')
                raise BakeError(f'{node_dir} is stale or damaged ({error}); pass --rebake to replace it', code) from error
        plan.append((node, node_dir, inputs, report))

    out.mkdir(parents=True, exist_ok=True)
    rows, caches = [], {}
    for node, node_dir, inputs, report in plan:
        node_id, status = node['id'], 'reused'
        if report is None:
            status = 'rebaked' if node_dir.exists() else 'baked'
            work = Path(tempfile.mkdtemp(dir=out, prefix='.new-'))
            try:
                if node['type'] in SOLVER_BUILDERS:
                    K.bake_and_pin(bpy, graph, work / node_id, collider_snapshot=snapshot, node_id=node_id,
                                   source=bpy.data.objects[domains[node_id]])
                else:
                    from vfx_engine.builders import bake_graph

                    bake_graph(bpy, graph, work, collider_snapshot=snapshot, only={node_id})
                write_json_atomic(work / node_id / INPUTS_NAME, inputs)
                report = _reusable(work / node_id, graph, node_id, snapshot, inputs, version)
                _swap_in(work / node_id, node_dir)
            finally:
                shutil.rmtree(work, ignore_errors=True)
        relative = (node_dir / K.MANIFEST_NAME).relative_to(root).as_posix()
        caches[node_id] = relative
        rows.append({'node_id': node_id, 'status': status, 'manifest': relative, 'frames': report['frames'],
                     'bytes': report['bytes'], 'manifest_sha256': report['manifest_sha256']})
    result = {'brief_id': graph['brief_id'], 'graph_sha256': graph.sha256, 'blender_version': version,
              'caches': caches, 'layers': rows}
    if delta_path is not None:
        manifests = {n['id']: K.CacheManifest.load(out / n['id'] / K.MANIFEST_NAME)
                     for n in graph.nodes if n['type'] == 'destruction'}
        result['state_delta'] = {'path': delta_path.relative_to(root).as_posix(),
                                 **_write_state_delta(bpy, graph, manifests, delta_path, shot_id)}
    return result


def _worker(job_path, result_path):
    import bpy

    job = read_json_strict(job_path)
    try:
        if job.get('schema') != JOB_SCHEMA:
            raise SchemaError(f'Expected {JOB_SCHEMA}')
        if job['mode'] == 'colliders':
            data = {'colliders': K.hash_colliders(bpy, job['names'])}
        elif job['mode'] == 'sequence':
            from physics_engine import mesh_cache

            data = mesh_cache.pin_binary(bpy, job['name'])
        else:
            data = bake_entry(bpy, job['entry'], job['fps'], root=job['root'], out=job['out'],
                              domains=job['domains'], rebake=job['rebake'], delta_root=job['delta_root'],
                              shot_id=job['shot_id'])
    except Exception as error:
        write_json_atomic(result_path, {'ok': False, 'code': getattr(error, 'code', type(error).__name__),
                                        'message': str(error)})
        raise
    write_json_atomic(result_path, {'ok': True, 'data': data})


# ---- host ------------------------------------------------------------------------
def _run_job(job, *, blend, log_path, executable, timeout_s, runner):
    if runner is None:
        from blender_runtime import run_managed as runner
    if blend is not None:
        blend = Path(blend)
        if not blend.is_file() or blend.suffix.lower() != '.blend':
            raise SchemaError(f'Not a .blend file: {blend}')
    with tempfile.TemporaryDirectory(prefix='vfx-bake-') as folder:
        job_path, result_path = Path(folder) / 'job.json', Path(folder) / 'result.json'
        write_json_atomic(job_path, job)
        failure = None
        try:
            runner(Path(__file__), [job_path, result_path], blend_file=blend, log_path=log_path,
                   project_dir=log_path.parent, executable=executable, timeout_s=timeout_s)
        except Exception as error:                  # prefer the worker's own account of what went wrong
            failure = error
        result = read_json_strict(result_path) if result_path.is_file() else None
    if result is not None and not result['ok']:
        raise BakeError(f'{result["message"]} (log: {log_path})', result['code']) from failure
    if failure is not None:
        raise failure
    if result is None:
        raise BakeError(f'Blender exited without a bake result; see {log_path}')
    return result['data']


def run_bake(entry: dict, fps, *, root=None, out=None, blend=None, domains=None, rebake=False,
             delta_root=None, shot_id=None, executable=None, timeout_s: float = 6 * 3600.0, runner=None) -> dict:
    """Bake a placed effect in a managed Blender and return the ``caches`` to record on its brief."""
    root = Path(root or studio_root()).resolve()
    entry = scene_effect(entry)
    graph = compile_scene_effect(entry, fps)
    domains = dict(domains or {})
    if not _simulated(graph):
        return {'brief_id': graph['brief_id'], 'graph_sha256': graph.sha256, 'caches': {}, 'layers': []}
    check_request(graph, domains=domains, blend=blend)
    delta_target(graph, root=root, delta_root=delta_root, shot_id=shot_id)
    out = resolve_out(root, out, graph)
    out.mkdir(parents=True, exist_ok=True)
    job = {'schema': JOB_SCHEMA, 'mode': 'bake', 'entry': entry, 'fps': fps, 'root': str(root), 'out': str(out),
           'domains': domains, 'rebake': bool(rebake), 'delta_root': None if delta_root is None else str(delta_root),
           'shot_id': None if shot_id is None else str(shot_id)}
    return _run_job(job, blend=blend, log_path=out / 'bake.log', executable=executable, timeout_s=timeout_s,
                    runner=runner)


def collider_hashes(names, *, blend, root=None, executable=None, runner=None) -> dict:
    """``{name: sha256}`` of objects in a ``.blend``, for a recipe's ``anchors.colliders``."""
    names = sorted(set(names))
    if not names:
        raise SchemaError('Name at least one object')
    log = Path(root or studio_root()).resolve() / 'vfx_caches' / 'colliders.log'
    log.parent.mkdir(parents=True, exist_ok=True)
    job = {'schema': JOB_SCHEMA, 'mode': 'colliders', 'names': names}
    return _run_job(job, blend=blend, log_path=log, executable=executable, timeout_s=1800.0, runner=runner)


def pin_sequence(name, *, root=None, executable=None, runner=None) -> dict:
    """Give a registered mesh sequence its binary, hash-pinned playback copy in managed Blender."""
    from physics_engine import mesh_cache

    mesh_cache.get(name)                                   # refuse an unknown sequence before starting Blender
    log = Path(root or studio_root()).resolve() / 'vfx_caches' / 'sequence.log'
    log.parent.mkdir(parents=True, exist_ok=True)
    return _run_job({'schema': JOB_SCHEMA, 'mode': 'sequence', 'name': name}, blend=None, log_path=log,
                    executable=executable, timeout_s=1800.0, runner=runner)


def parse_domains(values) -> dict:
    out = {}
    for value in values or []:
        node, sep, name = str(value).partition('=')
        if not sep or not node or not name or node in out:
            raise SchemaError(f'--domain is <layer node id>=<object name>, once per layer: {value!r}')
        out[node] = name
    return out


if __name__ == '__main__':
    arguments = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else sys.argv[1:]
    if len(arguments) != 2:
        raise SystemExit('usage: vfx_bake.py -- <job.json> <result.json>')
    _worker(*arguments)
