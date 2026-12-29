"""Retired legacy voice-prep script (narrate.tidy was retired in P11).

Use ``python3 production_studio.py audio align`` (offline ``audio_tools/word_alignment.py``)
so exact silence spans and performed audio timing are preserved intact.
"""
import sys

if __name__ == "__main__":
    raise SystemExit(
        "bounce/tools/vo_prep.py is retired (narrate.tidy removed in P11). "
        "Use `audio_tools.word_alignment` via `production_studio.py audio align` to preserve silence spans."
    )
