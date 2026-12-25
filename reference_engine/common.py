"""Legacy façade delegating pure helpers to Layer-0 studio_core.

Kept temporarily until P02/P03 migrate remaining leaf importers.
"""
import sys
from pathlib import Path

from studio_core.io import (
    ffprobe_json,
    read_json_strict,
    run_checked,
    sha256_file,
    studio_root,
    write_json_atomic,
)
from studio_core.types import finite, ident

ROOT = studio_root()
REA = ROOT / 'vendor' / 'rea-video'
B = ROOT / 'bounce'
CLIPS = B / 'clips'
FPS = 30  # Removed in P02; prefer production_engine.time_contracts / RationalFPS.


def add_rea():
    if str(REA) not in sys.path:
        sys.path.insert(0, str(REA))


def read(path):
    return read_json_strict(path)


def write(path, value):
    write_json_atomic(path, value)


def digest(path):
    return sha256_file(path)


def identifier(value):
    return ident(value)


def project(name):
    return CLIPS / identifier(name)


def run(cmd, **kw):
    return run_checked(cmd, **kw)


def probe(path):
    return ffprobe_json(path)
