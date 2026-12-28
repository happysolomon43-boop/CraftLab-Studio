"""Bind facial performance to the owner's reusable female Roblox base (the P05 body).

The base already carries the 52 ARKit blendshapes on both ``Face`` and ``Head``
and has no eye or jaw bones, so performance is shape keys plus the head joint.
Contract source: ``FEMALE_BASE_SPEC.md`` beside the base. Pure Python: the
output is a ``skeletal-action/v1`` that ``rig-register`` consumes unchanged.
"""
from __future__ import annotations

from . import facial

HEAD_BONE = 'head_joint'
FACE_OBJECTS = ('Face', 'Head')

ARKIT_SHAPES = tuple('''
browDownLeft browDownRight browInnerUp browOuterUpLeft browOuterUpRight
eyeBlinkLeft eyeLookDownLeft eyeLookInLeft eyeLookOutLeft eyeLookUpLeft eyeSquintLeft eyeWideLeft
eyeBlinkRight eyeLookDownRight eyeLookInRight eyeLookOutRight eyeLookUpRight eyeSquintRight eyeWideRight
jawForward jawLeft jawRight jawOpen
mouthClose mouthFunnel mouthPucker mouthLeft mouthRight mouthSmileLeft mouthSmileRight
mouthFrownLeft mouthFrownRight mouthDimpleLeft mouthDimpleRight mouthStretchLeft mouthStretchRight
mouthRollLower mouthRollUpper mouthShrugLower mouthShrugUpper mouthPressLeft mouthPressRight
mouthLowerDownLeft mouthLowerDownRight mouthUpperUpLeft mouthUpperUpRight
cheekPuff cheekSquintLeft cheekSquintRight noseSneerLeft noseSneerRight tongueOut
'''.split())


def perform_on_base(action, performance, *, turn_head=True):
    """Bake a ``face-performance/v1`` onto the base's ``Face`` and ``Head`` meshes.

    ``action`` is the base rig's ``skeletal-action/v1``. Controls the base cannot
    make (``tongue_tip``) are reported, not silently dropped.
    """
    curves = facial.perform(performance)
    skipped = facial.route(curves['controls'], ARKIT_SHAPES, strict=False)['skipped']
    head = HEAD_BONE if turn_head else None
    doc = facial.bake(action, curves, FACE_OBJECTS[0], ARKIT_SHAPES, strict=False, head_bone=head)
    before = len(action.get('shape_tracks', []))
    added = doc['shape_tracks'][before:]
    # Head carries its own copy of every shape; drive both or the lids and lips split apart.
    taken = {(row['object'], row['shape']) for row in doc['shape_tracks']}
    for name in FACE_OBJECTS[1:]:
        for row in list(added):
            if (name, row['shape']) in taken:
                raise ValueError('Facial shape conflicts with existing authored track')
            doc['shape_tracks'].append({'object': name, 'shape': row['shape'],
                                        'keys': [list(key) for key in row['keys']]})
    facial.validate_action(doc)
    return doc, {'skipped_controls': skipped, 'shape_tracks': len(added) * len(FACE_OBJECTS),
                 'frames': len(doc['frames']), 'review_required': True}
