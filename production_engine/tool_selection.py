"""Match production requirements to installed studio workflows and bind native review evidence."""
from collections import defaultdict
from pathlib import Path
import math
import shutil
import subprocess

from reference_engine.common import B, ROOT, digest, read, run, write

# Preference order is specific to the requirement. A candidate is eligible only
# when its entire input contract is satisfied. These names are guidance, not dispatch.
WORKFLOWS = {
    'identity': (
        ('reuse-character', ('reviewed_matching_identity',)),
        ('visual sculpt-rig', ('rights','rig_sculpt_recipe','weights','blender')),
        ('visual foundation-edit', ('rights','foundation_recipe','mapped_mesh')),
        ('visual native-foundation-retopo', ('rights','native_mesh','native_retopology_recipe','blender')),
        ('visual native-foundation-rig', ('rights','native_mesh','authored_skeleton','blender')),
        ('character_studio build', ('native_base', 'identity_description')),
        ('visual import-character', ('rights', 'mesh', 'rig_mapping')),
    ),
    'face': (
        ('native facial timeline', ('layered_face', 'reviewed_expression')),
        ('Portrait Composer', ('reviewed_portrait', 'compatible_foundation', 'reviewed_expression')),
        ('rig-phonemes', ('rig_action', 'shape_mapping', 'reviewed_phonemes')),
    ),
    'motion': (
        ('native action', ('known_step_or_gesture',)),
        ('apply-motion', ('reviewed_landmarks', 'placed_character')),
        ('tracked-pose → apply-motion', ('role_track', 'local_pose_model', 'source_frames', 'placed_character')),
        ('apply-rig', ('reviewed_rig', 'reviewed_action', 'placed_character')),
    ),
    'grounding': (
        ('native action', ('known_step_or_gesture', 'clear_ground')),
        ('apply-route', ('reviewed_route', 'placed_character')),
        ('refine-motion → apply-motion', ('reviewed_landmarks', 'foot_intervals', 'placed_character')),
    ),
    'contact': (
        ('native held attachment', ('native_grip', 'registered_prop', 'reviewed_target')),
        ('Contact Craft', ('reviewed_anchors', 'reviewed_targets', 'placed_character')),
        ('articulated-contact', ('reviewed_landmarks', 'joint_mapping', 'reviewed_targets')),
    ),
    'wardrobe': (
        ('reuse-character outfit', ('matching_reviewed_outfit',)),
        ('character_studio build', ('managed_identity', 'wardrobe_description')),
        ('fit-garment-sequence', ('body_poses', 'garment_mesh', 'visible_deformation')),
        ('visual surface-fit', ('body_surface','garment_mesh','surface_fit_recipe')),
        ('visual native-garment-bake', ('native_scene','garment_mesh','body_surface','garment_bake_recipe','blender')),
    ),
    'set': (
        ('reuse-set', ('matching_registered_set',)),
        ('world', ('layout_recipe',)),
        ('world-inspect', ('architecture_recipe',)),
        ('world-reconstruct', ('static_source_shot', 'estimated_scene_span')),
        ('world-fit', ('reviewed_reconstruction', 'architecture_recipe', 'measured_alignment')),
        ('texture-atlas', ('calibrated_views', 'surface_mesh', 'rights')),
    ),
    'prop': (
        ('visual fabricate-prop', ('rights','fabrication_recipe','surface_geometry')),
        ('visual sculpt', ('rights','mesh','sculpt_recipe')),
        ('visual foundation-edit', ('rights','foundation_recipe','mapped_mesh')),
        ('visual native-foundation-retopo', ('rights','native_mesh','native_retopology_recipe','blender')),
        ('visual native-foundation-rig', ('rights','native_mesh','authored_skeleton','blender')),
        ('visual sculpt-assembly', ('rights','component_meshes','joint_mapping','sculpt_recipe')),
        ('visual native-sculpt', ('rights','native_mesh','native_edit_recipe','blender')),
        ('reuse-prop', ('matching_registered_prop',)),
        ('visual model', ('shape_recipe',)),
        ('hull', ('calibrated_silhouettes', 'rights')),
    ),
    'fabrication': (
        ('visual fabricate-art', ('rights','artwork_recipe')),
        ('visual fabricate-prop', ('rights','fabrication_recipe','surface_geometry')),
    ),
    'photography': (
        ('visual photograph', ('rights','photograph_recipe','registered_cast','blender')),
    ),
    'display': (
        ('visual fabricate-prop', ('rights','fabrication_recipe','surface_geometry','display_artworks')),
        ('visual fabrication-frame', ('fabrication_recipe','functional_program','frame_clock')),
        ('visual fabrication-tracks', ('matching_registered_prop',)),
        ('visual fabrication-migrate', ('matching_registered_prop','functional_program')),
    ),
    'external_asset': (
        ('visual external-search', ('indexed_external_source', 'asset_description')),
        ('visual external-fetch', ('selected_external_candidate', 'authorized_download', 'byte_budget')),
        ('visual external-publish-prop', ('cached_obj', 'reviewed_geometry', 'rights')),
    ),
    'effect': (
        ('native timed raincloud', ('frame_clock','effect_anchor','effect_recipe')),
    ),
    'interaction': (
        ('authored joint tracks', ('single_known_mechanism', 'joint_mapping')),
        ('convex-bodies', ('collision_geometry', 'physical_recipe', 'frame_clock')),
        ('apply-simulation', ('reviewed_cache', 'frame_clock')),
    ),
    'timing': (
        ('direct clock comparison', ('authoritative_frame_clock', 'planned_frame_clock')),
        ('align-words', ('local_alignment_model', 'narration', 'transcript')),
        ('reference-brief', ('source_frames',)),
    ),
    'composition': (
        ('native camera adjustment', ('identified_composition_defect', 'native_camera')),
        ('preflight-stills', ('native_bake', 'blender')),
        ('motion-preflight', ('native_bake', 'blender', 'contiguous_window')),
    ),
    'appearance_evidence': (
        ('material-evidence', ('source_image', 'color_uncertain')),
        ('preflight-stills', ('native_bake', 'blender')),
        ('semantic-evidence', ('source_frames', 'authorized_external_provider')),
    ),
    'motion_evidence': (
        ('motion-preflight', ('native_bake', 'blender', 'contiguous_window')),
    ),
    'sound': (
        ('direct playback', ('reviewable_audio',)),
        ('apply-dialogue', ('reviewed_speech_stems', 'frame_clock')),
    ),
}


