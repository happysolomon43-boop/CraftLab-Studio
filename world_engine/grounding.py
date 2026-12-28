"""Root dressed props and actor travel in the set.

Turns a dressing result into thin cards cut from the real surfaces under them:
contact shadows and a ring of base grime around every prop that rests on
something, shoe prints and a worn lane along each actor path. The cards are W5
decals: a little proud of the surface, never casting shadows, never colliding,
and never touching the shared prop meshes.
"""
import math

import numpy as np

from .terrain_env import DECAL_OFFSET_M, conform_card

KINDS = ('contact', 'dirt', 'footprint', 'wear')
# Distinct lifts keep overlapping cards from fighting, all within 2.0 +/- 0.2 mm.
LIFT_M = {'contact': DECAL_OFFSET_M, 'dirt': DECAL_OFFSET_M - 0.00012,
          'footprint': DECAL_OFFSET_M + 0.00012, 'wear': DECAL_OFFSET_M - 0.00018}
MAX_CARDS = 60_000
FOOT_HALF_M = (0.06, 0.145)      # across, along
WEAR_HALF_M = (0.34, 0.6)
WEAR_STEP_M = 0.9
_REST_GAP_M = 0.007


def _support(bvh, x, y, z):
    """The upward face a base at ``(x, y, z)`` rests on, or None when it hangs or is mounted."""
    for _, index in bvh.hits((x, y, z + 0.005), (0.0, 0.0, -1.0), 0.005 + _REST_GAP_M):
        if bvh.normal[index][2] > 0.35:
            return int(index)
    return None


def _card(bvh, support, kind, centre, along_yaw, half):
    """One card of ``half`` (across, along) size cut from the surfaces around ``centre``."""
    centre = np.asarray(centre, float)
    c, s = math.cos(along_yaw), math.sin(along_yaw)
    u_axis, v_axis = np.array((s, -c, 0.0)), np.array((c, s, 0.0))
    tag = bvh.tags[support]
    up = max(float(bvh.normal[support][2]), 0.35)
    reach = math.hypot(*half)
    # Terrain rolls under a wide card; built floors are flat or have a known pitch.
    climb = reach if tag['layer'] == 'W0' else reach * math.sqrt(max(1 - up * up, 0.0)) / up
    height = 0.012 + climb
    span = np.array((reach, reach, height))
    near = bvh.query_box(centre - span, centre + span)
    near = near[bvh.normal[near, 2] > 0.35]
    if len(near):
        z = bvh.tri[near][:, :, 2]
        near = near[(z.min(1) <= centre[2] + height) & (z.max(1) >= centre[2] - height)]
    if not len(near):
        return None
    vertices, triangles, uvs, area = conform_card(bvh.tri[near], bvh.normal[near], centre, u_axis, v_axis,
                                                  half[0], half[1], LIFT_M[kind])
    if not triangles or area <= 0:
        return None
    return {'kind': kind, 'zone_id': tag['zone_id'], 'vertices': vertices, 'triangles': triangles, 'uvs': uvs}


def prop_cards(bvh, placement, contact_shadows=True, base_dirt=True):
    """``(grounded, cards)`` for one placement; only something resting on a face gets cards."""
    x, y, z = placement['pos_m']
    support = _support(bvh, x, y, z)
    if support is None:
        return False, []
    size_x, size_y, _ = placement['size_m']
    margin = min(max(0.25 * min(size_x, size_y) + 0.01, 0.015), 0.2)
    # ``along`` is the card's v axis, so the prop's +Y depth goes there.
    yaw = placement['yaw_rad'] + math.pi / 2
    cards = []
    for kind, wanted, grow in (('contact', contact_shadows, 1.0), ('dirt', base_dirt, 2.0)):
        if wanted:
            half = (size_x / 2 + margin * grow, size_y / 2 + margin * grow)
            card = _card(bvh, support, kind, (x, y, z), yaw, half)
            if card:
                cards.append(card)
    return True, cards


def print_cards(bvh, marks):
    cards = []
    for mark in marks:
        x, y, z = mark['pos_m']
        support = _support(bvh, x, y, z)
        if support is None:
            continue
        card = _card(bvh, support, 'footprint', (x, y, z), mark['yaw_rad'], FOOT_HALF_M)
        if card:
            cards.append(card)
    return cards


def wear_cards(bvh, paths):
    """Overlapping soft scuffs that follow where actors really walk."""
    cards = []
    for path in paths:
        points = [np.asarray(p, float) for p in path]
        carry = WEAR_STEP_M / 2
        for a, b in zip(points, points[1:]):
            length = float(np.linalg.norm(b - a))
            if length < 1e-9:
                continue
            step = carry
            while step < length:
                along = (b - a) / length
                p = a + along * step
                hit = bvh.surface_z_at(float(p[0]), float(p[1]), z_hint=float(p[2]))
                if hit:
                    x, y, z = hit['hit_pos_m']
                    support = _support(bvh, x, y, z)
                    card = support is not None and _card(bvh, support, 'wear', (x, y, z),
                                                         math.atan2(along[1], along[0]), WEAR_HALF_M)
                    if card:
                        cards.append(card)
                step += WEAR_STEP_M
            carry = step - length
    return cards


def footfall_cues(marks):
    """Where and in what order dust should puff, for the effects stage to read."""
    return [{'kind': 'footfall_dust', **{key: mark[key] for key in
             ('path', 'pos_m', 'yaw_rad', 'foot', 'distance_m', 'layer', 'zone_id')}} for mark in marks]
