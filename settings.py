"""Shared settings: settings.json (your choices), keys.env (your private keys), and where Blender is.

settings.json and keys.env live next to this file. Both are optional: anything missing uses the defaults below.
keys.env is never uploaded anywhere by these tools and is listed in .gitignore.
"""
import glob
import math
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
SETTINGS = os.path.join(ROOT, "settings.json")
KEYS = os.path.join(ROOT, "keys.env")

DEFAULTS = {
    "voice": {"provider": "edge", "speed": 1.1, "allow_fallback": True,
              "edge_voice": "en-US-AndrewNeural", "kokoro_voice": "am_puck", "elevenlabs_voice": "TX3LPaxmHKxFdv7VOQHJ"},
    "blender": "",
    "render_jobs": 3,
}


def load():
    cfg = json.loads(json.dumps(DEFAULTS))
    if os.path.exists(SETTINGS):
        with open(SETTINGS, encoding="utf8") as f:
            mine = json.load(f)
        if not isinstance(mine, dict): raise ValueError("settings.json must contain an object")
        for k, v in mine.items():
            if k == "voice":
                if not isinstance(v, dict): raise ValueError("voice settings must be an object")
                cfg[k].update(v)
            else:
                cfg[k] = v
    voice=cfg['voice']
    if voice.get('provider') not in ('edge','kokoro','elevenlabs'): raise ValueError('Unknown voice provider')
    if type(voice.get('allow_fallback')) is not bool:raise ValueError('voice.allow_fallback must be boolean')
    speed=voice.get('speed')
    if type(speed) not in (int,float) or not math.isfinite(speed) or not .25<=speed<=4: raise ValueError('Voice speed must be .25..4')
    if any(not isinstance(voice.get(k),str) or not voice[k].strip() for k in ('edge_voice','kokoro_voice','elevenlabs_voice')): raise ValueError('Voice identifiers must be nonempty strings')
    if type(cfg['render_jobs']) is not int or not 1<=cfg['render_jobs']<=8: raise ValueError('render_jobs must be an integer 1..8')
    if not isinstance(cfg['blender'],str): raise ValueError('blender must be an executable path string')
    return cfg


def key(name):
    """A key from the environment or from keys.env (lines like NAME=value). Never printed."""
    if os.environ.get(name):
        return os.environ[name].strip()
    if os.path.exists(KEYS):
        for line in open(KEYS, encoding="utf8"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                if k.strip() == name and v.strip().strip('"'):
                    return v.strip().strip('"')
    return None


def blender_exe(required=True):
    """Find Blender: settings.json "blender", the BLENDER env var, PATH, then the usual install folders."""
    from blender_runtime import application_candidates, executable_identity
    cands = [load().get("blender") or "", os.environ.get("BLENDER", ""), *application_candidates(), shutil.which("blender") or ""]
    if sys.platform == "win32":
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("LOCALAPPDATA", "")):
            cands += sorted(glob.glob(os.path.join(base, "Blender Foundation", "Blender*", "blender.exe")),
                            key=_ver, reverse=True)
        cands += sorted(glob.glob(os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "WindowsApps",
                                               "BlenderFoundation.Blender*", "Blender", "blender.exe")), reverse=True)
        cands += sorted(glob.glob(r"C:\Program Files (x86)\Steam\steamapps\common\Blender\blender.exe"))
    elif sys.platform == "darwin":
        cands += ["/Applications/Blender.app/Contents/MacOS/Blender",
                  os.path.expanduser("~/Applications/Blender.app/Contents/MacOS/Blender")]
    else:
        cands += ["/usr/bin/blender", "/snap/bin/blender"]
    import subprocess
    for c in cands:
        if c:
            c = os.path.expanduser(c)
            found = shutil.which(c)
            if found or (os.path.isfile(c) and os.access(c, os.X_OK)):
                path = os.path.abspath(found or c)
                try:
                    executable_identity(path)
                except (ValueError, OSError, subprocess.SubprocessError) as exc:
                    print(f"WARNING: skipping unusable Blender candidate {path}: {exc}", file=sys.stderr)
                    continue
                return path
    if required:
        sys.exit("Blender was not found. Install it free from https://www.blender.org/download/ "
                 "(or run: python setup_check.py) and try again.")
    return None


def _ver(path):
    import re
    m = re.search(r"Blender\s*([\d.]+)", path)
    return tuple(int(x) for x in m.group(1).split(".") if x) if m else (0,)
