"""Deterministic Identity Bible sheet: one page that pins how a subject looks.

Pure PIL, so it runs on the host after the Blender renders exist. Inputs in
`asset_dir`: `bible.json` plus PNGs named below. Missing required evidence fails;
nothing is drawn as a placeholder.
"""
import hashlib
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .contracts import require

SIZE = (3840, 2160)
# Names match what render_views.run writes.
VIEWS = ('front', 'right', 'back', 'three_quarter_left')
MODES = ('clay', 'shaded')
REQUIRED = tuple(f'{kind}_{view}.png' for kind in MODES for view in VIEWS) + ('face.png',)
MAX_EXPRESSIONS = 6
_BG, _PANEL, _INK, _MUTED = (32, 33, 36), (48, 50, 54), (236, 236, 232), (158, 160, 164)


def _font(size):
    return ImageFont.load_default(size)


def _paste(sheet, path, box):
    """Fit the image inside `box` on a neutral panel, keeping its aspect."""
    x, y, w, h = box
    with Image.open(path) as source:
        image = source.convert('RGBA')
    image.thumbnail((w, h), Image.Resampling.LANCZOS)
    panel = Image.new('RGBA', (w, h), _PANEL + (255,))
    panel.alpha_composite(image, ((w - image.width) // 2, (h - image.height) // 2))
    sheet.paste(panel.convert('RGB'), (x, y))


def _scale_bar(draw, box, height_m):
    """Ruler from 0 to 2 m (longer for taller subjects) with the subject marked."""
    x, y, w, h = box
    top = max(2.0, float(int(height_m * 2 + 1)) / 2)
    at = lambda metres: y + h - int(metres / top * h)
    draw.line([(x, y), (x, y + h)], fill=_INK, width=3)
    for i in range(int(top * 10) + 1):
        major = i % 5 == 0
        draw.line([(x, at(i / 10)), (x + (34 if major else 16), at(i / 10))], fill=_INK, width=3 if major else 1)
        if major:
            draw.text((x + 44, at(i / 10)), f'{i / 10:.1f} m', font=_font(26), fill=_MUTED, anchor='lm')
    draw.line([(x, at(height_m)), (x + w, at(height_m))], fill=(230, 160, 60), width=4)
    draw.text((x + w, at(height_m) - 8), f'{height_m:.3f} m', font=_font(30), fill=(230, 160, 60), anchor='rs')


def build_identity_bible_sheet(asset_dir, out_png, size=SIZE):
    """Write the sheet and return its SHA-256."""
    root = Path(asset_dir)
    meta_path = root / 'bible.json'
    require(meta_path.is_file(), 'Identity Bible needs bible.json')
    meta = json.loads(meta_path.read_text(encoding='utf-8'))
    for key in ('asset_id', 'rung', 'tris', 'uv_fill', 'height_m', 'sha256', 'materials'):
        require(key in meta, 'bible.json lacks ' + key)
    require(isinstance(meta['height_m'], (int, float)) and 0 < meta['height_m'] <= 100, 'Invalid subject height')
    require(isinstance(meta['materials'], list) and len(meta['materials']) <= 24, 'At most 24 material swatches')
    missing = [name for name in REQUIRED if not (root / name).is_file()]
    require(not missing, 'Identity Bible evidence missing: ' + ', '.join(missing))

    # Laid out on a 3840x2160 grid, then resampled for other sizes.
    sheet = Image.new('RGB', SIZE, _BG)
    draw = ImageDraw.Draw(sheet)
    draw.text((48, 58), str(meta['asset_id']), font=_font(72), fill=_INK, anchor='lm')
    draw.text((SIZE[0] - 48, 58), f"rung {meta['rung']}", font=_font(48), fill=_MUTED, anchor='rm')
    for row, kind in enumerate(MODES):
        for column, view in enumerate(VIEWS):
            _paste(sheet, root / f'{kind}_{view}.png', (48 + column * 612, 130 + row * 852, 596, 836))
            draw.text((66 + column * 612, 148 + row * 852), f'{kind} {view}'.replace('_', ' '), font=_font(30), fill=_INK)
    _paste(sheet, root / 'face.png', (2512, 130, 956, 956))
    expressions = sorted(root.glob('expr_*.png'))[:MAX_EXPRESSIONS]
    for i, path in enumerate(expressions):
        x, y = 2512 + (i % 3) * 322, 1102 + (i // 3) * 322
        _paste(sheet, path, (x, y, 312, 312))
        draw.text((x + 10, y + 8), path.stem[5:].replace('_', ' '), font=_font(24), fill=_INK)
    _scale_bar(draw, (3520, 150, 272, 1580), meta['height_m'])
    for i, swatch in enumerate(meta['materials']):
        rgb = swatch['srgb']
        require(len(rgb) == 3 and all(type(v) is int and 0 <= v <= 255 for v in rgb), 'Swatches are 8-bit sRGB')
        x, y = 2512 + (i % 8) * 160, 1760 + (i // 8) * 100
        draw.rectangle([x, y, x + 148, y + 58], fill=tuple(rgb))
        draw.text((x, y + 64), str(swatch['name'])[:12], font=_font(22), fill=_MUTED)
    draw.text((48, SIZE[1] - 56), f"{meta['asset_id']}  |  {meta['rung']}  |  {int(meta['tris']):,} tris  |  "
              f"UV fill {float(meta['uv_fill']):.1%}  |  SHA-256 {meta['sha256']}", font=_font(32), fill=_MUTED, anchor='lm')
    if tuple(size) != SIZE:
        sheet = sheet.resize(tuple(size), Image.Resampling.LANCZOS)
    out = Path(out_png)
    sheet.save(out, 'PNG')
    return hashlib.sha256(out.read_bytes()).hexdigest()
