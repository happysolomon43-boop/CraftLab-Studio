"""Blender worker: build, groom, audit and save one anatomical face.

Arguments after ``--``: JOB.json OUTPUT_DIR. Writes ``face.blend`` and
``face_report.json``; any failed audit exits non-zero and saves no blend.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bpy  # noqa: E402

from visual_asset_engine.modeling import character_craft as C  # noqa: E402
from visual_asset_engine.modeling.face_job import validate_job  # noqa: E402


def main():
    job_path, out = sys.argv[sys.argv.index('--') + 1:]
    job = validate_job(json.loads(Path(job_path).read_text(encoding='utf-8')))
    out = Path(out)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    face = C.build_face(job['face'])

    anatomy = C.verify_face_anatomy(face.skin, face.eye_objects(), face.oral_objects(), face.rig)
    failures = list(anatomy.failures)
    moved = C.verify_facs_controls(face)

    scalps = {}

    def scalp(region):
        if region not in scalps:
            scalps[region] = C.build_scalp(face, region)
        return scalps[region]

    for spec in job['grooms']:
        groom = C.build_curves_groom(scalp(spec['region']), spec, head=face.head)
        failures += C.verify_groom_binding(scalp(spec['region']), groom, face.rig).failures
    for builder, rows in ((C.build_bezier_locks, job['locks']), (C.build_hair_cards, job['cards'])):
        if not rows:
            continue
        for ob in builder(scalp('scalp'), rows):
            if any(m.type == 'SURFACE_DEFORM' for m in ob.modifiers):
                failures += C.verify_groom_binding(scalp('scalp'), ob, face.rig).failures

    report = {'schema': 'face-build-report/v1', 'passed': not failures, 'failures': failures,
              'facs_movement_mm': moved, 'review_required': True}
    if not failures:
        report['constraints_removed'] = C.prepare_for_publication(face)
        bpy.ops.file.pack_all()
        bpy.ops.wm.save_as_mainfile(filepath=str(out / 'face.blend'))
    (out / 'face_report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    if failures:
        raise SystemExit('face audit failed; see face_report.json')


main()
