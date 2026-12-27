"""Roblox-style story creatures as data: joints and primitive parts, with no Blender dependency.

``describe(style)`` returns a ``Creature``; ``roblox_adapter/blender/creature_rig.py``
builds any of them. All positions are rest positions in creature space (+y forward,
base at z = 0, sized so the plan's ``scale`` works as it does for turkeys).

  beetle      a kid turned into a beetle ("beetle:#ef4444" adds a cap in that colour)
  ladybug     red shell with black dots ("ladybug:sash" adds the mayor's sash)
  firefly     dark body, glowing tail, flapping wings (fly it with "z")
  cootie      the small cootie bug; scale 0.3-0.5 for swarms
  queen       the Cootie Queen: crowned, angry, big wings; use scale 3.5-4.5
  dog         friendly dog ("dog:#coat:#markings:#collar-or-none[:chest]"); scale 0.8
  gatekeeper  the maze's stone giant ("gatekeeper[:reach|:wide][:red]"); scale 3.5-4.5

Animation finds joints by name ("bugwing_L/R", "gk_arm_L/R") or by the
"dog_motion_joint" / "dog_face_joint" property.
"""
import re
from dataclasses import dataclass, field

STYLES = ("beetle", "ladybug", "firefly", "cootie", "queen", "dog", "gatekeeper")


@dataclass(eq=False)
class Joint:
    name: str
    at: tuple
    parent: "Joint | None" = None
    rot: tuple = (0, 0, 0)          # degrees, XYZ
    props: dict = field(default_factory=dict)


@dataclass(eq=False)
class Part:
    kind: str                       # "box", "sphere" or "cylinder"
    at: tuple
    color: str
    args: dict                      # size / radius and the remaining kit options
    rot: tuple = (0, 0, 0)
    joint: "Joint | None" = None


class Creature:
    """Records what a species function draws; its methods mirror the prop kit."""

    def __init__(self, style):
        self.style = style
        self.joints = []
        self.parts = []

    def joint(self, name, at, parent=None, rot=(0, 0, 0), props=None):
        item = Joint(name, tuple(at), parent, tuple(rot), dict(props or {}))
        self.joints.append(item)
        return item

    def _part(self, kind, at, color, rot, joint, args):
        item = Part(kind, tuple(at), color, args, tuple(rot), joint)
        self.parts.append(item)
        return item

    def box(self, size, at, color, rot=(0, 0, 0), joint=None, **options):
        return self._part("box", at, color, rot, joint, {"size": tuple(size), **options})

    def sphere(self, radius, at, color, rot=(0, 0, 0), joint=None, **options):
        return self._part("sphere", at, color, rot, joint, {"r": radius, **options})

    def cyl(self, radius, height, at, color, rot=(0, 0, 0), joint=None, **options):
        return self._part("cylinder", at, color, rot, joint, {"r": radius, "h": height, **options})


def _eyes(k, x0, y, z, r=0.32, angry=False):
    for sx in (-1, 1):
        k.sphere(r, (sx * x0, y, z), "#ffffff", scale=(1, 0.55, 1.15), rough=0.3)
        k.sphere(r * 0.48, (sx * x0 * 0.92, y + r * 0.42, z - r * 0.15), "#111111", scale=(1, 0.5, 1), rough=0.2)
        k.sphere(r * 0.14, (sx * x0 * 0.86, y + r * 0.62, z), "#ffffff", rough=0.2)           # catch-light
        if angry:
            k.box((r * 2.2, 0.18, 0.2), (sx * x0, y + 0.05, z + r * 1.25), "#111111", rot=(0, sx * 22, 0), bevel=0.05)


def _legs(k, color, n=3, half_w=1.1, ys=(0.9, 0.0, -0.9), z=0.75, thick=0.22, reach=0.9):
    for sx in (-1, 1):
        for y in ys[:n]:
            k.box((reach, thick, thick), (sx * (half_w + reach / 2 - 0.1), y, z), color, rot=(0, sx * -20, 0), bevel=0.06)
            k.box((thick, thick, z + 0.1), (sx * (half_w + reach - 0.15), y, (z + 0.1) / 2), color, bevel=0.06)


