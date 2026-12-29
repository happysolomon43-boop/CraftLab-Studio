"""Render a segmented story clip end to end.

    python bounce/tools/story_render.py <clip_dir> [--res 720x1280] [--samples 12] [--quality preview|final]
                                        [--segs 0,3,5] [--only-post]

<clip_dir>/story.py defines SEGMENTS and build(index); timings.json holds word times; audio/vo.wav the voice.
Steps: each segment -> run.py (frames in <clip>/segs/<i>/frames) -> joined into <clip>/frames (absolute numbering)
-> word captions (1-2 words, just below the middle) -> sfx.json from the segments' "sfx" effects + impacts
-> audio mix (audio_tools/master.py) -> <clip>/out.mp4.
"""
import argparse
import glob
import importlib.util
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
B = os.path.dirname(HERE)
ROOT = os.path.dirname(B)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
from cinematic_engine import config as cine_config
import post  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("clip")
ap.add_argument("--res", default="720x1280")
ap.add_argument("--samples", type=int, default=12)
ap.add_argument("--quality", default=None)
ap.add_argument("--segs", default=None)
ap.add_argument("--only-post", action="store_true")
ap.add_argument("--ambience", action="store_true", help="add per-set ambience beds (off by default: user 2026-11-18)")
ap.add_argument("--jobs", type=int, default=None, help="segments rendered at the same time; default 1 cinematic / 3 standard")
ap.add_argument("--output", default=None, help="optional output MP4 path (production controller candidate)")
ap.add_argument("--grade", default="vivid", help="colour grade preset from grade.py, or none")
ap.add_argument("--music-db", default="21", help="music bed level under the voice, dB")
args = ap.parse_args()
clip = os.path.abspath(args.clip)
from production_engine.workflow import require_worker, ENV
if args.quality not in ('preview','final') or args.only_post or args.segs or not args.output:
    ap.error('The native production worker requires the controller to authorize a complete render')
require_worker(clip,args.quality,os.environ.pop(ENV,None),child=True)
expected=os.path.join(clip,'.script_'+args.quality+'_candidate.mp4')
if os.path.abspath(args.output)!=expected:
    ap.error('Native production worker output must be the controller candidate')
cine_path=os.path.join(clip,"cinematic.json")
creative_path=os.path.join(clip,"creative_direction.json")
creative=None
if os.path.isfile(creative_path):
    from director_engine.creative.atelier import verify as verify_creative
    creative=verify_creative(clip)
    args.grade="none"  # use authored native cinematic profile, not a compulsory vivid post-grade
sound=creative["sound_design"] if creative else None

spec = importlib.util.spec_from_file_location("story", os.path.join(clip, "story.py"))
story = importlib.util.module_from_spec(spec)
spec.loader.exec_module(story)
FPS = story.FPS
doc=cine_config.load_document(cine_path, range(len(story.SEGMENTS)))
if args.jobs is None:
    args.jobs=1 if any(not cine_config.legacy(cine_config.resolve(doc.get("defaults",{}),override)) for override in [{}]+list(doc.get("shots",{}).values())) else 3
if args.jobs<1: ap.error("--jobs must be positive")
quality=args.quality or ('final' if int(args.res.split('x')[0])>=1080 or args.samples>=32 else 'preview')
if quality in ('preview','final'):
    args.res=cine_config.production_resolution(cine_config.load(cine_path),quality)
    if os.path.isfile(cine_path): args.quality=quality
segs = list(range(len(story.SEGMENTS))) if not args.segs else [int(s) for s in args.segs.split(",")]

# ------------------------------------------------------------------ 1. render segments
if not args.only_post:
    from concurrent.futures import ThreadPoolExecutor

    def render_seg(i):
        out = os.path.join(clip, "segs", str(i))
        cmd = [sys.executable, os.path.join(B, "run.py"), os.path.join(clip, "story.py"), "--fps", str(FPS),
               "--res", args.res, "--samples", str(args.samples), "--sheet-only", "--out", out]
        if os.path.isfile(cine_path): cmd += ["--cinematic-config",cine_path,"--cinematic-shot",str(i)]
        if args.quality:
            cmd += ["--quality", args.quality]
        env = dict(os.environ, SEG=str(i))
        r = subprocess.run(cmd, env=env, capture_output=True, text=True)
        ok = r.returncode==0 and "done ->" in r.stdout
        print("segment %d %s %s" % (i, story.SEGMENTS[i][0], "ok" if ok else "FAILED"), flush=True)
        if not ok:
            print(r.stdout[-2000:], r.stderr[-2000:], flush=True)
        return ok

    with ThreadPoolExecutor(max(1, args.jobs)) as ex:
        results = list(ex.map(render_seg, segs))
    if not all(results):
        sys.exit(1)

