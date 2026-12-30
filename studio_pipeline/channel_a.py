"""Channel A in the bundle runner: measure cited clips at kit proof, honour confirmed pins in episodes.

A ``kit_proof`` run measures every ``refs_a`` clip and *proposes* style pins. Nothing is applied
until the owner writes them into ``show_view.channel_a_pins``; an episode then takes them as the
``style`` source wherever the bundle is silent.
"""
from __future__ import annotations

import math
import shutil
import subprocess
from pathlib import Path
from statistics import median
from typing import Any, Mapping

from reference_engine import ref_a
from studio_core.io import GateFailureError, SchemaError, safe_file
from studio_registry import params

PINS_KEY = "channel_a_pins"
# Confirmed pins the bundle renderer acts on.
APPLIED = (
    "style.cadence",
    "style.shade_bands",
    "style.line_px_at_1080",
    "style.terminator_softness",
    "style.bloom",
)
RENDER_PIN_KEYS = (
    "style.shade_bands",
    "style.line_px_at_1080",
    "style.terminator_softness",
    "style.bloom",
)


def measure(bundle_dir: Path, bundle: Mapping[str, Any], *, ffmpeg: str = "ffmpeg",
            ffprobe: str = "ffprobe") -> list[dict[str, Any]]:
    """One profile per ``refs_a`` row. A cited clip that the bundle does not carry fails closed."""
    by_digest = {e["sha256"]: rel for rel, e in sorted(bundle["files"].items())}
    out, seen = [], set()
    for row in bundle["manifest"]["refs_a"]:
        if row["id"] in seen:
            raise SchemaError(f"reference {row['id']!r} is cited twice")
        seen.add(row["id"])
        if row["sha256"] not in by_digest:
            raise GateFailureError(f"reference {row['id']!r}: the cited clip is not in the bundle",
                                   code="ERR_REF_DRIFT")
        out.append(ref_a.profile_clip(safe_file(bundle_dir, by_digest[row["sha256"]]), ref_id=row["id"],
                                      expected_sha256=row["sha256"], ffmpeg=ffmpeg, ffprobe=ffprobe))
    return out


def propose(profiles: list[dict[str, Any]]) -> dict[str, Any]:
    """Pins the measurements support. ``terminator_softness`` is measured in pixels, not on the 0..1
    style scale, so it stays in the profiles and is never proposed."""
    if not profiles:
        return {}
    cadences = {p["cadence"] for p in profiles}
    only = next(iter(cadences)) if len(cadences) == 1 else "mixed"
    pins: dict[str, Any] = {"style.cadence": only if only in (1, 2, 3) else "mixed"}
    bands = [p["shade_bands"] for p in profiles if p["shade_bands"] >= 2]
    if bands:
        pins["style.shade_bands"] = min(8, int(round(median(bands))))
    for name, field, high in (("style.line_px_at_1080", "line_px_at_1080", 8.0), ("style.bloom", "bloom", 1.0)):
        pins[name] = round(min(high, max(0.0, median(p[field] for p in profiles))), 4)
    return pins


def confirmed(view: Any) -> dict[str, Any]:
    """The owner-confirmed pins of a ``show_view``, validated against the closed style registry."""
    pins = view.get(PINS_KEY) if isinstance(view, Mapping) else None
    if pins is None:
        return {}
    if not isinstance(pins, Mapping):
        raise SchemaError(f"show_view.{PINS_KEY} is an object of style parameters")
    pins = dict(pins)
    params.Resolver({PINS_KEY: pins})          # unknown names, wrong authority and bad values fail here
    return pins


def exposure_step(pins: Mapping[str, Any]) -> int:
    cadence = pins.get("style.cadence")
    return cadence if type(cadence) is int else 1


def style_overrides(pins: Mapping[str, Any]) -> dict[str, Any]:
    """Renderer-consumed subset of confirmed Channel A pins."""
    return {key: pins[key] for key in RENDER_PIN_KEYS if key in pins}


def gaps(pins: Mapping[str, Any]) -> list[dict[str, str]]:
    return [{"id": f"channel_a:{name}", "reason": "confirmed pin that the bundle renderer does not apply"}
            for name in sorted(pins) if name not in APPLIED]


