"""Script, narration and staging authoring helpers. Film production is controlled by production_studio.py."""
import argparse
import glob
import json
import math
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
B = os.path.join(ROOT, "bounce")
CLIPS = os.path.join(B, "clips")
STUB = '''import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
import plan_story  # noqa: E402
FPS, SEGMENTS, frames_of, build = plan_story.load(os.path.dirname(os.path.abspath(__file__)))
'''


def clip_dir(name):
    return os.path.join(CLIPS, name)


def cmd_new(a):
    d = clip_dir(a.name)
    os.makedirs(os.path.join(d, "audio"), exist_ok=True)
    text = a.text or (open(a.script, encoding="utf8").read() if a.script else "")
    text = re.sub(r"\s+", " ", text).strip()
    if text:
        open(os.path.join(d, "script.txt"), "w", encoding="utf8").write(text)
    if not os.path.exists(os.path.join(d, "story.py")):
        open(os.path.join(d, "story.py"), "w").write(STUB)
    pp = os.path.join(d, "plan.json")
    if text and not os.path.exists(pp):
        # skeleton: one beat per sentence, to be staged (set, place, do) by the assistant
        sents = re.findall(r"[^.!?]+[.!?\"]*", text)
        beats = [dict(text=s.strip(), set="baseplate", place={}, do=[]) for s in sents if s.strip()]
        json.dump(dict(cast={}, beats=beats), open(pp, "w", encoding="utf8"), indent=2)
    print("ready:", d)
    print("Next: prepare and inspect narration and alignment, register the source and production design, then follow the production workflow. See STUDIO_PROGRESSIVE_WORKFLOW.md.")
    print("python production_studio.py audio voice", a.name, "--target SECONDS")


def make_voice(d, lang=None, **kwargs):
    from audio_tools import make_voice as MV
    MV.make(d, lang=lang, **kwargs)
    return True


def cmd_voice(a):
    d = clip_dir(a.name)
    from production_engine.kernel import enrolled
    if enrolled(d):sys.exit("Narration is protected after production enrollment")
    if not os.path.exists(os.path.join(d, "script.txt")):
        sys.exit("no script.txt in %s yet: run  python make_video.py new %s --script your_script.txt" % (d, a.name))
    if os.path.exists(os.path.join(d,"word_alignment.json")):
        sys.exit("This project uses evidence-bound narration. Prepare a new aligned production instead of overwriting its WAV.")
    have = glob.glob(os.path.join(d, "audio", "vo_raw.*"))
    if not have or a.redo:
        make_voice(d)
    subprocess.run([sys.executable, os.path.join(B, "tools", "vo_prep.py"), d, os.path.join(d, "script.txt"),
                    str(a.target)], check=True)


def cmd_dub(a):
    d = clip_dir(a.name)
    from production_engine.kernel import enrolled
    if enrolled(d):sys.exit("Narration is protected after production enrollment")
    if os.path.exists(os.path.join(d,"word_alignment.json")):
        sys.exit("This project uses evidence-bound narration. Prepare a separate aligned production for a dub.")
    cfg = glob.glob(os.path.join(d, "beats_*.json"))
    if not cfg:
        sys.exit("write " + os.path.join(d, "beats_es.json") + " first (see bounce/tools/dub.py)")
    c = json.load(open(cfg[0], encoding="utf8"))
    open(os.path.join(d, "script.txt"), "w", encoding="utf8").write(" ".join(c["beats"]))
    os.makedirs(os.path.join(d, "audio"), exist_ok=True)
    if not glob.glob(os.path.join(d, "audio", "vo_raw.*")):
        make_voice(d)   # tip: pick a voice that speaks the language in settings.json first
    subprocess.run([sys.executable, os.path.join(B, "tools", "dub.py"), d], check=True)


