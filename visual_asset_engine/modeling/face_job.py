"""The ``face-build/v1`` job that production tools hand to the face and hair builder. Pure Python."""
from __future__ import annotations

from visual_asset_engine.modeling import character_craft as C
from visual_asset_engine.modeling import groom_geometry as G

SCHEMA = 'face-build/v1'
FIELDS = ('schema', 'face', 'grooms', 'locks', 'cards')
MAX_GROOMS = 6


def validate_job(job):
    """Fail before Blender starts; returns the job with every default filled in."""
    if not isinstance(job, dict) or job.get('schema') != SCHEMA:
        raise ValueError(f'Expected schema {SCHEMA}')
    unknown = sorted(set(job) - set(FIELDS))
    if unknown:
        raise ValueError('unknown face-build field(s): ' + ', '.join(unknown))
    grooms = job.get('grooms', [])
    if not isinstance(grooms, list) or len(grooms) > MAX_GROOMS:
        raise ValueError(f'grooms is a list of at most {MAX_GROOMS}')
    grooms = [G.validate_groom_spec(row) for row in grooms]
    if any(row['kind'] != 'curves' for row in grooms):
        raise ValueError('grooms are kind curves; sculpted locks and cards go in "locks" and "cards"')
    ids = [row['groom_id'] for row in grooms]
    if len(set(ids)) != len(ids):
        raise ValueError('groom_id values must be unique')
    locks, cards = job.get('locks', []), job.get('cards', [])
    if locks:
        C._rows(locks, {'width_m', 'thickness_m'})
    if cards:
        C._rows(cards, {'width_m'})
    names = [row['name'] for row in [*locks, *cards]]
    if len(set(names) | set(ids)) != len(names) + len(ids):
        raise ValueError('lock, card and groom names must be unique')
    return {'schema': SCHEMA, 'face': C.validate_face_spec(job.get('face') or {}), 'grooms': grooms,
            'locks': list(locks), 'cards': list(cards)}