def ledger_rows(pins: Mapping[str, Any], shots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Which source won the cadence (and any confirmed visual pins) for ``execution_ledger.json``."""
    rows = []
    for shot in shots:
        source = shot.get("cadence_source", "default")
        rows.append({"param": "style.cadence", "shot": shot["id"], "value": shot["acting"]["step"],
                     "winning_source": source})
    for key in RENDER_PIN_KEYS:
        if key in pins:
            rows.append({"param": key, "value": pins[key], "winning_source": "channel_a_pins"})
    return rows


def _extract_frame_png(source: Path, out_png: Path, *, ffmpeg: str = "ffmpeg") -> Path:
    """Return a readable PNG representative frame from an image file or video clip."""
    out_png.parent.mkdir(parents=True, exist_ok=True)
    if source.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
        from PIL import Image

        with Image.open(source) as im:
            im.convert("RGB").save(out_png)
        return out_png
    proc = subprocess.run(
        [ffmpeg, "-nostdin", "-y", "-hide_banner", "-loglevel", "error", "-i", str(source),
         "-frames:v", "1", str(out_png)],
        capture_output=True, text=True, timeout=60,
    )
    if proc.returncode != 0 or not out_png.is_file():
        raise GateFailureError(f"failed to extract frame from {source.name}: {proc.stderr.strip()}",
                               code="ERR_TURNTABLE")
    return out_png


def build_ab_turntable(
    ref_media: Path,
    candidate_media: Path,
    out_png: Path,
    *,
    out_mp4: Path | None = None,
    label_a: str = "A: REFERENCE",
    label_b: str = "B: STUDIO",
    fps: tuple[int, int] = (24, 1),
    ffmpeg: str = "ffmpeg",
) -> dict[str, Any]:
    """Build a side-by-side A/B comparison PNG sheet (and optional MP4) for owner Channel A sign-off."""
    from PIL import Image, ImageDraw, ImageFont

    ref_media, candidate_media = Path(ref_media), Path(candidate_media)
    out_png = Path(out_png)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = out_png.parent / f"._{out_png.stem}_tmp"
    shutil.rmtree(tmp_dir, ignore_errors=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    try:
        png_a = _extract_frame_png(ref_media, tmp_dir / "a.png", ffmpeg=ffmpeg)
        png_b = _extract_frame_png(candidate_media, tmp_dir / "b.png", ffmpeg=ffmpeg)
        with Image.open(png_a) as ia, Image.open(png_b) as ib:
            im_a, im_b = ia.convert("RGB"), ib.convert("RGB")
            target_h = max(im_a.height, im_b.height, 64)
            target_h += target_h % 2
            wa = max(2, int(round(im_a.width * target_h / max(1, im_a.height))))
            wb = max(2, int(round(im_b.width * target_h / max(1, im_b.height))))
            wa += wa % 2
            wb += wb % 2
            im_a = im_a.resize((wa, target_h), Image.LANCZOS)
            im_b = im_b.resize((wb, target_h), Image.LANCZOS)
            header = max(28, int(math.ceil(target_h * 0.08)))
            header += header % 2
            canvas = Image.new("RGB", (wa + wb, target_h + header), (18, 18, 20))
            canvas.paste(im_a, (0, header))
            canvas.paste(im_b, (wa, header))
            draw = ImageDraw.Draw(canvas)
            draw.line([(wa, 0), (wa, target_h + header)], fill=(90, 90, 95), width=2)
            font = ImageFont.load_default(size=max(12, header // 2))
            draw.text((10, max(2, (header - font.size) // 2)), label_a, fill=(240, 240, 240), font=font)
            draw.text((wa + 10, max(2, (header - font.size) // 2)), label_b, fill=(240, 240, 240), font=font)
            canvas.save(out_png)
        result: dict[str, Any] = {"sheet": str(out_png), "size": list(canvas.size),
                                  "label_a": label_a, "label_b": label_b}
        if out_mp4 is not None and shutil.which(ffmpeg):
            out_mp4 = Path(out_mp4)
            out_mp4.parent.mkdir(parents=True, exist_ok=True)
            is_vid_a = ref_media.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp")
            is_vid_b = candidate_media.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp")
            if is_vid_a and is_vid_b:
                filt = (
                    f"[0:v]scale={wa}:{target_h},setsar=1[a];"
                    f"[1:v]scale={wb}:{target_h},setsar=1[b];"
                    "[a][b]hstack=inputs=2[v]"
                )
                cmd = [ffmpeg, "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
                       "-i", str(ref_media), "-i", str(candidate_media),
                       "-filter_complex", filt, "-map", "[v]",
                       "-r", f"{fps[0]}/{fps[1]}", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                       "-movflags", "+faststart", str(out_mp4)]
            else:
                cmd = [ffmpeg, "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
                       "-loop", "1", "-t", "2", "-i", str(out_png),
                       "-r", f"{fps[0]}/{fps[1]}", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                       "-movflags", "+faststart", str(out_mp4)]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            if proc.returncode == 0 and out_mp4.is_file():
                result["video"] = str(out_mp4)
        return result
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
