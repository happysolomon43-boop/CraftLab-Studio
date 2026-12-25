# Portrait Composer

Production authority: [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md). Apply these specialist methods within the registered production design. Candidate preparation and diagnostic evidence do not authorize film release.

Portrait Composer is the facial artwork and performance layer of Character Atelier. A managed identity uses the existing two facial texture nodes and canonical facial timeline on a native body or a compatible calibrated Starter foundation. The personal studio includes the complete private HD face collection. The asset-excluded distribution does not contain that collection, extracted crops, review images or private palettes.

## Select artwork

```bash
python character_studio.py face-list --mood happy --style ink
python character_studio.py face-list --capability lip_sync --intensity 3
python character_studio.py face-inspect face_classic_roblox_face_6e3b17792cba
python character_studio.py face-preview face_classic_roblox_face_6e3b17792cba ../face_preview.png
python character_studio.py face-audit
python character_studio.py face-audit --dynamic
```

The catalog is organized by visual expression family, discrete visual intensity (1 subtle to 4 emphatic), style, eye shape, eyebrow relationship, mouth design, accents and capability. These are descriptive visual judgments, not inferred real emotions or calibrated numeric emotion measurements. Crop boxes are source-image pixels, top-left origin; all source and component SHA-256 hashes are verified. Feature groups that cannot safely separate are retained intact. `lower_face` identifies a grouped feature region, not an independent speech mouth.

## Prepare a managed identity

Choose a full expressive family:

```json
{"kind":"identity","identity":"performer","version":1,"base":"ben","atelier":{"body_style":"custom","portrait":"classic_ink"}}
```

The `classic_ink` palette uses actual reviewed originals at explicit strength slots across every nonblank native mood family. Strengths select discrete variants; they do not continuously morph facial geometry. A missing strength selects the nearest declared slot (lower slot wins ties). Strength zero selects the base face, and `blank` suppresses the decal unless an explicitly prepared face overrides it.

For another artistic style, select the exact original and explicitly choose suitable variations:

```json
{
  "kind":"identity","identity":"performer","version":2,"base":"ben",
  "atelier": {
    "body_style":"custom",
    "portrait": {
      "collection":"hd_faces",
      "face":"face_classic_roblox_face_6e3b17792cba",
      "resolution":1024,
      "expressions": {
        "happy":{"2":"face_friendly_grin_d4d16217a5d0","4":"face_cheerful_grin_9bf95545c6cc"},
        "sad":"face_sad_a60cd11f5e52"
      },
      "additional_faces":["face_aghast_18f519e97825"]
    }
  }
}
```

Save the recipe and run `python character_studio.py build RECIPE.json`. Cast the resulting managed identity normally. Any registered face ID may be used as the base, an explicitly mapped variant or an additional prepared face. Unmapped moods retain the base rather than silently importing an unrelated aesthetic. The identity binds source/feature hashes and generated layers; outfit variants retain the same identity. Choose a new version to change facial resources. Supported square layer resolutions: 384, 512, 768, 1024, 1280, 2000, 2048 and 2280. Original files remain at their supplied resolutions. The generated layer budget bounds the number of distinct source faces times the selected resolution squared; select only needed faces per identity. The full catalog stays available independently of a particular identity.

## Direct performance

Use ordinary `facial` keys within a placed managed actor's native beat. Times are beat-local seconds or supported word anchors. Emotion/strength, blink, gaze and viseme have the same semantics as native facial tracks. `face_asset` is an optional discrete selection of an ID prepared on the current identity; `auto` restores mood/strength mapping. For example:

```json
{"hero":[{"at":0,"emotion":"happy","strength":0.5,"blink":0},{"at":0.3,"gaze":1},{"at":0.6,"blink":1,"viseme":"a"},{"at":0.9,"blink":0,"viseme":"rest"},{"at":1.1,"face_asset":"face_aghast_18f519e97825"},{"at":1.6,"face_asset":"auto","emotion":"sad","strength":1}]}
```

Only use explicit face IDs present in the prepared identity. Explicit selections persist within the beat until another selection or `auto`. Use the existing phoneme/dialogue scheduling path instead of competing explicit viseme keys when using phoneme timing. Facial control availability is per artwork, not per mood. The director must inspect the selected face's capabilities before relying on visible movement.