# ------------------------------------------------------------------ 2. join frames
fdir = os.path.join(clip, "frames")
os.makedirs(fdir, exist_ok=True)
for f in glob.glob(os.path.join(fdir, "*.png")):
    os.remove(f)
from roblox_adapter.tools import foley  # noqa: E402
sfx, pairs, amb = [], [], []
prev_set = None
for i, (name, t0, t1, set_name, fn) in enumerate(story.SEGMENTS):
    f0, f1 = story.frames_of(t0, t1)
    src = sorted(glob.glob(os.path.join(clip, "segs", str(i), "frames", "*.png")))
    if len(src) != f1 - f0:
        raise RuntimeError("segment %d has %d frames, expected %d" % (i, len(src), f1 - f0))
    for k, s in enumerate(src):
        dst=os.path.join(fdir,"%04d.png" % (f0+k+1))
        if cine_config.legacy(cine_config.load(cine_path,str(i))): pairs.append((s,dst))
        else: shutil.copyfile(s,dst) # prevent double grading on cinematic segments
    bake = json.load(open(os.path.join(clip, "segs", str(i), "bake.json")))
    if cine_config.resolve(bake.get("cinematic")) != cine_config.load(cine_path,str(i)):
        raise RuntimeError("Segment %d cinematic configuration changed; re-render before post-processing" % i)
    base = f0 / FPS
    fx, bed = foley.segment(bake, base, set_name, prev_set if not sound or sound["foley"]=="native" else None)
    if not sound or sound["foley"]!="authored_only":sfx += fx
    if bed and (sound["ambience"] if sound else args.ambience):          # ambience beds read as hiss/noise to the user: off unless asked for
        amb.append(bed)
    prev_set = set_name
    if not sound or sound["foley"]=="native":
        for e in bake.get("effects", []):
            if e["kind"] == "sfx":
                sfx.append([round(base + e["t"], 3), e["name"], e.get("gain", 1.0), e.get("dur")])
    else:
        for effect,local,gain in creative["protected_beats"][i].get("sfx",[]):
            sfx.append([base+local,effect,gain])
if args.grade != "none":
    import grade
    grade.grade_files(pairs, args.grade)
else:
    for s, d in pairs:
        shutil.copyfile(s, d)
sfx.sort(key=lambda e: e[0])
json.dump(sfx, open(os.path.join(clip, "sfx.json"), "w"))
json.dump(amb, open(os.path.join(clip, "amb.json"), "w"))

# ------------------------------------------------------------------ 3. word captions (one word at a time, lowercase)
tm = json.load(open(os.path.join(clip, "timings.json")))
words, times = tm["words"], tm["times"]
cp = os.path.join(clip, "captions.json")       # a dub (tools/dub.py): staging keeps the source words, captions
if os.path.exists(cp):                         # show the spoken language
    c = json.load(open(cp, encoding="utf8"))
    words, times = c["words"], c["times"]
caps = []
for k, w in enumerate(words):
    t0 = times[k][0]
    t1 = times[k + 1][0] if k + 1 < len(words) else tm["duration"]
    text = w.strip('".,!?;:¿¡').lower()
    if text:
        caps.append([t0, t1, text, "word"])
data = dict(fps=FPS, captions=caps, effects=[])
if not sound or sound["captions"]=="native_word":post.captions(fdir, data)

# ------------------------------------------------------------------ 4. audio + encode
mix_clock = ["--samples",str(story.frames_of(*story.SEGMENTS[-1][1:3])[1]*48000//FPS)] if creative or tm.get("alignment")=="final-word-alignment/v1" else ["%.3f" % tm["duration"]]
subprocess.run([sys.executable, os.path.join(ROOT, "audio_tools", "master.py"), "clip", *mix_clock], cwd=clip,
               check=True, env=dict(os.environ, MUSIC_DB=args.music_db))
post.sheet(fdir, clip, FPS, per=FPS * 3, cols=8, w=120)
silent = os.path.join(clip, "silent.mp4")
post.encode(fdir, silent, FPS)
out = os.path.abspath(args.output) if args.output else os.path.join(clip, "out.mp4")
subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", silent, "-i", os.path.join(clip, "audio", "final_audio.wav"),
                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", out], check=True)
print("done ->", out)