def _antennae(k, x0, y, z, color, tip, length=1.1):
    for sx in (-1, 1):
        k.box((0.1, 0.1, length), (sx * x0, y + 0.25, z + length / 2), color, rot=(-25, sx * 20, 0), bevel=0.03)
        k.sphere(0.16, (sx * (x0 + 0.2), y + 0.55, z + length * 0.95), tip)


def _wings(k, x0, y, z, L, W, color="#dff6ff", emit=0.35, tilt=20):
    """Two wing joints (bugwing_L / bugwing_R) at the back; each holds a translucent-looking pane and a vein."""
    for sx, nm in ((-1, "L"), (1, "R")):
        piv = k.joint("bugwing_" + nm, (sx * x0, y, z), props={"side": sx})
        px, py, pz = piv.at
        turn = (0, 0, sx * -tilt)
        k.sphere(1.0, (px + sx * L / 2, py - W * 0.3, pz), color, scale=(L / 2, W / 2, 0.05), emit=emit,
                 rough=0.2, rot=turn, joint=piv)                                                 # oval wing
        k.box((L * 0.85, 0.08, 0.07), (px + sx * L / 2, py - W * 0.3, pz + 0.05), "#7dd3fc", rot=turn,
              bevel=0.02, joint=piv)                                                             # vein


def beetle(k, cap=None, shell="#2fa84f", dots=None):
    dark = "#14532d" if not dots else "#111111"
    k.box((2.3, 3.0, 0.6), (0, -0.1, 0.75), "#1f2937", bevel=0.2)                          # belly
    k.sphere(1.45, (0, -0.25, 1.35), shell, scale=(0.95, 1.2, 0.62), rough=0.25)           # shell
    k.box((0.09, 3.2, 0.12), (0, -0.25, 2.25), dark, rot=(0, 0, 0), bevel=0.02)             # wing-case split
    if dots:
        for (x, y) in ((-0.7, 0.4), (0.7, 0.4), (-0.85, -0.7), (0.85, -0.7), (-0.4, -1.5), (0.4, -1.5), (0, 0.9)):
            k.sphere(0.28, (x, y - 0.25, 2.0 - 0.15 * abs(x)), "#111111", scale=(1, 1, 0.45), rough=0.3)
    k.box((1.5, 1.2, 1.15), (0, 1.7, 1.3), "#1f2937", bevel=0.3)                            # head
    _eyes(k, 0.42, 2.25, 1.55, r=0.3)
    k.box((0.5, 0.1, 0.12), (0, 2.32, 0.95), "#111111", bevel=0.03)                         # mouth
    _antennae(k, 0.35, 1.9, 1.85, "#111111", "#111111")
    _legs(k, "#111111", half_w=1.0, ys=(0.8, -0.1, -1.0), z=0.7)
    if cap:                                                                                 # the kid's cap
        k.box((1.3, 1.2, 0.45), (0, 1.65, 2.05), cap, bevel=0.15)
        k.box((1.2, 0.8, 0.12), (0, 2.4, 1.86), cap, bevel=0.04)


def ladybug(k, sash=False):
    beetle(k, shell="#e11d2e", dots=True)
    if sash:
        k.box((0.35, 0.12, 2.6), (0, 0.5, 1.75), "#facc15", rot=(55, 0, 90), bevel=0.04)


def firefly(k):
    k.box((1.3, 1.4, 1.1), (0, 0.4, 1.5), "#3f2a1d", bevel=0.3)                             # thorax
    k.box((1.15, 1.8, 1.0), (0, -1.1, 1.35), "#fde047", emit=3.0, bevel=0.35)               # glowing tail
    k.box((1.1, 1.0, 1.0), (0, 1.5, 1.6), "#1f2937", bevel=0.3)                             # head
    k.box((1.25, 0.5, 0.25), (0, 1.3, 2.15), "#ef4444", bevel=0.08)                         # red head shield
    _eyes(k, 0.32, 2.0, 1.65, r=0.26)
    _antennae(k, 0.25, 1.6, 2.0, "#111111", "#111111", length=1.0)
    _legs(k, "#111111", half_w=0.6, ys=(0.7, 0.2, -0.3), z=0.85, thick=0.16, reach=0.6)
    _wings(k, 0.35, 0.2, 2.1, 2.3, 1.3)


