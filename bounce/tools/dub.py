"""Retired legacy dub script (narrate.tidy was retired in P11).

Prepare translated voice stems with explicit BCP-47 ``--lang`` via ``audio_tools.make_voice``
and align with ``audio_tools.word_alignment``.
"""
import sys

if __name__ == "__main__":
    raise SystemExit(
        "bounce/tools/dub.py is retired (narrate.tidy removed in P11). "
        "Use `audio_tools.make_voice --lang <BCP-47>` and `audio_tools.word_alignment`."
    )
