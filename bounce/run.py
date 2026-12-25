"""Bounce engine runner: scene script -> baked JSON -> Blender frames -> captions -> MP4 + contact sheet.

    python bounce/run.py bounce/scenes/demo.py                    # 24 fps, 720x1280 preview
    python bounce/run.py bounce/scenes/demo.py --fps 24 --res 1080x1920 --samples 32 --out bounce/out/demo_final
    python bounce/run.py bounce/scenes/walk.py --sheet-only        # bake + render, sheet of every frame, no mp4
    python bounce/run.py bounce/scenes/walk.py --curves            # also plot the channel curves (no Blender)

A scene script defines build() -> anim.Scene (see scenes/demo.py).
Outputs in --out (default bounce/out/<scene name>): bake.json, frames/0001.png..., sheet_NN.jpg, out.mp4,
curves.png.
"""
import argparse
import glob
import importlib.util
import json
import math
import os
import subprocess
import sys


def _settings():
    """The project's settings.py (finds Blender on Windows, Mac and Linux)."""
    import importlib.util
    p = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "settings.py"))
    spec = importlib.util.spec_from_file_location("settings", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(HERE, "core"))
sys.path.insert(0, os.path.join(HERE, "moves"))
sys.path.insert(0, os.path.join(HERE, "tools"))
import anim  # noqa: E402



def blender_exe():
    return _settings().blender_exe()


def load_scene(path):
    spec = importlib.util.spec_from_file_location("scene_mod", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.build()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("scene")
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--res", default="720x1280")
    ap.add_argument("--samples", type=int, default=12)
    ap.add_argument("--blur", type=float, default=0.0)  # reference: no motion blur
    ap.add_argument("--dof", type=float, default=0)
    ap.add_argument("--out", default=None)
    ap.add_argument("--frames", default=None, help="a-b (1-based) render only these")
    ap.add_argument("--curves", action="store_true", help="plot channel curves only, no render")
    ap.add_argument("--sheet-only", action="store_true")
    ap.add_argument("--quality", default=None, help="preview | final (renderer default: auto by resolution)")
    ap.add_argument("--look", default=None, help="look preset override: day | night | interior")
    ap.add_argument("--cinematic-config", default=None, help="cinematic.json for this production")
    ap.add_argument("--cinematic-shot", default=None, help="per-segment override identifier")
    args = ap.parse_args()

    sc = load_scene(args.scene)
    out = args.out or os.path.join(HERE, "out", sc.name)
    os.makedirs(out, exist_ok=True)
    data = sc.bake(args.fps)
    if args.cinematic_config:
        from cinematic_engine import config
        if not os.path.isfile(args.cinematic_config): ap.error("cinematic config not found")
        data["cinematic"]=config.load(args.cinematic_config,args.cinematic_shot)
        quality=args.quality if args.quality in ("preview","final") else ("final" if int(args.res.split("x")[0])>=1080 or args.samples>=32 else "preview")
        args.quality=quality
        args.res=config.production_resolution(data["cinematic"],quality)
    bake = os.path.join(out, "bake.json")
    anim.save(data, bake)
    import plot_curves
    plot_curves.plot(sc, os.path.join(out, "curves.png"), fps=30)
    print("baked", len(data["frames"]), "frames ->", bake)
    motion=data.get('motion_report')
    if motion and not motion['passed']:
        for issue in motion['issues']:print(issue, file=sys.stderr)
        is_final=args.quality=='final' or (args.quality is None and (int(args.res.split('x')[0])>=1080 or args.samples>=32))
        if is_final:raise RuntimeError('Motion validation failed; correct contact/pickup targets before final rendering')
    if args.curves:
        return

    fdir = os.path.join(out, "frames")
    if os.path.isdir(fdir) and not args.frames:
        for f in glob.glob(os.path.join(fdir, "*.png")):
            os.remove(f)
    cmd = [blender_exe(), "-b", "--disable-autoexec", "--python-exit-code", "1", "--python", os.path.join(HERE, "render", "blender_render.py"), "--", bake, fdir,
           "--res", args.res, "--samples", str(args.samples), "--blur", str(args.blur), "--dof", str(args.dof)]
    if args.frames:
        cmd += ["--frames", args.frames]
    if args.quality:
        cmd += ["--quality", args.quality]
    if args.look:
        cmd += ["--look", args.look]
    report_path=os.path.join(out,"cinematic_render_report.json")
    if os.path.isfile(report_path): os.unlink(report_path)
    from blender_runtime import run_native
    r = run_native(cmd, capture_output=True, text=True)
    with open(os.path.join(out,"render.log"),"w",encoding="utf8") as log: log.write(r.stdout+"\n"+r.stderr)
    if r.returncode or "RENDERED" not in r.stdout:
        print(r.stdout[-4000:])
        print(r.stderr[-4000:])
        sys.exit("render failed")
    if not args.frames:
        from character_engine.facial_animation import verify_render
        with open(report_path,encoding='utf8') as file:verify_render(data,json.load(file))
    if data.get('requirement_bindings') or any('display_timeline' in p for p in data.get('props',[])):
        from director_engine.creative.requirements import verify_render
        with open(report_path,encoding='utf8') as file:verify_render(data,json.load(file))
    if data.get("physics"):
        with open(report_path,encoding="utf8") as file: physics_render=json.load(file).get("physics",{})
        if physics_render.get("bake")!=json.loads(json.dumps(data["physics_report"])):raise RuntimeError("Physics renderer report missing or mismatched")
    if any('starter' in s for s in data.get('articulated',{}).values()):
        from rigging_engine.starter_profile import render_report
        with open(report_path,encoding='utf8') as file:render_report(data,json.load(file))
    if args.cinematic_config:
        from cinematic_engine.post import vignette
        with open(report_path,encoding="utf8") as file: report=json.load(file)
        for frame in glob.glob(os.path.join(fdir,"*.png")):
            if args.frames:
                a,z=map(int,args.frames.split("-"))
                if not a<=int(os.path.basename(frame).split(".")[0])<=z: continue
            vignette(frame,report.get("vignette",0.))
    # Even when the subprocess reports success, reject missing/extra frame numbers.
    requested=tuple(map(int,args.frames.split("-"))) if args.frames else (1,len(data["frames"]))
    expected=set(range(requested[0],requested[1]+1))
    found={int(os.path.basename(f).split(".")[0]) for f in glob.glob(os.path.join(fdir,"*.png"))}
    if not expected<=found or (not args.frames and found!=expected): sys.exit("render frame sequence incomplete; see render.log")
    import post
    post.captions(fdir, data)
    post.sheet(fdir, out, data["fps"])
    if not args.sheet_only:
        post.encode(fdir, os.path.join(out, "out.mp4"), data["fps"])
    print("done ->", out)


if __name__ == "__main__":
    main()