def cootie(k):
    k.sphere(1.0, (0, -0.1, 1.15), "#5fd13f", scale=(1.0, 1.2, 0.85), rough=0.4)            # round body
    for (x, y, z) in ((-0.55, -0.6, 1.7), (0.6, -0.2, 1.8), (0.0, -1.1, 1.3), (0.7, -0.9, 1.1)):
        k.sphere(0.22, (x, y, z), "#3c9a2a", scale=(1, 1, 0.5), rough=0.4)
    k.sphere(0.75, (0, 1.05, 1.4), "#7ee05a", rough=0.4)                                     # head
    _eyes(k, 0.3, 1.62, 1.55, r=0.3)
    k.box((0.45, 0.1, 0.1), (0, 1.78, 1.05), "#14532d", bevel=0.03)
    _antennae(k, 0.3, 1.05, 2.0, "#14532d", "#a3e635", length=0.9)
    _legs(k, "#14532d", half_w=0.85, ys=(0.6, -0.1, -0.8), z=0.6, thick=0.17, reach=0.7)


def queen(k):
    body, spot, dark = "#4fbf35", "#7c3aed", "#14532d"
    k.sphere(1.3, (0, -1.4, 1.5), body, scale=(1.0, 1.35, 0.8), rough=0.35)                 # abdomen
    k.box((2.1, 1.6, 1.6), (0, 0.4, 1.7), body, bevel=0.4)                                   # thorax
    for (x, y, z) in ((-0.7, -1.2, 2.3), (0.75, -1.8, 2.1), (0.1, -2.5, 1.8), (-0.9, -2.2, 1.3), (0.9, -0.7, 2.2)):
        k.sphere(0.3, (x, y, z), spot, scale=(1, 1, 0.5), rough=0.3)
    k.box((2.0, 1.7, 1.7), (0, 1.75, 2.35), "#5fd13f", bevel=0.45)                           # big head
    _eyes(k, 0.48, 2.6, 2.55, r=0.38, angry=True)
    k.box((1.0, 0.12, 0.2), (0, 2.66, 1.85), "#111111", bevel=0.04)                          # frown
    for sx in (-1, 1):                                                                       # mandibles
        k.box((0.25, 0.8, 0.25), (sx * 0.45, 2.75, 1.55), dark, rot=(0, 0, sx * 25), bevel=0.08)
    gold = "#facc15"
    k.box((1.5, 1.2, 0.3), (0, 1.75, 3.35), gold, bevel=0.08)                                # crown band
    for i, x in enumerate((-0.55, 0.0, 0.55)):
        k.cyl(0.22, 0.6, (x, 1.75 + (0.35 if i == 1 else 0.0), 3.75), gold, r2=0.02, sides=4, bevel=0.0)
        k.sphere(0.1, (x, 2.3, 3.4), ("#ef4444", "#3b82f6", "#ef4444")[i])
    _antennae(k, 0.55, 1.75, 3.3, dark, "#a3e635", length=1.3)
    _legs(k, dark, half_w=1.0, ys=(0.9, 0.0, -0.9), z=1.0, thick=0.3, reach=1.2)
    _wings(k, 0.6, -0.2, 2.6, 3.2, 1.8, color="#e9d5ff", emit=0.4, tilt=25)