# Capabilities describe what the result must preserve, even if a cheaper
# alternative is technically runnable on the same inputs.
CAPABILITIES = {
    'authored_architecture': {'world'},
    'measured_architectural_forms': {'world'},
    'calibrated_architectural_reconstruction': {'world'},
    'constraint_dressed_environment': {'world'},
    'structural_openings': {'world'},
    'architectural_graphic_mounts': {'world'},
    'authored_typography': {'visual fabricate-art','visual fabricate-prop'},
    'mapped_graphic_surface': {'visual fabricate-prop'},
    'static_graphic_content': {'visual fabricate-prop'},
    'identity_bound_imagery': {'visual fabricate-prop'},
    'dynamic_display': {'visual fabricate-prop'},
    'functional_visual_state': {'visual fabricate-prop'},
    'streamed_surface': {'visual fabricate-prop','visual fabrication-migrate'},
    'canonical_mechanism': {'visual fabricate-prop'},
    'surface_control': {'visual fabricate-prop','Contact Craft'},
    'authored_surface_imagery': {'visual fabricate-art','visual fabricate-prop'},
    'source_matched_motion': {'apply-motion', 'tracked-pose → apply-motion', 'apply-rig'},
    'bone_articulation': {'apply-rig', 'articulated-contact', 'rig-phonemes', 'visual sculpt-rig','visual native-foundation-rig'},
    'deforming_sculpt': {'visual sculpt-rig','visual native-foundation-retopo','visual native-foundation-rig'},
    'evaluated_contact': {'Contact Craft', 'articulated-contact'},
    'continuous_motion_review': {'motion-preflight'},
    'independent_facial_artwork': {'Portrait Composer'},
    'deforming_garment': {'fit-garment-sequence'},
    'authored_sculpt': {'character_studio build'},
    'world_space_effect': {'native timed raincloud'},
    'actor_anchored_effect': {'native timed raincloud'},
    'custom_sculpted_geometry': {'visual sculpt','visual native-sculpt','visual sculpt-rig','visual sculpt-assembly'},
    'articulated_prop': {'visual sculpt-assembly'},
    'topology_changing_sculpt': {'visual native-sculpt','visual native-foundation-retopo'},
    'topology_preserving_deformation': {'visual sculpt','visual native-sculpt','visual sculpt-rig','visual sculpt-assembly'},
}


