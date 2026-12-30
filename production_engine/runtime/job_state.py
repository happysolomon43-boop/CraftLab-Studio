"""Epoch claims for a bundle run: the newest session owns the run, everyone older is fenced out.

The claim lives beside the published packages (so a Drive-backed run sees it from any host).
``epochs/e<N>.json`` names the session that last claimed epoch ``N``. A writer is fenced when a higher
epoch exists, or when another session has since claimed its own epoch (a zombie with the same ``--epoch``).
"""
from __future__ import annotations

import re
from pathlib import Path

from studio_core.io import GateFailureError, read_json_strict, write_json_atomic

EPOCH_SCHEMA = "studio-epoch/v1"
_NAME = re.compile(r"^e(\d+)\.json$")


def highest_epoch(run_root: Path | str) -> int:
    folder = Path(run_root) / "epochs"
    if not folder.is_dir():
        return 0
    return max((int(m[1]) for p in folder.iterdir() if (m := _NAME.match(p.name))), default=0)


def claim_epoch(run_root: Path | str, epoch: int, session: str) -> None:
    top = highest_epoch(run_root)
    if top > epoch:
        raise GateFailureError(f"epoch {epoch} is older than the run's epoch {top}", code="ERR_FENCED")
    write_json_atomic(Path(run_root) / "epochs" / f"e{epoch}.json",
                      {"schema": EPOCH_SCHEMA, "epoch": epoch, "session": session}, sort_keys=True)


def check_fence(run_root: Path | str, epoch: int, session: str) -> None:
    """Call immediately before every publish."""
    top = highest_epoch(run_root)
    if top > epoch:
        raise GateFailureError(f"fenced: epoch {top} has taken over from {epoch}", code="ERR_FENCED")
    claim = Path(run_root) / "epochs" / f"e{epoch}.json"
    if claim.is_file() and read_json_strict(claim).get("session") != session:
        raise GateFailureError(f"fenced: another session claimed epoch {epoch}", code="ERR_FENCED")
