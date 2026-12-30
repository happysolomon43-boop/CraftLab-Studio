"""Every threshold ``Studio-RSI`` judges by, pinned in ``governance.lock``.

Editing a number here without deliberately rewriting the lock raises ``ERR_GOVERNANCE_DRIFT``,
so a trial can never be passed by moving its own bar. The lock also carries the owner's public
key; while it is null nothing can be promoted.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from studio_core.io import IntegrityError, canonical_sha256, read_json_strict, sha256_file, write_json_atomic

SCHEMA = "studio-governance/v1"
LOCK_PATH = Path(__file__).resolve().with_name("governance.lock")
_MEM_DIR = Path(__file__).resolve().parent
GOVERNED_SOURCES = (
    "champions.py",
    "ed25519.py",
    "governance.py",
    "ledger.py",
    "trials.py",
    "variety.py",
)

# Sequential e-value test: under "no better than the champion" e is a supermartingale, so
# P(e ever reaches E_TARGET) <= 1 / E_TARGET (Ville).
E_TARGET = 20.0
E_WIN = 1.5
E_LOSS = 0.5
UNITS_MIN = 8
UNITS_MAX = 40
CATCH_BLOCK = 8                 # one damaged catch item in every block of this many
RECURRENCE_EPISODES = 3
# Hard unit locks: one miss on one unit rejects the challenger.
MAX_CLIPPED_FRAC = 0.005
FACE_VISIBILITY_SLACK = 0.05
MIN_OVERLAY_CONTRAST = 4.5
MAX_CONTACT_GAP_MM = 2.0
LUFS_TARGET = -14.0
LUFS_TOLERANCE = 0.5
MAX_TRUE_PEAK_DBTP = -1.0
MAX_RENDER_RATIO = 1.15
MAX_VRAM_GB = 13.5
# Bias guards.
LUMA_SHIFT_LIMIT = 0.02
AUDIO_MATCH_LU = 0.1
# Frozen v0 variety reel.
REEL_MIN_SETUPS = 24
DIVERSITY_FLOOR = 0.90
MOOD_SEPARATION_FLOOR = 0.85
SHOW_SEPARATION_FLOOR = 0.85

_NAMES = (
    "E_TARGET", "E_WIN", "E_LOSS", "UNITS_MIN", "UNITS_MAX", "CATCH_BLOCK", "RECURRENCE_EPISODES",
    "MAX_CLIPPED_FRAC", "FACE_VISIBILITY_SLACK", "MIN_OVERLAY_CONTRAST", "MAX_CONTACT_GAP_MM",
    "LUFS_TARGET", "LUFS_TOLERANCE", "MAX_TRUE_PEAK_DBTP", "MAX_RENDER_RATIO", "MAX_VRAM_GB",
    "LUMA_SHIFT_LIMIT", "AUDIO_MATCH_LU", "REEL_MIN_SETUPS", "DIVERSITY_FLOOR",
    "MOOD_SEPARATION_FLOOR", "SHOW_SEPARATION_FLOOR",
)


class GovernanceError(IntegrityError):
    default_code = "ERR_GOVERNANCE_DRIFT"


def thresholds() -> dict[str, Any]:
    return {name: globals()[name] for name in _NAMES}


def sources_sha256(base_dir: Path | str | None = None) -> dict[str, str]:
    """SHA-256 of every governed Studio-RSI source file so logic edits cannot bypass the lock."""
    root = Path(base_dir or _MEM_DIR)
    out: dict[str, str] = {}
    for name in GOVERNED_SOURCES:
        fp = root / name
        if not fp.is_file():
            raise GovernanceError(f"governed source file is missing: {name}")
        out[name] = sha256_file(fp)
    return out


def verify_lock(path: Path | str | None = None, *, source_dir: Path | str | None = None) -> dict[str, Any]:
    path = Path(path or LOCK_PATH)
    if not path.is_file():
        raise GovernanceError("governance.lock is missing")
    lock = read_json_strict(path)
    expected_keys = {"schema", "thresholds_sha256", "sources_sha256", "owner_public_key"}
    if not isinstance(lock, dict) or set(lock) != expected_keys or lock["schema"] != SCHEMA:
        raise GovernanceError(f"governance.lock is not a {SCHEMA} document")
    if lock["thresholds_sha256"] != canonical_sha256(thresholds()):
        raise GovernanceError("trial thresholds differ from governance.lock")
    actual_sources = sources_sha256(source_dir)
    if lock["sources_sha256"] != actual_sources:
        changed = sorted(
            name for name in GOVERNED_SOURCES
            if lock["sources_sha256"].get(name) != actual_sources.get(name)
        )
        raise GovernanceError(
            f"governed source files differ from governance.lock: {', '.join(changed)}",
            details={"changed": changed},
        )
    return lock


def write_lock(path: Path | str | None = None, *, owner_public_key: str | None = None,
               source_dir: Path | str | None = None) -> None:
    write_json_atomic(Path(path or LOCK_PATH), {
        "schema": SCHEMA,
        "thresholds_sha256": canonical_sha256(thresholds()),
        "sources_sha256": sources_sha256(source_dir),
        "owner_public_key": owner_public_key,
    }, sort_keys=True)
