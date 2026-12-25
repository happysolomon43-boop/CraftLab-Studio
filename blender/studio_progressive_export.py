"""Diagnostic native collection export for a verified construction candidate.

Uses the same native implementation as the production construction worker.
It creates candidate artifacts only: no registry commit, controller event,
acceptance receipt or film release. The controller remains the sole authority
for production publication. No static GLB fallback is performed.
"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from production_engine import kernel as K
from reference_engine.common import digest
from visual_asset_engine.construction import service, publication as P


def validate_job(job):
    K.fields(job, ('operation', 'source', 'snapshot', 'expected', 'reopened',
                   'output', 'kind', 'coordinates', 'clock'), ('head',),
             label='native export diagnostic')
    K.need(job['operation'] == 'publication' and job['kind'] in P.KINDS,
           'Only native collection publication diagnostics are supported')
    paths = {}
    for name in ('source', 'snapshot', 'expected', 'reopened', 'output'):
        value = job[name]
        K.need(isinstance(value, str) and Path(value).is_absolute(),
               'Explicit absolute diagnostic path required: ' + name)
        path = Path(value)
        K.need(path == path.resolve(strict=True), 'Noncanonical or linked diagnostic path: ' + name)
        paths[name] = path
    candidate = paths['source'].parent
    for name, relative in (('source', 'model.blend'), ('expected', 'native_receipt.json'),
                           ('reopened', 'reopened.json')):
        K.need(paths[name] == K.safe_file(candidate, relative),
               'Diagnostic inputs must belong to one construction candidate')
    K.need(paths['snapshot'] == candidate / 'inputs' and paths['snapshot'].is_dir(),
           'Construction input snapshot required')
    out = paths['output']
    K.need(out.is_dir() and not any(out.iterdir()) and
           not out.is_relative_to(candidate) and not candidate.is_relative_to(out),
           'Fresh isolated diagnostic output directory required')
    manifest_path = K.safe_file(candidate, 'manifest.json')
    m = K.read(manifest_path)
    K.need(m.get('schema') == service.BUNDLE and m.get('stage') == 'final' and
           m.get('status') == 'construction_candidate' and m.get('production_accepted') is False,
           'A successful final construction candidate is required')
    K.need(service.scan(candidate) == m['files'] and
           service.scan(paths['snapshot'], exclude=()) == m['snapshot_files'],
           'Construction candidate or snapshot bytes changed')
    K.need(m['coordinates_to_studs'] == job['coordinates'] and m['clock'] == job['clock'],
           'Diagnostic coordinate or clock contract differs from construction')
    K.need((job['kind'] == 'articulated_rig') == (job.get('head') is not None),
           'Native actor requires its explicit head landmark')
    return candidate, out, digest(manifest_path), m


def run(job):
    import bpy
    from blender_runtime import require_version
    from visual_asset_engine.construction.native_publication import create
    K.need(bpy.app.background, 'Native export diagnostic requires background Blender')
    require_version(bpy.app.version)
    candidate, out, manifest_sha, manifest = validate_job(job)
    create(job)
    receipt = K.read(K.safe_file(out, 'native_receipt.json'))
    surfaces = K.read(K.safe_file(out, 'surfaces.json'))
    P.verify_receipt(receipt, surfaces, digest(K.safe_file(out, 'model.blend')))
    K.need(receipt['source_sha256'] == manifest['files']['model.blend'] and
           receipt['kind'] == job['kind'] and receipt['coordinates'] == job['coordinates'] and
           receipt['timing'] == P.clock_info(job['clock'], receipt['timing']['animated']),
           'Diagnostic receipt differs from its construction source')
    K.need(digest(candidate / 'manifest.json') == manifest_sha and
           service.scan(candidate) == manifest['files'], 'Construction source changed during export')
    return receipt


def main(argv=None):
    args = sys.argv[sys.argv.index('--') + 1:] if argv is None else argv
    K.need(len(args) == 1, 'Supply exactly one native publication diagnostic request JSON')
    run(K.read(args[0]))


if __name__ == '__main__':
    main()