def dog(k, coat="#c58a50", markings="#e8c79c", collar="#ef4444", chest=False, rig=False, face_rig=False):
    # Exact rest geometry of the native dog; the optional rig only adds joints above the same parts.
    def pivot(name, pos, parent, channel="dog_motion_joint"):
        return k.joint("dog_" + name, pos, parent, props={channel: name})
    def attach(part, joint):
        part.joint = joint
        return part
    body_pos=(0,0,1.55);head_pos=(0,1.10,2.1)
    if face_rig and not rig:raise ValueError('Dog face requires head rig')
    body=pivot('body',body_pos,None) if rig else None
    head=pivot('head',head_pos,body) if rig else None
    attach(k.box((1.3,2.6,1.2),(0,0,1.55),coat,bevel=.3),body)
    for ob in (k.box((1.15,1.1,1.05),(0,1.55,2.35),coat,bevel=.3),
               k.box((.7,.7,.5),(0,2.25,2.15),markings,bevel=.18),
               k.sphere(.16,(0,2.62,2.3),"#111111",rough=.3)):
        attach(ob,head)
    jp=(0,1.95,2.06);tp_face=(0,2.45,1.94)
    jaw=pivot('jaw',jp,head,'dog_face_joint') if face_rig else head
    tongue=pivot('tongue',tp_face,jaw,'dog_face_joint') if face_rig else head
    attach(k.box((.4,.04,.12),(0,2.6,1.98),"#7f1d1d",bevel=.03),jaw)
    attach(k.box((.3,.15,.32),(0,2.5,1.8),"#f472b6",bevel=.08),tongue)
    if face_rig:attach(k.box((.62,.6,.22),(0,2.17,1.93),markings,bevel=.1),jaw)
    for sx,side in ((-1,'left'),(1,'right')):
        eye_pos=(sx*.3,2.1,2.6)
        eye=pivot('eye_'+side,eye_pos,head,'dog_face_joint') if face_rig else head
        attach(k.sphere(.13,eye_pos,"#111111",rough=.2),eye)
        attach(k.sphere(.04,(sx*.27,2.21,2.65),"#ffffff",rough=.2),eye)
        ep=(sx*.62,1.4,2.78);ear=pivot('ear_'+side,ep,head) if rig else None
        attach(k.box((.3,.45,.7),(sx*.62,1.4,2.5),"#7c4a24",rot=(0,sx*-15,0),bevel=.1),ear)
        for y,which in ((.9,'front'),(-.9,'rear')):
            lp=(sx*.4,y,1.0);leg=pivot(which+'_'+side,lp,body) if rig else None
            attach(k.box((.38,.38,1.),(sx*.4,y,.5),coat,bevel=.1),leg)
            attach(k.box((.42,.5,.18),(sx*.4,y+.08,.09),markings,bevel=.06),leg)
    tp=(0,-1.25,1.95);tail=pivot('tail',tp,body) if rig else None
    attach(k.box((.22,.9,.22),(0,-1.6,2.2),coat,rot=(-40,0,0),bevel=.08),tail)
    if chest:attach(k.box((.82,.1,.74),(0,1.28,1.52),markings,bevel=.04),body)
    if collar!="none":attach(k.box((1.2,.2,.25),(0,1.,2.),collar,bevel=.06),body)