def match(requirement, facts, *, exact_tool=None, capability=None):
    """Filter by prerequisites and, when supplied, a specifically required capability."""
    if not isinstance(requirement, str) or requirement not in WORKFLOWS:
        raise ValueError('Unknown production requirement')
    candidates = WORKFLOWS[requirement]
    allowed_facts = {fact for _, required in candidates for fact in required}
    if (not isinstance(facts, (list, tuple)) or
            any(not isinstance(fact, str) or fact not in allowed_facts for fact in facts)):
        raise ValueError('Use registered evidence facts for this production requirement')
    if exact_tool is not None and exact_tool not in {tool for tool, _ in candidates}:
        raise ValueError('Tool is outside the requested production requirement')
    if capability is not None and (capability not in CAPABILITIES or
            not any(tool in CAPABILITIES[capability] for tool, _ in candidates)):
        raise ValueError('Capability is outside the requested production requirement')
    rows = []
    selected = None
    for tool, prerequisites in candidates:
        missing = sorted(set(prerequisites) - set(facts))
        status = 'missing_inputs' if missing else 'eligible'
        if ((capability is not None and tool not in CAPABILITIES[capability])
                or (exact_tool is not None and tool != exact_tool)):
            status = 'outside_required_capability'
        if status == 'eligible' and selected is None:
            selected = tool
            status = 'selected'
        rows.append(dict(tool=tool, status=status, missing=missing))
    return dict(requirement=requirement, capability=capability, selected=selected,
                status='recommended' if selected else 'needs_evidence', candidates=rows)



def resolve_all(requirement, facts, *, capability=None):
    """Planning-only eligibility set for the unified compiler. No first winner.

    match() supplies requirement-specific instrument selection; this function exposes every eligible candidate.
    """
    result=match(requirement,facts,capability=capability)
    rows=[{**row,'status':'eligible' if row['status']=='selected' else row['status']} for row in result['candidates']]
    return {'requirement':requirement,'capability':capability,'candidates':rows,
            'eligible':[row['tool'] for row in rows if row['status']=='eligible'], 'selected':None}

def budget(value, maximum=120):
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError(f'Review budget must be an integer in 0..{maximum} frames')
    return value


def _visibility(frames, name):
    spans = []
    for i, frame in enumerate(frames):
        state = frame.get('actors', {}).get(name, {})
        if not state or not state.get('vis', True):
            continue
        _append_interval(spans, i, frame.get('cut', 0))
    return spans


def _append_interval(spans, i, cut):
    if spans and spans[-1][1] == i and spans[-1][2] == cut:
        spans[-1][1] += 1
    else:
        spans.append([i, i + 1, cut])


def _motion(previous, current, fps):
    if not previous or not current:
        return False
    if math.dist(previous.get('loc', (0, 0, 0)), current.get('loc', (0, 0, 0))) > 2.7/fps:
        return True
    if abs(math.remainder(current.get('yaw', 0) - previous.get('yaw', 0), math.tau)) > math.radians(120/fps):
        return True
    p, c = previous.get('joints', {}), current.get('joints', {})
    return any(abs(math.remainder(x - y, math.tau)) > math.radians(180/fps)
               for key in p.keys() & c.keys() for x, y in zip(p[key], c[key]))


def _events(source, name, frames, fps):
    uses = []
    for item in source.get('events', []):
        if item.get('actor') == name and type(item.get('t')) in (int, float) and math.isfinite(item['t']):
            event = item.get('name', 'event')
            rank = 3 if event in ('land', 'impact', 'contact', 'sit') else 2
            uses.append((round(item['t'] * fps), rank, 'native:' + event))
    for i in range(1, len(frames)):
        before = frames[i - 1].get('actors', {}).get(name, {})
        after = frames[i].get('actors', {}).get(name, {})
        if before.get('face') != after.get('face'):
            uses.append((i, 2, 'expression_change'))
        if _motion(before, after, fps):
            uses.append((i, 1, 'body_motion'))
    return uses


