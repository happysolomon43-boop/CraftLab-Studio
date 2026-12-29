"""Hardened narration synthesis: explicit BCP-47 lang, SHA-256 pinned Kokoro, zero silent fallback, and ElevenLabs caps/consent.

    python -m audio_tools.make_voice <clip_dir> --lang en-US --provider kokoro --voice am_puck
    python -m audio_tools.make_voice --list [provider]

Providers:
    edge        Microsoft online voices (requires allow_external=True / network opt-in)
    kokoro      Local offline Kokoro-82M ONNX (SHA-256 verified weights)
    elevenlabs  Paid API (requires allow_external=True, consent_ref, idempotency_key, spend_cap)

No silent provider fallback: failures propagate directly to the caller.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import urllib.error
import urllib.request
from typing import Any

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
import settings  # noqa: E402
from studio_core.io import IntegrityError, read_json_strict, sha256_file, write_json_atomic  # noqa: E402

DEFAULT_VOICE = {
    "edge": "en-US-AndrewNeural",
    "kokoro": "am_puck",
    "elevenlabs": "TX3LPaxmHKxFdv7VOQHJ",
}
SOME_VOICES = {
    "edge": [
        "en-US-AndrewNeural (young man, default)",
        "en-US-BrianNeural (relaxed man)",
        "en-US-ChristopherNeural (deep man)",
        "en-US-EricNeural (bright man)",
        "en-US-AvaNeural (young woman)",
        "en-US-JennyNeural (friendly woman)",
        "en-US-AnaNeural (kid girl)",
        "en-GB-RyanNeural (British man)",
        "...all of them: python -m edge_tts --list-voices",
    ],
    "kokoro": [
        "am_puck (young man, default)",
        "am_michael (man)",
        "am_adam (deep man)",
        "am_echo (man)",
        "af_heart (woman)",
        "af_bella (woman)",
        "af_nicole (soft woman)",
        "bm_george (British man)",
    ],
    "elevenlabs": [
        "TX3LPaxmHKxFdv7VOQHJ (Liam, default)",
        "pNInz6obpgDQGcFmaJgB (Adam)",
        "ErXwobaYiN019PkySvjV (Antoni)",
        "...or paste any voice id from elevenlabs.io/app/voice-library",
    ],
}
KOKORO_DIR = os.path.join(os.path.expanduser("~"), ".cache", "kokoro")
KOKORO_FILES = {
    "kokoro-v1.0.onnx": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx",
    "voices-v1.0.bin": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin",
}
KOKORO_SHA256 = {
    "kokoro-v1.0.onnx": "beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a",
    "voices-v1.0.bin": "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
}
_BCP47_RE = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z]{4})?(?:-(?:[A-Za-z]{2}|[0-9]{3}))?(?:-[A-Za-z0-9]{5,8})*$")


def validate_bcp47_lang(lang: str | None) -> str:
    """Require an explicit valid BCP-47 language tag (no silent 'en-us' default)."""
    if not isinstance(lang, str) or not lang.strip() or not _BCP47_RE.fullmatch(lang.strip()):
        raise ValueError(f"Explicit valid BCP-47 lang tag required (e.g. 'en-US', 'en-GB', 'es-ES'), got {lang!r}")
    return lang.strip()


def _verify_file_sha256(path: Path | str, expected_hex: str, *, unlink_on_mismatch: bool = False) -> str:
    p = Path(path)
    actual = sha256_file(p)
    if actual.lower() != expected_hex.lower():
        if unlink_on_mismatch and p.exists():
            p.unlink(missing_ok=True)
        raise IntegrityError(
            f"SHA-256 mismatch for {p.name}: expected {expected_hex}, got {actual}",
            details={"file": p.name, "expected": expected_hex, "actual": actual},
        )
    return actual


def verify_kokoro_files(kokoro_dir: Path | str | None = None) -> dict[str, str]:
    """Fail closed unless all pinned Kokoro model files exist and match KOKORO_SHA256."""
    base = Path(kokoro_dir or KOKORO_DIR)
    digests: dict[str, str] = {}
    for name, expected in KOKORO_SHA256.items():
        dst = base / name
        if not dst.is_file():
            raise FileNotFoundError(f"Missing Kokoro asset: {dst}")
        digests[name] = _verify_file_sha256(dst, expected, unlink_on_mismatch=False)
    return digests


def kokoro_ready(kokoro_dir: Path | str | None = None) -> bool:
    try:
        verify_kokoro_files(kokoro_dir)
        return True
    except (OSError, IntegrityError):
        return False


def kokoro_download(
    kokoro_dir: Path | str | None = None,
    *,
    downloader: Any = None,
    expected_hashes: dict[str, str] | None = None,
) -> dict[str, str]:
    """Download pinned Kokoro weights to ``.part``, verify SHA-256, unlink ``.part`` and fail closed on mismatch."""
    base = Path(kokoro_dir or KOKORO_DIR)
    base.mkdir(parents=True, exist_ok=True)
    hashes = expected_hashes or KOKORO_SHA256
    fetch = downloader or urllib.request.urlretrieve
    verified: dict[str, str] = {}
    for name, url in KOKORO_FILES.items():
        expected = hashes[name]
        dst = base / name
        if dst.is_file():
            verified[name] = _verify_file_sha256(dst, expected, unlink_on_mismatch=False)
            continue
        part = base / (name + ".part")
        try:
            fetch(url, str(part))
            verified[name] = _verify_file_sha256(part, expected, unlink_on_mismatch=True)
            os.replace(part, dst)
        except Exception:
            if part.exists():
                part.unlink(missing_ok=True)
            raise
    return verified


def edge(
    text: str,
    voice: str,
    speed: float,
    out_dir: str,
    *,
    lang: str | None = None,
    vocal_register: str | None = None,
    allow_external: bool = True,
) -> str:
    if not allow_external:
        raise ValueError("edge TTS requires allow_external=True")
    if lang is not None:
        validate_bcp47_lang(lang)
    import edge_tts

    rate = "%+d%%" % round((speed - 1.0) * 100)
    kwargs: dict[str, Any] = {"rate": rate}
    if vocal_register is not None:
        from . import expression

        pp = expression.provider_params(vocal_register, "edge")
        if pp.get("pitch"):
            kwargs["pitch"] = pp["pitch"]
        if pp.get("rate") and abs(speed - 1.0) < 1e-3:
            kwargs["rate"] = pp["rate"]
    path = os.path.join(out_dir, "vo_raw.mp3")
    asyncio.run(edge_tts.Communicate(text, voice, **kwargs).save(path))
    if os.path.getsize(path) < 2000:
        raise RuntimeError("Microsoft sent back an empty voice file")
    return path


def kokoro(text: str, voice: str, speed: float, out_dir: str, *, lang: str | None = None, kokoro_dir: Path | str | None = None) -> str:
    lang_tag = validate_bcp47_lang(lang)
    import numpy as np
    import soundfile as sf
    from kokoro_onnx import Kokoro

    base = Path(kokoro_dir or KOKORO_DIR)
    kokoro_download(base)
    tts = Kokoro(str(base / "kokoro-v1.0.onnx"), str(base / "voices-v1.0.bin"))
    samples, sr = tts.create(text, voice=voice, speed=float(speed), lang=lang_tag.lower())
    path = os.path.join(out_dir, "vo_raw.wav")
    sf.write(path, np.asarray(samples, dtype=np.float32), sr)
    return path


def _idempotency_ledger_path(out_dir: str) -> Path:
    return Path(out_dir) / ".elevenlabs_idempotency.json"


def elevenlabs(
    text: str,
    voice: str,
    speed: float,
    out_dir: str,
    *,
    lang: str | None = None,
    vocal_register: str | None = None,
    idempotency_key: str | None = None,
    spend_cap: int | None = None,
    consent_ref: str | None = None,
    allow_external: bool = False,
) -> str:
    if not allow_external:
        raise ValueError("ElevenLabs synthesis requires explicit allow_external=True")
    if lang is not None:
        validate_bcp47_lang(lang)
    if not isinstance(consent_ref, str) or not consent_ref.strip():
        raise ValueError("ElevenLabs synthesis requires non-empty consent_ref")
    if not isinstance(idempotency_key, str) or not idempotency_key.strip():
        raise ValueError("ElevenLabs synthesis requires non-empty idempotency_key")
    if type(spend_cap) is not int or spend_cap <= 0:
        raise ValueError("ElevenLabs synthesis requires a positive integer spend_cap (max characters)")
    if len(text) > spend_cap:
        raise ValueError(f"ElevenLabs text length ({len(text)}) exceeds spend_cap ({spend_cap})")

    key = settings.key("ELEVENLABS_API_KEY")
    if not key:
        raise RuntimeError("no ELEVENLABS_API_KEY in keys.env")

    ledger_path = _idempotency_ledger_path(out_dir)
    ledger = read_json_strict(ledger_path) if ledger_path.is_file() else {}
    req_hash = hashlib.sha256(f"{voice}:{speed}:{vocal_register or ''}:{text}".encode("utf-8")).hexdigest()
    path = os.path.join(out_dir, "vo_raw.mp3")
    if idempotency_key in ledger:
        prev = ledger[idempotency_key]
        if prev.get("request_sha256") != req_hash:
            raise ValueError(f"Idempotency key {idempotency_key!r} reused with different request payload")
        if os.path.isfile(path) and sha256_file(path) == prev.get("output_sha256"):
            return path

    vs: dict[str, Any] = dict(
        stability=0.45,
        similarity_boost=0.8,
        speed=max(0.7, min(1.2, speed)),
    )
    if vocal_register is not None:
        from . import expression

        vs.update(expression.provider_params(vocal_register, "elevenlabs"))

    req = urllib.request.Request(
        "https://api.elevenlabs.io/v1/text-to-speech/%s" % voice,
        data=json.dumps(
            dict(
                text=text,
                model_id="eleven_multilingual_v2",
                voice_settings=vs,
            )
        ).encode(),
        headers={
            "xi-api-key": key,
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
            "Idempotency-Key": idempotency_key.strip(),
        },
    )
    try:
        data = urllib.request.urlopen(req, timeout=300).read()
    except urllib.error.HTTPError as e:
        raise RuntimeError("ElevenLabs said no (HTTP %d): %s" % (e.code, e.read()[:300].decode("utf8", "replace")))
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    tmp_path = Path(path + ".tmp")
    tmp_path.write_bytes(data)
    os.replace(tmp_path, path)
    ledger[idempotency_key] = {
        "request_sha256": req_hash,
        "output_sha256": sha256_file(path),
        "consent_ref": consent_ref.strip(),
        "chars": len(text),
        "spend_cap": spend_cap,
    }
    write_json_atomic(ledger_path, ledger, sort_keys=True)
    return path


PROVIDERS = dict(edge=edge, kokoro=kokoro, elevenlabs=elevenlabs)


def make(
    clip: str,
    provider: str | None = None,
    voice: str | None = None,
    speed: float | None = None,
    *,
    lang: str | None = None,
    vocal_register: str | None = None,
    idempotency_key: str | None = None,
    spend_cap: int | None = None,
    consent_ref: str | None = None,
    allow_external: bool = False,
) -> str:
    """Synthesize narration strictly with the requested provider — zero silent provider fallback."""
    lang_tag = validate_bcp47_lang(lang)
    cfg = settings.load()["voice"]
    provider = provider or cfg.get("provider", "kokoro")
    if provider not in PROVIDERS:
        raise ValueError(f"Unknown voice provider: {provider!r}")
    speed = float(speed or cfg.get("speed", 1.1))
    with open(os.path.join(clip, "script.txt"), encoding="utf8") as fh:
        text = fh.read().strip()
    if not text:
        raise ValueError("script.txt is empty")
    out_dir = os.path.join(clip, "audio")
    os.makedirs(out_dir, exist_ok=True)
    for old in ("vo_raw.mp3", "vo_raw.wav"):
        old_path = os.path.join(out_dir, old)
        if os.path.exists(old_path):
            os.remove(old_path)
    v = (voice or cfg.get(provider + "_voice") or DEFAULT_VOICE[provider]).split(" ")[0]
    if provider == "kokoro":
        path = kokoro(text, v, speed, out_dir, lang=lang_tag)
    elif provider == "elevenlabs":
        path = elevenlabs(
            text,
            v,
            speed,
            out_dir,
            lang=lang_tag,
            vocal_register=vocal_register,
            idempotency_key=idempotency_key,
            spend_cap=spend_cap,
            consent_ref=consent_ref,
            allow_external=allow_external,
        )
    else:
        path = edge(text, v, speed, out_dir, lang=lang_tag, vocal_register=vocal_register, allow_external=allow_external)
    return path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("clip", nargs="?")
    ap.add_argument("--provider", choices=list(PROVIDERS))
    ap.add_argument("--voice")
    ap.add_argument("--speed", type=float)
    ap.add_argument("--lang", help="Explicit BCP-47 language tag (e.g. en-US, es-ES)")
    ap.add_argument("--idempotency-key")
    ap.add_argument("--spend-cap", type=int)
    ap.add_argument("--consent-ref")
    ap.add_argument("--allow-external", action="store_true")
    ap.add_argument("--list", nargs="?", const="all")
    a = ap.parse_args(argv)
    if a.list:
        for p, vs in SOME_VOICES.items():
            if a.list in ("all", p):
                print(p + ":")
                for v in vs:
                    print("   " + v)
        return 0
    if not a.clip:
        ap.error("give the clip folder, e.g. bounce/clips/my_video")
    path = make(
        a.clip,
        a.provider,
        a.voice,
        a.speed,
        lang=a.lang,
        idempotency_key=a.idempotency_key,
        spend_cap=a.spend_cap,
        consent_ref=a.consent_ref,
        allow_external=a.allow_external,
    )
    print(f"voice made -> {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