def gatekeeper(k, pose="down", red=False):
    """The maze's Gatekeeper (2026-11-20): a hunched stone giant, mossy, heavy brow, glowing eyes (cyan, or red when
    it hunts), a big nose (it sniffs) and arms so long the fists hang by its ankles. Kid-sized like the other
    creatures: about 7.3 tall at scale 1, so scale 3.5-4.5 makes it 26-33 studs (the maze walls are 36).
    pose: "down" (arms hanging), "reach" (both arms straight forward, hands open), "wide" (arms out to the sides,
    wall to wall). Build variants and swap them with show/hide to change pose or eye colour."""
    st, st2, moss = "#a2a6aa", "#b3b6b8", "#4f9a3f"
    eye = "#ff2a2a" if red else "#5ef2ff"
    dark = eye                                                         # cracks glow with the eyes (reads at night)
    for sx in (-1, 1):                                                                    # legs + feet
        k.box((1.2, 1.3, 2.4), (sx * 0.8, -0.1, 1.3), st, rough=0.9, bevel=0.12)
        k.box((1.5, 1.9, 0.6), (sx * 0.8, 0.15, 0.3), st2, rough=0.9, bevel=0.12)
        k.box((0.7, 0.12, 0.07), (sx * 0.8, 0.56, 1.6), dark, emit=2.5, rough=0.9, bevel=0.0)       # knee crack
    k.box((2.9, 1.5, 0.9), (0, -0.1, 2.9), st2, rough=0.9, bevel=0.15)                   # hips
    k.box((3.8, 2.1, 2.9), (0, 0.1, 4.7), st, rot=(10, 0, 0), rough=0.9, bevel=0.2)       # hunched torso
    k.box((1.6, 0.12, 0.08), (0.6, 1.2, 4.2), dark, rot=(10, 0, 20), emit=2.5, rough=0.9, bevel=0.0)    # cracks
    k.box((0.08, 0.12, 1.0), (-0.9, 1.2, 5.2), dark, rot=(10, 12, 0), emit=2.5, rough=0.9, bevel=0.0)
    for sx in (-1, 1):                                                                    # mossy shoulders
        k.box((1.5, 1.9, 0.5), (sx * 1.6, 0.0, 6.25), moss, rough=0.95, bevel=0.15)
    k.box((2.2, 2.0, 1.8), (0, 0.75, 6.8), st2, rough=0.9, bevel=0.2)                     # head
    k.box((2.4, 0.7, 0.55), (0, 1.75, 7.35), st, rough=0.9, bevel=0.12)                   # heavy brow
    for sx in (-1, 1):
        k.box((0.6, 0.12, 0.3), (sx * 0.5, 1.78, 6.95), eye, emit=9.0, rough=0.4, bevel=0.03)   # glowing eyes
    k.box((0.55, 0.7, 0.75), (0, 1.95, 6.55), st, rough=0.9, bevel=0.12)                  # big nose
    k.box((1.3, 0.12, 0.14), (0, 1.77, 6.0), "#2b2f36", rough=0.9, bevel=0.0)                  # stone mouth slit
    k.box((1.2, 1.4, 0.4), (0.2, 0.6, 7.85), moss, rough=0.95, bevel=0.12)                # moss on its head
    for sx, nm in ((-1, "L"), (1, "R")):                                                  # long arms on joints
        if pose == "reach":
            turn = (95, 0, sx * 6)
        elif pose == "wide":
            turn = (-15, sx * 95, 0)
        else:
            turn = (6, sx * 6, 0)
        piv = k.joint("gk_arm_" + nm, (sx * 2.35, 0.2, 6.0), rot=turn)
        px, py, pz = piv.at
        for size, (x, y, z), color, extra in (
                ((1.1, 1.1, 2.8), (0, 0, -1.4), st, {"bevel": 0.12}),                  # upper arm
                ((1.2, 1.2, 2.6), (0, 0.05, -4.0), st2, {"bevel": 0.12}),              # forearm
                ((1.6, 1.4, 1.3), (0, 0.1, -5.9), st, {"bevel": 0.15}),                # big hand
                ((0.35, 0.4, 0.8), (-0.5, 0.55, -6.7), st2, {"bevel": 0.06}),          # fingers
                ((0.35, 0.4, 0.8), (0.0, 0.6, -6.75), st2, {"bevel": 0.06}),
                ((0.35, 0.4, 0.8), (0.5, 0.55, -6.7), st2, {"bevel": 0.06}),
                ((0.6, 0.12, 0.07), (0.1, 0.6, -2.6), dark, {"emit": 2.5, "bevel": 0.0})):  # elbow crack
            k.box(size, (px + x, py + y, pz + z), color, rough=0.9, joint=piv, **extra)


def describe(style_spec, dog_rig=False, dog_face_rig=False):
    """Validate a plan style string and return the creature it names."""
    style, _, arg = str(style_spec).partition(":")
    k = Creature(style)
    if style == "beetle":
        beetle(k, cap=arg or None)
    elif style == "ladybug":
        ladybug(k, sash=(arg == "sash"))
    elif style == "firefly":
        firefly(k)
    elif style == "cootie":
        cootie(k)
    elif style == "queen":
        queen(k)
    elif style == "dog":
        if arg:
            opts = arg.split(":")
            colour = lambda v: re.fullmatch(r"#[0-9a-fA-F]{6}", v)
            if (len(opts) not in (3, 4) or not all(map(colour, opts[:2])) or (opts[2] != "none" and not colour(opts[2]))
                    or (len(opts) == 4 and opts[3] != "chest")):
                raise ValueError("dog style must be dog:#coat:#markings:#collar-or-none[:chest]")
            dog(k, opts[0], opts[1], opts[2], chest=len(opts) == 4, rig=dog_rig, face_rig=dog_face_rig)
        else:
            dog(k, rig=dog_rig, face_rig=dog_face_rig)
    elif style == "gatekeeper":
        opts = arg.split(":") if arg else []
        gatekeeper(k, pose=next((o for o in opts if o in ("down", "reach", "wide")), "down"), red="red" in opts)
    else:
        raise ValueError("unknown creature style %r" % style_spec)
    return k


def is_creature(style_spec):
    return str(style_spec).partition(":")[0] in STYLES