def _story(d):
    import importlib.util
    spec = importlib.util.spec_from_file_location("story_" + os.path.basename(d), os.path.join(d, "story.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _prop_xyz(path, t):
    """Position of a moving prop at time t from its path [(t, x, y, yaw[, z]), ...] (clamped at the ends)."""
    keys = sorted(path, key=lambda k: k[0])
    pt = lambda k: (k[1], k[2], k[4] if len(k) > 4 else 0.0)
    if t <= keys[0][0]:
        return pt(keys[0])
    for k0, k1 in zip(keys, keys[1:]):
        if t <= k1[0]:
            u = (t - k0[0]) / max(1e-6, k1[0] - k0[0])
            return tuple(a + (b - a) * u for a, b in zip(pt(k0), pt(k1)))
    return pt(keys[-1])


def _hook_action(S, secs=1.0, fps=24):
    """Does something big happen in the hook's first second? Any of: a person moves 2.5+ studs (run, fall, launch,
    crowd surge; measured as the farthest point from where they started, so a fall-and-bounce counts), a moving
    prop travels 2.5+ studs (crash, thrown object, vehicle), or a body visibly changes size (girth 0.3+)."""
    baked=S.bake(fps)
    fr = baked["frames"][:int(secs * fps)]
    people = size = 0.0
    for n in fr[0]["actors"]:
        p0, g0 = fr[0]["actors"][n]["loc"], fr[0]["actors"][n].get("girth", 0.0)
        for f in fr:
            people = max(people, math.dist(p0, f["actors"][n]["loc"]))
            size = max(size, abs(f["actors"][n].get("girth", 0.0) - g0))
    props = 0.0
    for p in baked["props"]:
        if p.get("path") and len(p["path"]) > 1:
            q0 = _prop_xyz(p["path"], 0.0)
            props = max(props, max(math.dist(q0, _prop_xyz(p["path"], j / fps)) for j in range(len(fr))))
    ok = people >= 2.5 or props >= 2.5 or size >= 0.3
    return ok, "people move max %.1f studs, props %.1f, size change %.2f" % (people, props, size)


def cmd_check(a):
    """Build every beat without rendering. Problems: collisions, a hook with no motion in its first second,
    shots longer than 3 s, unknown sets."""
    d = clip_dir(a.name)
    sys.path[:0] = [os.path.join(B, "core"), os.path.join(os.path.dirname(B), "roblox_adapter", "moves"), os.path.join(B, "camera"),
                    os.path.join(os.path.dirname(B), "roblox_adapter", "stages")]
    import setinfo
    st = _story(d)
    bad = 0
    sys.path.insert(0, os.path.join(B, "tools"))
    pp = os.path.join(d, "plan.json")
    if os.path.exists(pp):                  # the picture shows what the line says (user rule 2026-11-19)
        sys.path.insert(0, os.path.join(B, "tools"))
        import picture_check
        creative = False
        if getattr(a,"general",False) and os.path.isfile(os.path.join(d,"creative_direction.json")):
            from director_engine.creative.atelier import verify as verify_creative
            creative = verify_creative(d)["score"]["approach"] in ("interpretive","visual_retelling")
        for i, missing, waived, warn in picture_check.check_plan(json.load(open(pp, encoding="utf8"))):
            for word, need in missing:
                # Literal keyword coverage is advisory for reviewed interpretive direction only.
                if not creative: bad += 1
                print(("beat %2d CREATIVE REVIEW: literal coverage advisory: %r / %s" if creative else "beat %2d PICTURE: the line says %r but the beat stages none of: %s") % (i, word, need))
            for word, why in waived:
                print("beat %2d picture waiver %r: %s   <- show the user" % (i, word, why))
            for x in warn:
                print("beat %2d picture warning: %s" % (i, x))
    for i, seg in enumerate(st.SEGMENTS):
        name, t0, t1, set_name = seg[:4]
        os.environ["SEG"] = str(i)
        S = st.build(i)
        msgs = []
        if set_name.replace("_night", "") not in setinfo.SETS and set_name not in setinfo.SETS:
            msgs.append("unknown set %r: build it (render/setlib) first" % set_name)
        for t, x, y, ov in S.collisions():
            msgs.append("bodies overlap: %s + %s at %.2fs (%.2f studs)" % (x, y, t, ov))
        import shot_check                     # camera + extras/creature checks (OLD_VIDEO_ISSUES.md 10-18)
        if hasattr(S,'motion_data') or hasattr(S,'physics_data'):
            import copy
            baked=S.bake(st.FPS);msgs+=baked.get('motion_report',{}).get('issues',[])+baked.get('physics_report',{}).get('issues',[]);qc_scene=copy.copy(S);qc_scene.props=baked['props']
            msgs+=shot_check.check(qc_scene)
        else:msgs += shot_check.check(S)
        cuts = sorted([c[0] for c in S.cuts] + [S.duration])
        for c0, c1 in zip(cuts, cuts[1:]):
            if not getattr(a,"general",False) and c1 - c0 > 3.05:
                msgs.append("shot %.1f-%.1fs is %.1fs long (max 3 s)" % (c0, c1, c1 - c0))
        if i == 0 and not getattr(a,"general",False):
            ok, what = _hook_action(S)
            if not ok:
                msgs.append("HOOK: nothing big happens in the first second (%s): stage this premise's own action "
                            "at w0 (a fall, crowd surge, crash, prop flying in, growing...)" % what)
        print("beat %2d %-14s %5.2f-%5.2f %-16s %s" % (i, name, t0, t1, set_name, "ok" if not msgs else ""))
        for m in msgs:
            print("    - " + m)
        bad += len(msgs)
    print("\n%d problem(s)" % bad)
    return bad


def cmd_cast():
    """Every character you can put in a video (assets/avatars_classic/<name>)."""
    base = os.path.join(ROOT, "assets", "avatars_classic")
    names = sorted(n for n in os.listdir(base) if os.path.exists(os.path.join(base, n, "avatar.json")))
    roles = {}
    for n in names:
        spec = os.path.join(ROOT, "roblox_adapter", "avatars_classic", n + ".json")
        if os.path.exists(spec):
            roles[n] = json.load(open(spec, encoding="utf8")).get("role", "")
    print("%d characters (picture of all of them: assets/cast_lineup.jpg; after adding characters: python roblox_adapter/tools/cast_picture.py):" % len(names))
    for n in names:
        print("  %-12s %s" % (n, roles.get(n, "")))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["new", "voice", "check", "dub", "cast"])
    ap.add_argument("name", nargs="?")
    ap.add_argument("--script")
    ap.add_argument("--text")
    ap.add_argument("--target", type=float, default=89.0)
    ap.add_argument("--jobs", default=None)
    ap.add_argument("--general", action="store_true", default=True, help=argparse.SUPPRESS)
    ap.add_argument("--short-form", dest="general", action="store_false", help="Explicit short-form pacing diagnostic")
    ap.add_argument("--strict", action="store_true", help="check: return failure for any staging QC problem")
    ap.add_argument("--redo", action="store_true", help="voice: make a new voice even if one exists")
    a = ap.parse_args()
    a.jobs_explicit = a.jobs is not None
    if a.cmd == "cast":
        return cmd_cast()
    if a.jobs is None:
        sys.path.insert(0, ROOT)
        import settings
        a.jobs = str(settings.load().get("render_jobs", 3))
    if not a.name:
        ap.error("give the video's name, e.g.  python make_video.py %s my_video" % a.cmd)
    if a.cmd == "new":
        cmd_new(a)
    elif a.cmd == "voice":
        cmd_voice(a)
    elif a.cmd == "check":
        if cmd_check(a) and a.strict: sys.exit(1)
    elif a.cmd == "dub":
        cmd_dub(a)


if __name__ == "__main__":
    print("DEPRECATED: Use `python3 production_studio.py project/plan/render/audio ...` (legacy shim retained until P12).", file=sys.stderr)
    main()
