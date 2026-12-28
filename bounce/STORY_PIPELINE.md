# Native scene authoring

Production authority: [Production Workflow](../STUDIO_PROGRESSIVE_WORKFLOW.md). Apply these specialist methods within the registered production design. Candidate preparation and diagnostic evidence do not authorize film release.

Use [Production Workflow](../STUDIO_PROGRESSIVE_WORKFLOW.md) and the creative score for production. This guide documents native scene payloads and isolated diagnostic fixtures, not a film launcher. Style, rhythm, captions, music and extras are chosen according to the material.

## 0d. Making and keeping new sets

Design the place against the source and actual cast first. Compare the catalog with original construction or adaptation; select only a matching set. For measured built locations, author `kind: architecture` with the [Environment Atelier](../docs/worlds.md), compile using `studio_tools.py world-inspect --recipe RECIPE.json` and publish with `tools world RECIPE.json`. Fit the openings, trims, materials, support assemblies, managed graphics and routes before staging; static mounts carry exact revisions. Moving items and changing screens remain named beat props. For specialized geometry not covered by declarative recipes, trusted native set builders also support the following construction path:

1. Create `roblox_adapter/stages/setlib/<name>.py` with `build(rng, lk)`. Use the helpers from `sets.py` and `sets_school.py`:
   - `Batch` boxes;
   - `grass_mat` / `concrete_mat` / `asphalt_mat` and `checker_mat`;
   - `text`, `place(model_id, ..., occ=True)` for free-standing props;
   - `cutaway(...)` for indoor walls;
   - `school_bus`.
   Model `roblox_adapter/stages/setlib/north_pole.py` on these. Actors stand around the origin and the camera comes from +y: keep
   that side clear.
2. Write `roblox_adapter/stages/setlib/<name>.json` with use, look, surface, stage, lanes and spots (copy `north_pole.json`).
3. Check every catalogue model with `tools/model_preview.py` before using it, since many are broken.
4. Run `SET=<name> python bounce/run.py bounce/scenes/settest.py --sheet-only --out <tmp>` and look at the 6
   stills: full background, no camera inside props, no empty sky or void.
5. Keep it. It is now in the catalogue for every future video.