def _subjects(bake, authored):
    frames = bake['frames']
    # Keep hidden placed roles in the ledger, so missing visibility must be reviewed.
    placed = set(authored.get('place', {})) | {item['who'] for item in authored.get('do', []) if 'who' in item}
    for name, avatar in sorted(bake.get('actors', {}).items()):
        spans = _visibility(frames, name)
        if spans or name in placed:
            reasons = _events(bake, name, frames, bake['fps'])
            if name in bake.get('held', {}):
                reasons.extend((start + (end - start) // 2, 3, 'native_held_attachment') for start, end, _ in spans)
            evaluated = bake.get('contact_craft', {}).get('actors', {}).get(name, {})
            for contact in evaluated.get('contacts', []):
                samples = contact['samples']
                if samples:
                    reasons.extend((sample['frame'], 4, 'evaluated_contact')
                                   for sample in (samples[0], max(samples, key=lambda x: x['weight']), samples[-1]))
            for attachment in evaluated.get('attachments', []):
                reasons.extend((frame, 4, 'evaluated_attachment') for frame in (attachment['first'], attachment['last']))
            if name in bake.get('articulated', {}):
                reasons.extend((start + (end - start) // 2, 3, 'evaluated_articulation') for start, end, _ in spans)
            yield 'actor:' + name, avatar, spans, reasons
    missing = placed - set(bake.get('actors', {}))
    if missing:
        raise ValueError('Placed characters missing from native bake: ' + ', '.join(sorted(missing)))
    for index, prop in enumerate(bake.get('props', [])):
        if prop.get('kind') != 'turkey':
            continue
        keys = sorted(prop.get('vis') or [(0, True)], key=lambda key: key[0])
        staged = []
        next_key, visible = 0, True
        for i, frame in enumerate(frames):
            while next_key < len(keys) and keys[next_key][0] <= i/bake['fps'] + 1e-9:
                visible = keys[next_key][1]
                next_key += 1
            if visible:
                _append_interval(staged, i, frame.get('cut', 0))
        style = prop.get('style', prop['kind'])
        reasons = []
        path = prop.get('path', [])
        for a, z in zip(path, path[1:]):
            if a[1:] != z[1:]:
                reasons.append((round(z[0] * bake['fps']), 2, 'creature_path'))
        yield f'creature:{index}:{prop.get("name", style)}', style, staged, reasons


def _window(windows, beat, first, a, z, focus, causes, name, fps):
    if z - a < 2 or not causes:
        return
    length = min(z - a, max(4, min(12, round(fps * .3))))
    start = max(a, min(z-length, focus-length//2))
    key = (beat, start, start+length)
    window = windows.setdefault(key, dict(beat=beat, start=start, end=start+length,
                                           start_frame=first+start, end_frame=first+start+length,
                                           rank=0, reasons=set(), subjects=set()))
    window['rank'] = max(window['rank'], max(rank for _, rank, _ in causes))
    window['reasons'].update(why for _, _, why in causes)
    window['subjects'].add(name)


def _event_clusters(causes, gap):
    groups = []
    for item in sorted(causes):
        if groups and item[0] - groups[-1][-1][0] <= gap:
            groups[-1].append(item)
        else:
            groups.append([item])
    return groups


def _framing(scene_actor, frame, fps, aspect, t):
    from bounce.camera.shots import ASPECT, project
    from itertools import product
    posed = scene_actor.bounds(t / fps)
    projected = [project(frame['cam'], p) for p in product(*zip(posed['min'], posed['max']))]
    if all(p[2] <= 0 for p in projected):
        return {'state': 'behind_camera'}
    if any(p[2] <= 0 for p in projected):
        return {'state': 'crosses_camera_plane'}
    u = [.5 + (p[0]-.5)*ASPECT/aspect for p in projected]
    v = [p[1] for p in projected]
    box = [min(u), min(v), max(u), max(v)]
    state = 'outside_frame' if box[2] < 0 or box[3] < 0 or box[0] > 1 or box[1] > 1 else 'inside_or_intersects_frame'
    return {'state': state, 'projected_body_aabb': [round(x, 5) for x in box]}


def inspect_segment(bake, authored, beat, first, scene=None, aspect=9/16):
    """Use the same four checks and evidence rules for all placed subjects."""
    subjects, windows = [], {}
    actor_objects = {'actor:' + a.name: a for a in scene.actors} if scene else {}
    for name, model, spans, reasons in _subjects(bake, authored):
        row = dict(subject=name, model=model, checks=['silhouette_identity', 'component_fit', 'performance_contact', 'framing_visibility'],
                   intervals=[], staged=bool(spans))
        subjects.append(row)
        for a, z, cut in spans:
            causes = [(i, rank, why) for i, rank, why in reasons if a <= i < z]
            middle = (a + z - 1) // 2
            center = max(causes, key=lambda item: (item[1], -abs(item[0]-middle), -item[0]))[0] if causes else middle
            samples = sorted({a, center, z-1})
            row['intervals'].append(dict(
                start_frame=first+a, end_frame=first+z, cut=cut,
                sample_frames=[first+i for i in samples],
                reasons=sorted({why for _, _, why in causes} or {'static_appearance'}),
                framing=[{'frame':first+i, **_framing(actor_objects[name], bake['frames'][i], bake['fps'], aspect, i)}
                         for i in samples] if name in actor_objects else []))
            for group in _event_clusters(causes, max(2, round(bake['fps']*.22))):
                # Preserve separate high-consequence onset/release evidence.
                important = [item for item in group if item[1] >= 3]
                peaks = [max(group, key=lambda item: (item[1], -abs(item[0]-middle), -item[0]))]
                if important and important[-1][0] - important[0][0] > max(4, round(bake['fps']*.3)):
                    peaks = [important[0], important[-1]]
                for peak in peaks:
                    _window(windows, beat, first, a, z, peak[0], group, name, bake['fps'])
    for feature in bake.get('requirement_bindings',[]):
        if feature['kind']=='character':continue
        intervals=[]
        for span in feature['spans']:
            a,z=span['start_frame'],span['end_frame'];intervals.append({'start_frame':a,'end_frame':z,'cut':None,'sample_frames':sorted({a,(a+z-1)//2,z-1}),'reasons':['required_feature'],'framing':[]})
        subjects.append({'subject':feature['kind']+':'+feature['instance'],'model':feature['asset_id'],'checks':['silhouette_identity','component_fit','performance_contact','framing_visibility'],'intervals':intervals,'staged':True,'requirement_id':feature['id'],'revision':feature['dependency']['revision']})
    frames = bake['frames']
    camera_cuts = _visibility(
        [{'cut': f.get('cut', 0), 'actors': {'stage': {'vis': True}}} for f in frames], 'stage')
    scene_events = []
    for effect in bake.get('effects', []):
        t = effect.get('t')
        if type(t) in (int, float) and math.isfinite(t):
            scene_events.append((round(t*bake['fps']), 2, 'timed_effect'))
    for prop in bake.get('props', []):
        if prop.get('kind') != 'turkey':
            path = prop.get('path', [])
            scene_events.extend((round(end[0]*bake['fps']), 2, 'moving_object')
                                for start, end in zip(path, path[1:]) if start[1:] != end[1:])
    for a, z, _ in camera_cuts:
        for group in _event_clusters([x for x in scene_events if a <= x[0] < z], max(2, round(bake['fps']*.22))):
            _window(windows, beat, first, a, z, group[len(group)//2][0], group, 'stage', bake['fps'])
    # A rendered window can provide evidence for adjacent staged characters too.
    for window in windows.values():
        window['also_visible'] = sorted(row['subject'] for row in subjects
                                        if any(x['start_frame'] < window['end_frame'] and x['end_frame'] > window['start_frame']
                                               for x in row['intervals']))
    return subjects, list(windows.values())


def allocate(windows, frame_budget):
    """Highest consequence first, then cover unresolved subjects before redundant renders."""
    remaining = budget(frame_budget)
    covered = set()
    scheduled = []
    for index, window in enumerate(sorted(windows, key=lambda w: (w['beat'], w['start'], w['end']))):
        window['id'] = index
    pending = list(windows)
    for item in pending:
        item['reasons'] = sorted(item['reasons'])
        item['subjects'] = sorted(item['subjects'])
        item['disposition'] = 'budget_deferred'
    while remaining >= 2:
        eligible = [w for w in pending if w['end'] - w['start'] <= remaining]
        if not eligible:
            break
        item = max(eligible, key=lambda w: (w['rank'], len({(w['beat'], x) for x in w['subjects']} - covered),
                                           -w['start_frame'], -w['end_frame']))
        pending.remove(item)
        superset = next((v for v in scheduled if v['beat'] == item['beat'] and v['start'] <= item['start'] and v['end'] >= item['end']), None)
        if superset is not None:
            item['disposition'] = 'covered_by_window'
            item['covered_by'] = superset['id']
        else:
            remaining -= item['end'] - item['start']
            scheduled.append(item)
            item['disposition'] = 'scheduled'
        covered.update((item['beat'], name) for name in item['subjects'])
    for item in pending:
        superset = next((v for v in scheduled if v['beat'] == item['beat'] and v['start'] <= item['start'] and v['end'] >= item['end']), None)
        if superset is not None:
            item['disposition'] = 'covered_by_window'
            item['covered_by'] = superset['id']
    return scheduled


def _render(executable, mode, bake, window, output, cinematic):
    """Render the contiguous one-based Blender range from the full untrimmed bake."""
    from PIL import Image
    from cinematic_engine import config
    from character_engine.atelier import prepare_portraits
    from rigging_engine.starter_profile import render_report

    output.mkdir()
    frames = output / 'frames'
    frames.mkdir()
    bake_file = output / 'bake.json'
    bake = dict(bake, cinematic=cinematic)
    from studio_core.io import write_json_atomic
    prepare_portraits(bake, bake_file)
    write_json_atomic(bake_file, bake)
    resolution = config.production_resolution(cinematic,'preview')
    width, height = map(int, resolution.split('x'))
    # Scale the inspection artifact only. Preserve the production camera aspect.
    factor = 1.0
    width, height = max(2, round(width*factor/2)*2), max(2, round(height*factor/2)*2)
    samples, blur = (16, .5) if mode == 'reference' else (8, 0.)
    first, last = window['start'] + 1, window['end']
    cmd = [executable, '-b', '--disable-autoexec', '--python-exit-code', '1',
           '--python', B/'render/blender_render.py', '--', bake_file, frames,
           '--res', f'{width}x{height}', '--samples', samples, '--quality', 'preview',
           '--blur', blur, '--frames', f'{first}-{last}']
    log = output / 'render.log'
    with log.open('wb') as stream:
        try:
            run(cmd, cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT)
        except subprocess.CalledProcessError as error:
            raise ValueError('Blender motion preflight failed: ' + log.read_text(errors='replace')[-3000:]) from error
    report_path = output / 'cinematic_render_report.json'
    report = read(report_path)
    recipe = config.plan(cinematic, 'preview', samples, blur)
    if (report.get('resolution') != [width, height] or report.get('fps') != bake['fps']
            or report.get('quality') != 'preview' or report.get('backend') != recipe['backend']
            or report.get('samples') != recipe['samples'] or report.get('profile') != cinematic['profile']
            or report.get('image_dependencies', {}).get('missing') != []):
        raise ValueError('Blender motion evidence does not match the requested configuration')
    render_report(bake, report)
    expected = [f'{n:04d}.png' for n in range(first, last+1)]
    if sorted(p.name for p in frames.iterdir()) != sorted(expected):
        raise ValueError('Blender returned a different frame range')
    frame_hashes = []
    for name in expected:
        path = frames/name
        with Image.open(path) as image:
            if image.size != (width, height):
                raise ValueError('Blender motion frame has a mismatched resolution')
            image.verify()
        frame_hashes.append(digest(path))
    result = dict(bake_sha256=digest(bake_file), render_sha256=digest(report_path), frames_sha256=frame_hashes,
                  fps=bake['fps'], resolution=[width, height], frames=len(expected))
    bake_file.unlink()
    log.unlink()
    if len(expected) == 1:
        picture = output/'appearance.png'
        (frames/expected[0]).rename(picture)
        frames.rmdir()
        return dict(result, media=picture.name, media_type='image', sha256=frame_hashes[0])
    video = output / 'motion.mp4'
    run(['ffmpeg', '-nostdin', '-v', 'error', '-framerate', bake['fps'], '-start_number', first,
         '-i', frames/'%04d.png', '-frames:v', len(expected), '-an', '-c:v', 'libx264',
         '-pix_fmt', 'yuv420p', '-movflags', '+faststart', video])
    from fractions import Fraction
    import json
    probe = json.loads(run(['ffprobe', '-v', 'error', '-count_frames', '-show_streams',
                            '-of', 'json', video], capture_output=True, text=True).stdout)['streams']
    if (len(probe) != 1 or probe[0]['codec_type'] != 'video' or
            int(probe[0]['nb_read_frames']) != len(expected) or Fraction(probe[0]['r_frame_rate']) != bake['fps']):
        raise ValueError('Encoded motion evidence dropped frames or changed the frame clock')
    shutil.rmtree(frames)
    return dict(result, media=video.name, media_type='video', sha256=digest(video))


def appearance_choices(ledger, motion, limit):
    """Reuse motion evidence and choose shared frames for missing appearance checks."""
    candidates = defaultdict(set)
    obligations = set()
    for beat in ledger:
        i = beat['beat']
        for row in beat['subjects']:
            for index, span in enumerate(row['intervals']):
                key = (i, row['subject'], index)
                observations = {x['frame']: x['state'] for x in span['framing']}
                possible = [frame for frame in span['sample_frames']
                            if observations.get(frame, 'inside_or_intersects_frame') == 'inside_or_intersects_frame']
                if not possible:
                    continue
                if any(w['beat'] == i and any(w['start_frame'] <= frame < w['end_frame'] for frame in possible)
                       for w in motion):
                    span['appearance_candidate'] = 'motion_window'
                    continue
                span['appearance_candidate'] = 'still_needed'
                obligations.add(key)
                for frame in possible:
                    candidates[(i, frame)].add(key)
    for _ in range(limit):
        if not obligations:
            break
        (beat, frame), possible = max(candidates.items(), key=lambda item: (
            len(item[1] & obligations), -item[0][0], -item[0][1]))
        covered = sorted(possible & obligations)
        obligations.difference_update(covered)
        yield beat, frame, covered


def run_preflight(project, plan_file, clock, mode, output, frame_budget=0, still_budget=0):
    """Recompute evidence for the current plan. Caller owns the coordinator transaction."""
    from cinematic_engine import config

    budget(frame_budget)
    budget(still_budget, 12)
    if mode == 'reference':
        from reference_engine.runtime import load_clip
        from reference_engine.render import signature
        fps, segments, frames_of, build = load_clip(project)
    else:
        from make_video import _story
        from .workflow import script_signature as signature
        story = _story(project)
        fps, segments, frames_of, build = story.FPS, story.SEGMENTS, story.frames_of, story.build
    plan_hash = digest(plan_file)
    source_signature = signature(project)
    beats = read(plan_file)['beats']
    if fps != clock['fps'] or len(segments) != len(clock['segments']) or len(beats) != len(segments):
        raise ValueError('Selection input changed the canonical frame clock')
    ledger, windows = [], []
    for i, (_, t0, t1, *_) in enumerate(segments):
        first, end = frames_of(t0, t1)
        segment = clock['segments'][i]
        scene = build(i)
        bake = scene.bake(fps)
        if (first, end) != (segment['start_frame'], segment['end_frame']) or len(bake['frames']) != end-first:
            raise ValueError(f'Tool selection clock mismatch at beat {i}')
        profile = config.load(project/'cinematic.json', segment.get('shot_id', i))
        width, height = map(int, config.production_resolution(profile,'preview').split('x'))
        subjects, candidates = inspect_segment(bake, beats[i], i, first, scene, width/height)
        ledger.append(dict(beat=i, shot_id=segment.get('shot_id'), subjects=subjects))
        windows.extend(candidates)
    output.mkdir(parents=True)
    from .cache import renderer_identity
    import settings
    has_actors = any(row['staged'] for beat in ledger for row in beat['subjects'])
    executable = settings.blender_exe(required=False) if (frame_budget and windows) or (still_budget and has_actors) else None
    renderer = renderer_identity(executable) if executable else None
    scheduled = allocate(windows, frame_budget if executable else 0)
    evidence = defaultdict(list)
    stills = []
    for index, (i, frame, covered) in enumerate(appearance_choices(ledger, scheduled, still_budget if executable else 0)):
        start = frame - clock['segments'][i]['start_frame']
        stills.append(dict(id=index, beat=i, start=start, end=start+1, start_frame=frame, end_frame=frame+1,
                          covers=covered, disposition='scheduled'))
    current = None
    tasks = [(w, f"window_{w['id']:03d}") for w in scheduled]
    tasks += [(w, f"still_{w['id']:03d}") for w in stills if w['disposition']=='scheduled']
    for window, name in sorted(tasks, key=lambda item: (item[0]['beat'], item[0]['start'])):
        i = window['beat']
        if i != current:
            native = build(i).bake(fps)
            current = i
        path = output/name
        result = _render(executable, mode, native, window, path,
                         config.load(project/'cinematic.json', clock['segments'][i].get('shot_id', i)))
        result['media'] = (Path(path.name)/result['media']).as_posix()
        window.update(disposition='rendered', evidence=result)
        for subject in window.get('also_visible', []):
            evidence[(i, subject)].append(result['media'])
    still_evidence = defaultdict(list)
    for still in stills:
        if still['disposition']=='rendered':
            for i, subject, interval in still['covers']:
                still_evidence[(i, subject)].append(still['evidence']['media'])
                row = next(r for r in ledger[i]['subjects'] if r['subject'] == subject)
                row['intervals'][interval]['appearance_candidate'] = 'rendered_still'
    for beat in ledger:
        for row in beat['subjects']:
            key = (beat['beat'], row['subject'])
            row['motion_evidence'] = evidence[key]
            row['still_evidence'] = still_evidence[key]
    for window in windows:
        if window['disposition'] == 'budget_deferred' and frame_budget and not executable:
            window['disposition'] = 'blender_unavailable'
        window['tool_match'] = match('motion_evidence', ['native_bake', 'contiguous_window'] + (['blender'] if executable else []))
    if (digest(plan_file) != plan_hash or signature(project) != source_signature
            or (renderer and renderer_identity(executable) != renderer)):
        raise ValueError('Production inputs or renderer changed during selection')
    report = dict(schema='studio-tool-selection/v1', plan_sha256=plan_hash, source_signature=source_signature, fps=fps,
                  frame_budget=frame_budget, rendered_frames=sum(w['end']-w['start'] for w in scheduled),
                  still_budget=still_budget, rendered_stills=sum(w['disposition']=='rendered' for w in stills),
                  renderer=renderer, beats=ledger, motion_windows=windows, appearance_stills=stills,
                  evidence_scope='Native stage visibility is not measured pixel visibility. Inspect the actual image and continuous preview.')
    write(output/'report.json', report)
    return report


def review_rows(report):
    return [dict(beat=beat['beat'], subject=role['subject'], disposition='pending',
                 observations={check: '' for check in role['checks']})
            for beat in report['beats'] for role in beat['subjects']]


def validate_reviews(report, rows, rendered):
    expected = review_rows(report)
    if not isinstance(rows, list) or len(rows) != len(expected):
        raise ValueError('Review every staged character and creature')
    for entry, template in zip(rows, expected, strict=True):
        if not isinstance(entry, dict) or set(entry) != set(template) or any(
                entry[key] != template[key] for key in ('beat', 'subject')):
            raise ValueError('Character review coverage does not match the production ledger')
        observations = entry['observations']
        if (not isinstance(observations, dict) or observations.keys() != template['observations'].keys()
                or any(not isinstance(text, str) or not text.strip() for text in observations.values())):
            raise ValueError(f"Complete all four checks for {entry['subject']} in beat {entry['beat']}")
        dispositions = ('reviewed', 'off_camera') if rendered else ('staging_reviewed', 'off_camera')
        if entry['disposition'] not in dispositions:
            raise ValueError(f"Resolve {entry['subject']} in beat {entry['beat']} before continuing")


def inspect_project(project, output, frame_budget, still_budget=0):
    """Inspect an independently authored production without writing its plan or approval."""
    import tempfile
    from .time_contracts import clock
    from .workflow import lock, mode
    from .workspace import reservation

    project, output = Path(project).resolve(), Path(output).resolve()
    if output.is_relative_to(project) or project.is_relative_to(output) or output.exists():
        raise ValueError('Choose unused review output outside the production tree')
    budget(frame_budget)
    budget(still_budget, 12)
    with lock(project), reservation(output.parent/('.' + output.name + '.selection')):
        project_mode = mode(project)
        plan = project/('reference_plan.json' if project_mode == 'reference' else 'plan.json')
        canonical = clock(project, project_mode)
        with tempfile.TemporaryDirectory(prefix='.selection-', dir=output.parent) as tmp:
            target = Path(tmp)/'evidence'
            report = run_preflight(project, plan, canonical, project_mode, target, frame_budget, still_budget)
            if clock(project, project_mode) != canonical or output.exists():
                raise ValueError('Production clock or output path changed during inspection')
            target.rename(output)
    return report
