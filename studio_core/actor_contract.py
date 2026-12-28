"""``actor-control/v1`` and the single ``face_mode`` gate.

A face is either real geometry (``anatomical_3d``), the layered 2D decal system
(``planar_2d``), a 3D head with drawn features (``hybrid_2d_3d``) or nothing.
The planar engine in ``character_engine`` serves ``planar_2d`` only. Records
written before this contract carry no ``face_mode``; they are planar unless they
carry a 3D face rig.
"""
from __future__ import annotations

from dataclasses import dataclass

from .io import SchemaError

SCHEMA = 'actor-control/v1'
FACE_MODES = ('anatomical_3d', 'planar_2d', 'hybrid_2d_3d', 'none')
# Keys that put a flat drawn face on a head.
PLANAR_KEYS = ('face_design', 'face_decal', 'face_textures', 'portrait')


def validate_face_mode(mode):
    if mode not in FACE_MODES:
        raise SchemaError(f'face_mode is one of {", ".join(FACE_MODES)}; got {mode!r}')
    return mode


def face_mode_of(record):
    """The declared mode, else what the record's own contents imply."""
    record = record or {}
    if not isinstance(record, dict):
        raise SchemaError('An actor record must be an object')
    if record.get('face_mode') is not None:
        return validate_face_mode(record['face_mode'])
    return 'anatomical_3d' if record.get('face_rig') else 'planar_2d'


def check_face_record(record):
    """Validate the mode and refuse flat stickers on an anatomical or absent face."""
    mode = face_mode_of(record)
    stickers = sorted(k for k in PLANAR_KEYS if (record or {}).get(k) is not None)
    atelier = (record or {}).get('atelier')
    if isinstance(atelier, dict) and atelier.get('portrait') is not None:
        stickers.append('atelier.portrait')
    if mode in ('anatomical_3d', 'none') and stickers:
        raise SchemaError(f'face_mode {mode} forbids planar face artwork: {", ".join(stickers)}')
    return mode


def require_planar_face(record, caller):
    """Fail closed before any planar face is composed for this actor."""
    mode = check_face_record(record)
    if mode != 'planar_2d':
        raise SchemaError(f'{caller} serves face_mode planar_2d only; this actor is {mode}')


@dataclass(frozen=True)
class ActorControlContract:
    actor_id: str
    face_mode: str
    subject_id: str | None = None
    schema: str = SCHEMA

    def require_planar(self, caller):
        require_planar_face({'face_mode': self.face_mode}, caller)

    def to_dict(self):
        out = {'schema': self.schema, 'actor_id': self.actor_id, 'face_mode': self.face_mode}
        return out if self.subject_id is None else {**out, 'subject_id': self.subject_id}


def actor_control(doc):
    """Strictly read an ``actor-control/v1`` record."""
    if not isinstance(doc, dict) or doc.get('schema') != SCHEMA:
        raise SchemaError(f'Expected schema {SCHEMA}')
    unknown = set(doc) - {'schema', 'actor_id', 'face_mode', 'subject_id'}
    if unknown or not isinstance(doc.get('actor_id'), str) or not doc['actor_id'].strip() or 'face_mode' not in doc:
        raise SchemaError('actor-control/v1 needs actor_id and face_mode, with no unknown fields')
    subject = doc.get('subject_id')
    if subject is not None and not (isinstance(subject, str) and subject.strip()):
        raise SchemaError('subject_id must be a non-empty string')
    return ActorControlContract(doc['actor_id'], validate_face_mode(doc['face_mode']), subject)