Saved sets: `north_pole` (Santa's Workshop, snow, tree, sleigh, reindeer).

## 0e. Characters

`python make_video.py cast` lists every character (picture: `assets/cast_lineup.jpg`). 33 come bundled, in real
catalogue clothing:
- **Kids:** red (Leo), mia, jax, nora, theo, zoe, ben, kai, lily, remy, tess, skye, rosa, milo, ivy, dex.
- **Adults:** mom, dad, dad_rain, teacher, principal, lunchlady, mayor, grandma, doctor, doctor_suit, fogg, gary,
  pizza_guy.
- **Christmas:** santa, mrsclaus, and the elves pip and holly.

To add a character: `python new_character.py` (see CHARACTERS.md).

## 1. Script

Interpret the protected script in Understand, then establish each location and performance in Previsualize and Engineer.

## 2. Voice and timings

```
python production_studio.py audio voice <name> --target <seconds>
```

This makes `audio/vo_raw.*` (if there is none yet), tightens pauses, speeds the voice to the target length and force-aligns every word into `timings.json`.

## 3. Native scene payloads

The registered creative score compiles the native `plan.json` payload with beats, sets, marks and actions. `bounce/tools/plan_story.py` is the internal scene compiler. Native builder code is useful for controlled authoring diagnostics; do not replace the registered production with a hand-written film launcher.

### Segments on sets

`SEGMENTS = [(name, t0, t1, set_name, builder), ...]`. Each segment is one place and one beat group (0.9-8 s),
built fresh: actors, moves, shots and extras. Times in builders are absolute video seconds; `L(t)` makes them local.

### Sets (roblox_adapter/stages/sets.py + roblox_adapter/stages/sets_school.py; metadata in roblox_adapter/stages/setinfo.py)

| set | use it for | surface | ambience |
|---|---|---|---|
| `school_hall` | inside school, lockers, between classes, running, fire drill | tile | hallway murmur |
| `school_hall_night` | same hallway after hours (lights off, moonlight, exit signs) | tile | hallway murmur |
| `cafeteria` | lunch, lunch lady, food | tile | hallway murmur |
| `school_front` | walking to school, sidewalk, bus, outside the school, street | concrete | street |
| `driveway` | home: house, front yard, driveway, mornings, family | concrete/grass | suburb |
| `bedroom` | at home inside, mirror, getting ready, alone | wood/carpet | house |
| `park` | park, playground, weekend | grass/path | park |
| `baseplate` / `baseplate_night` | abstract Roblox world, rule explainers | grass | park / night |

- Coordinates are in studs. Actors stay near the origin, inside `setinfo.get(set)["stage"]`. The default camera sits
  on the +y side.
- In `school_front` the road and the school are behind the actors (−y). In `school_hall` the hallway runs along x,
  with lockers at y = ±7.7.
- Indoor sets cut away any wall the camera is behind, so every shot angle works inside.

### Background life (moves/crowd.py)

```python
life(S, walkers=4, groups=2, seed=11, keep_out=(x0, y0, x1, y1))   # helper in story.py
crowd.walkers(S, 0, S.duration, n=8, gait="scurry", speed=7.0)     # fire drill
```

- Walkers use the set's lanes. Front-lane walkers start away from the action and walk away from it, so they never
  block the hero.
- Groups idle at the set's spots: they breathe, look around and gesture.
- Use a different seed per segment.

### Prop library

Choose an installed or manufactured prop by actual geometry, function and content. Native physical stock props live in `roblox_adapter/stages/proplib.py` and `roblox_adapter/stages/propinfo.py`; authored content-bearing props use the managed registry and `VISUAL_FABRICATION.md`. A rectangle or decorative color is not a substitute for a written document, recognizable photograph, map, ticket or display.

- Place: `"props": [{"prop": "cookie_jar", "on": "dining_table", "x": 2}]` (sits on the table top) or
  `{"prop": "lamp_broken", "name": "lamp", "pos": [x, y, z], "yaw": 25}`. `name` is the word the line uses.
- Hold: `{"who": "leo", "do": "hold", "item": "controller", "at": "w2", "until": "w9"}` puts it in the right hand
  with the classic Roblox tool hold (arm out front). `"arm": "down"` keeps the arm at the side.
- Frame it: a shot `"on": ["leo", "prop:controller"]` or `"on": "prop:night-lights"`. `check` fails a prop the line
  names that is never clearly in frame (PROP).
- Have: controller, mug, knife, soda, toothbrush, remote, cookie, pizza_slice, tray (hand);
  lamp, lamp_broken, mud, cookie_jar, plates_broken, plate_stack, pizza_box, nest, night_light,
  console (TV + game), skateboard, bike, swing_set, bleachers, stairs (placed).
- Author the prop: choose native construction, sculpt/Blender, compatible managed geometry or `visual fabricate-prop`; publish and inspect dimensions, surfaces, anchors and actual consumer. Use measured attachments for held fabricated objects, not a new hardcoded prop builder.
- Keep props off walls by ~0.8 studs (the wall is thick) and above rugs (z 0.1).

### Using the set: actions

Characters use the furniture and do the thing the line says, instead of standing in a line-up:

| verb | plan.json | notes |
|---|---|---|
| sit | `{"do": "sit", "on": "chair3"}` | seats in `roblox_adapter/stages/propinfo.py` SEATS: dining_room chair1-5 (behind the table), park bench1-4, school_front bench, bedroom bed (edge); `"floor"`; `"swing1"`/`"swing2"` on a swing_set prop in the beat (hands go up on the chains) |
| stand | `{"do": "stand"}` | gets up from sitting |
| lie / sleep | `{"do": "sleep", "on": "bed"}` or `{"do": "lie", "x", "y", "z", "yaw"}` | on the back; sleep adds the closed-eye `sleep` face and breathing |
| eat | `{"do": "eat", "item": "cookie", "until": "w9"}` | hand to mouth, repeated |
| ride | `{"do": "ride", "to": [x, y], "until": "w9"}` | pedals a library bike that follows him |
| give | `{"do": "give", "to": "mia", "item": "pizza_slice"}` | they turn to each other, the item changes hands |
| hold | `{"do": "hold", "item": "controller"}` | classic Roblox tool hold (see Prop library) |

Also automatic now: everyone in a beat gets a small always-on drift (no statues between actions), and a held
reaction `pose` relaxes back to rest after ~1.6 s unless the next action comes first (`"keep": true` holds it,
`"hold": s` changes the time). New face: `sleep`. Test them with
`SET=dining_room|bedroom|park python bounce/run.py bounce/scenes/actiontest.py --fps 24 --sheet-only`.

### Moving props

`bus_pass(S, t_mid)` drives a school bus along the road behind the action, with its sound. Any converted Roblox
model can be a prop: `S.props.append(dict(kind="model", id=..., pos=..., yaw=..., path=[(t, x, y, yaw), ...]))`.
Preview models with `python bounce/tools/model_preview.py out.png <id> ...`; the catalogue is in
`assets/models/*/model.json`.

### Sound in the story

Only the accents go in the story: `sfx(S, t, "sparkle" | "ding" | "boing" | "rise" | "thud" | "fire_alarm", gain, dur=None)`.

Footsteps, falls, landings, cloth, whooshes at place changes and ambience are automatic (`tools/foley.py`). They
come from the baked events (`step`, `impact`, `land`, `takeoff`, `flop`, `up`, `sit`), the surface under each
actor and the distance to the camera.

### Automatic protections (built in, nothing to write)

- **Cutaways:** inside rooms, any wall (with everything mounted on it) and the ceiling are hidden on frames where
  the camera is behind them. Floors and ceilings run past the walls, so wide shots never see the void.
- **Occluders:** free-standing props (tables, benches, lamps, bins, vending machines; `place(..., occ=True)`) are
  hidden on frames where they stand between the camera and the shot's subject.
- **Extras:** an extra within 5.5 studs of the lens, or inside the view, nearer than the subject and within
  10 studs, is hidden for those frames (`anim._hide_blocking_extras`). Foley skips hidden extras.
- **First frame:** a segment's first shot is clamped to t = 0, so frame 1 never shows the default camera.

### Plan features

- **Turkeys / creatures:** `"turkeys": [{"id", "at": [x, y, yaw] | actor, "walk": [["w4", x, y]], "speed",
  "pecks": ["w9"], "z", "trail": actor}]`. Verbs `turkey` (the person poofs into it) and `unturkey` (they pop back).
  `trail` glues the creature to an actor's path, which is how the hook's poof-mid-sprint works.
- **Spot shots:** `"on": {"x", "y", "yaw"}` frames a place or creature (an invisible stand-in). Spot shots are never
  "close".
- **Box props:** `"props": [{"pos", "size", "color"}]` only where a plain geometric form actually expresses the intended object; content-bearing carriers use a published fabricated prop.
- **`loop` verb:** a repeated arm motion (sharpening, stirring).
- **Moving props hide per frame** whenever they would block the lens or the subject (`sets.MOVERS`), like extras.
- **Extras never wear a cast member's avatar.**
- **Saved sets now:** north_pole, dining_room (Thanksgiving table with the ham). The bedroom has a beanbag.

### Follower crowds

`"followers": [{"leader": "jax", "n": 28, "cols": 4, "gap": 2.2, "back": 2.6, "row": 2.3, "gait": "walk"|"run",
"appear": "w13", "appear_step": 0.03, "leave": "w14", "leave_step": 0.07, "loop": "scrub", "loop_at": "w5"}]`.

- A block of extras stands behind the leader. They walk where he walks, pop in on a cue (`appear`), copy an action
  (`loop`), or turn around one by one and leave (`leave`).
- Keep n at 40 or fewer per beat (render time). A high wide shot sells "hundreds".
- Pigeons: a turkey with `"style": "pigeon", "scale": 0.35`.

### Translated versions (dubs)

1. Make `bounce/clips/<name>_<lang>/beats_<lang>.json`: a list with the translation of every plan.json beat, in the
   same order. Translate per beat. Keep it tight, because Spanish runs about 25 % longer when spoken.
2. Record the translated narration (same narrator) to `audio/vo_raw.mp3`, or let `make_video.py dub` make it.
3. Run `python bounce/tools/dub.py bounce/clips/<name> bounce/clips/<name>_<lang> --lang es --retime --target <s>`.
   This tightens pauses, applies a mild speed-up, times every word with faster-whisper, and re-stages the plan on
   the new words (every "wN" maps to the matching translated word).
4. Prepare the translated script as a new authorized production, then follow the production workflow. Captions come out in the new language
   (Fredoka covers accents, and ¿ ¡ are stripped).

Without `--retime`, dub.py keeps the original frames and squeezes the dub into the original cuts. Only use that when
the translation runs within about 15 % of the original length.

### Selfie and weight controls

- **No phasing (rule):** nothing may pop in or out mid-shot. Extras, occluding props and moving creatures that
  would block a shot are hidden for that WHOLE shot, so changes only happen on cuts (`fr["cut"]` in the bake,
  `sets.precompute_shot_hides`). Story-driven pop-ins (poofs, appear) still use a sparkle so they read as magic.
- **Line of sight:** every plan shot checks whether another cast member stands between the lens and the subject
  and rotates the angle (+-45, +-90, +-135 degrees) until it's clear. Facing pairs never show the back of a head.
- **Verbs:**
  - `sink` (`to` depth in studs, or `by`): heavy characters sink into the floor. A 4th value in `place` starts them
    already sunk.
  - For a selfie in a new production, stage an authored arm pose and managed fabricated device with appropriate display and photographic identity; use the supported native action/attachment routes.
  - `photo` (camera to the eye, flash; the `target` rises by `lift`).
- **Characters:** 26 in catalogue clothing. New this video: remy, tess, skye, rosa, milo, ivy, dex. Milo, ivy and dex
  also join the crowd pool. Reuse a few familiar faces per video, but give every new story its own leads.

### Hand props and belly

- Use a registered fabricated device for a phone, with a named `props` placement, measured compatible `motion.attachments`, an authored pose and the actual canonical `display_tracks` when changing information is shown. For physical stock hand tools use the supported native hold route. To create an image of the actual cast use `visual photograph` and publish the resulting image as a surface resource.
- Belly: `sink` also sets a girth (sink depth / 2.6, so full at 2.6 studs), and the renderer widens a copy of the
  torso (same shirt texture) to match. It slims back down as the character rises. Limbs and head are untouched.

- **Holes (rule):** nobody may go into the floor invisibly. Anyone below floor level stands in a visible pit
  (a dark hole and cracked chunks around the rim). It follows them and grows with depth.

### Creature and flight operations

Built for the "cooties" video; reusable for any creature or transformation premise.

- **Bug stages on a person** (rendered on their own body): `{"who": "lily", "do": "bug", "to": 1|2|3, "dur"}`.
  0-1: green spots climb from the left arm over the torso and legs to the head (over `dur`, default 0.9 s);
  2: antennae pop out; 3: buzzing wings. `{"do": "cure"}` clears everything at once (sparkle) and lands a flyer.
  Start a beat already infected with `"bugs": {"lily": 2}`.
- **Flying:** `{"do": "fly", "h": 5}` hovers at that height with a buzz bob; `{"do": "land"}`. Start a beat in
  the air with `"flying": {"fogg": 5}`. Pair with bug stage 3 for wings.
- **Bug creatures** (`roblox_adapter/creatures.py`), through the turkey system (`"turkeys": [...]` + `turkey`/`unturkey`
  verbs to poof a person into one and back): styles `beetle` (`"beetle:#ef4444"` = wearing a cap in that colour),
  `ladybug` (`"ladybug:sash"` = the mayor), `firefly` (glowing tail, flapping wings; use `"z"` or `"hover"`),
  `cootie` (small bug; scale 0.3-0.5 for swarms), `queen` (the Cootie Queen, scale 3.5-4.5). Extra keys:
  `"z_keys": [["w3", -14], ["w5", 0]]` (rise out of the ground / dive), `"scale_keys": [["w9", 1], ["w11", 0.2]]`
  (shrink / grow), `"hover": 0.3` (bob). Wings flap automatically.
- **New verbs:** `hug` (`"to"`), `high_five` (`"to"`, slap + sparkle), `draw` (`"on"` a person, marker in hand,
  small circles; pair with `cure` on the target), `scoop` (`"target"`: lifts a person into his arms).
- **New props:** marker, pool_noodle, oven_mitt, mailbag (hand); microphone, soccer_ball, cereal_bowl, wedding_arch,
  rocking_chair, sandbox, slide, jungle_gym, exam_bed, medical_cabinet (placed).
- **New sets:** `playground` (night by default; sandbox at (0, -10) right behind the stage, slide, jungle gym,
  swings, fence, lamps; `"look": "day"` for daytime) and `doctor_office` (exam bed, cabinet, eye and height charts).
- **New cast:** grandma, doctor, fogg (Mr. Fogg the mailman).
- **Checks:** `picture_words.json` knows spots, antennae, wings, beetle, ladybug, firefly, bug/cooties, queen,
  marker, draw, high-five, fly, sandbox, doctor, wedding, noodles, mitts, tv, announcements, soccer, breakfast.
- **Tests:** `python bounce/run.py bounce/scenes/bugtest.py --fps 24 --sheet-only` (stages + every bug);
  `ONLY=marker,sandbox python bounce/run.py bounce/scenes/proptest.py --fps 24 --sheet-only` (any props).

### Maze kit: maze sets, the Gatekeeper, moving walls

Built for "the maze". Shared pieces live in `roblox_adapter/stages/maze_kit.py` (36-stud block-stone
walls with ivy, a real random grid maze, lanterns, moon fills, houses, the tiny door wall).
- **Sets** (all saved in `roblox_adapter/stages/setlib/`):
  - `maze_gate`: the town plaza at the great gate. Start line at y -6. Looks day, `dusk`, night.
  - `maze_hall`: a long hall along y, 20 wide, with corners at left y -36..-24 and right y 20..32. Night by default.
    The side walls are cutaways.
  - `maze_deadend`: the hall stops at the outer wall, which holds the tiny door and a NO RUNNING plaque.
  - `maze_exit`: outside the wall at sunrise (dusk look), with a pizza shop. Its open window at x 11..17 shows a
    person standing at (14, -3.6).
  - `maze_aerial`: the town ringed by the maze.
  - `map_room`: desk (`"on": "desk"`), seat `chair`, map stacks.
- **New look** `dusk`: an orange-pink sky and a low warm sun (LOOKS in sets.py). Any look can now set `sky` and
  `clouds` colour stops.
- **The Gatekeeper**: creature style `gatekeeper[:reach|:wide][:red]` in a beat's `turkeys`.
  - Use scale 3.2, which makes it about 23 studs tall and fits a 20-wide hall. At scale 4 its arms vanish into the
    walls.
  - To change pose or eye colour, swap variants with show/hide.
  - `walk` moves it; `pecks` makes it lean down (the sniff).
  - Frame it with spot shots (`"on": {"x", "y"}`) or on the kid with the giant behind. Never use `wide` on the
    giant box from the side: the camera ends up inside a wall.
- **Props**:
  - `maze_door`: a gate leaf. It slides from x ±10.6 to ±3.7 at y -15.5.
  - `maze_slab`: a moving wall segment.
  - `door_leaf`: hinged at its x 0 edge. Swing it with a path yaw of -100.
  - The rest: `statue_broken`, `puddle`, `fallen_slab`, `pizza_box_open` (hand), `finish_ribbon`.
  - Every prop takes a `path` of `[t, x, y, yaw, z, pitch]`. Use it for throws, slides and swings.
- **Verb** `rock_race`: `{"to": [x, y], "dur": 3}`. The person sits in a rocking chair that rocks itself along.
- **Aerial**: add a beat `"frames": [{"name": "maze_ring", "pos": [0, 0, 0], "size": [470, 470, 36]}]`. It is an
  invisible framing box. Shoot it with `{"on": "prop:maze_ring", "size": "wide", "height": "top"}`.
- **Cast**: `gary` (long grey beard) and `pizza_guy` (red cap, beard).
- **Test**: `python bounce/run.py bounce/scenes/gktest.py ...` renders the Gatekeeper.

## 4. Native production consumption

The Studio production controller compiles the source-bound score and exact requirement bindings into native scene plans. The script renderer is a controlled internal worker, not a production launcher. Use the [Production Workflow](../STUDIO_PROGRESSIVE_WORKFLOW.md) to rehearse, preview, elevate, render, review and release. Diagnostic native scene tools remain available without acceptance authority.

## 6. Native assets

| path | what |
|---|---|
| `assets/sfx/` | 141 sounds: CC0 Kenney packs and BigSoundBank. See `LICENSES.md`; rebuild with `tools/build_sfx_lib.py`. |
| `assets/fonts/Fredoka-var.ttf` | Caption font (OFL, Google Fonts). |
| `bounce/clips/<name>/audio/music.(wav|mp3)` | Optional authorized instrumental; choose its role in the production sound design. No music is compulsory. |

## 7. Translated production

Use the translated-source preparation described above only for a new authorized script or hybrid production. Register the translated words, narration, actual timing and any protected source constraints. Validate retimed staging and follow the complete production workflow from UNDERSTAND through ACCEPT. The dub helper prepares staging and audio inputs; it cannot approve or release a film.

### Native architectural and fabricated scene consumers

Author the place using measured structural assemblies, real openings, materials, mounted graphic carriers, supports and functional zones in `ENVIRONMENT_ATELIER.md`. If static source views support reconstruction, estimate and fit reviewed surface candidates before publishing the ordinary set. Place original content-bearing managed props through native scene placement or compatible attachments; use named architectural mounts for embedded authored text/images in creative scores. The score binds exact revision, instance, canonical interval and content; use `VISUAL_FABRICATION.md` for graphics and display recipes. Use the native managed fabrication route for content-bearing physical objects.