### Direct thought, not expression counts

Prepare a coherent neutral face and only the expression variants needed for the actor's arc. Compare eye/mouth drawing style and identity at actual camera size; reject a variant that looks like a different person. Strength curves select discrete artwork slots: inspect each visible change, choose the crossing time deliberately, hold a suitable slot when a ramp flickers, and coordinate head/posture or blink where the transition benefits. Do not imply continuous brow or muscle deformation. Hard swaps can sharpen comedy or shock; restrained scenes may need a single held expression.

Assign gaze an intention and target: attending, avoiding, checking a reaction, anticipating or changing focus. Use bounded gaze and head direction together; choose lead/lag and duration from the actor's attention, not a fixed frame offset. Place blinks at useful attentional transitions or physiological pauses; sustained eye contact or a held blink-free interval may serve tension. Inspect the actual supported eye artwork, not assumed pupil controls.

For dialogue, align visemes to the speaking actor's reviewed phonemes; let sentence stress, hesitation, silence and interrupted phrases guide head/body and upper-face choices. Separate silent thought from speaking. Before/after speech, direct preparation and response where visible. For a masked, obscured or nonhuman role choose the appropriate actual control route; never use obscurity to hide an unmet required expression. Review continuous encoded performance for identity, mouth timing, expression jumps, gaze and restraint.

## Compatibility

- **Layered:** source eyes and a safe independent mouth envelope. Source rest artwork, measured eye-shape blinking and compatible gaze, native stylized visemes.
- **Eyes only:** compatible isolated eye artwork; original mouth remains unchanged throughout speech. Appropriate for many distinctive mouths, teeth, lipstick, accessories or nonhuman designs.
- **Mouth only:** original upper-face art stays unchanged; compatible speech uses existing native visemes within the reviewed mouth envelope.
- **Whole face:** retain the original texture exactly at rest and during unsupported blink/gaze/viseme requests. Emotion/intensity and explicit prepared-face selections still support whole-face swaps. This is appropriate for fused features, complex makeup/decoration and special graphic designs.

The brows, accents, eyewear, scars and other fixed artwork are retained. Brow variation comes from discrete authored expressions; there is no independent continuously animated eyebrow channel. Gaze is bounded stylized horizontal translation of isolated eye-shaped artwork, not independent pupil tracking. Closed blinks compress compatible source eye artwork. Speech substitutes the existing native mouth shapes only where reviewed; it is stylized viseme animation, not an exact drawing of each original face speaking. For incompatible channels the composer keeps the source feature, not a guessed replacement. Review source style, intensity changes, authored transitions and timing in playback. The creative context and production inventory expose all registered face IDs, feature modes and prepared identity capabilities.

## Acceptance and rights

`face-preview` shows actual 2D decal composition, not a 3D render. `face-audit` validates source pixels and extracted crops. Add `--dynamic` for complete 384-pixel composition checks of rest pixels, visible supported controls and upper/lower layer separation. Validate actual Blender UV placement, alpha compositing, texture filtering, material colour, animated facial readability and dialogue timing on each selected body. Starter foundations additionally require their real calibration, anatomy and face UV evidence. No 2D review alone establishes that every rig renders correctly. Keep original and derived private assets in the personal edition only; do not redistribute them without appropriate rights.

### Animated production

Native production composes independent eye and mouth layers on the host, including subtle clock-bound silent mouth deformation and explicitly authored speech visemes. Static and partial source artwork remains available for reference, but cannot silently satisfy the animated production contract. Prepare a fully layered portrait for the intended expression. Check actual encoded mouth, gaze, blink and expression changes in picture review.

### Facial artwork versus in-world imagery

A prepared layered face supplies the actor's visible performance, not a standalone group photograph or promotional portrait. To depict the same character on a physical photograph or display, use native photographic authoring with the registered identity and wardrobe, review and publish the image, and consume it through `VISUAL_FABRICATION.md`. Maintain the distinction between supplied source imagery, designed illustration and actual documentary evidence.
