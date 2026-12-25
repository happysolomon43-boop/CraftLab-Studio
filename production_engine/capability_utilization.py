"""Production-wide capability discovery and evidence-bound utilization.

The catalogue describes bounded instrument families and alternative routes, not a
promise that every runtime or optional dependency is installed. Typed requirements
establish non-waivable floors. Semantic relevance, depth and artistic saturation
remain authored judgments, backed by current source and native candidate evidence.
"""
from pathlib import Path
import argparse
import re
from collections import Counter
from reference_engine.common import ROOT, digest, project
from . import kernel as K, progressive_native as N, tool_selection as T

PLAN = 'studio-capability-plan/v1'
AUDIT = 'studio-capability-audit/v1'
TARGET = 90
DEPTH = ('none','essential','enhanced','peak')
# id: (ATLAS discipline, description, available authored routes, native evidence anchors)
# Anchors are checked against the actual compiled beat or verified candidate files.
# They establish presence, not proof that a particular algorithm produced the result.
ROWS = {}
def family(key,domain,description,routes,anchors,workflow=None):
    K.need(key not in ROWS,'Duplicate capability family')
    choices = {x:[] for x in routes}
    if workflow:
        for name,prerequisites in T.WORKFLOWS[workflow]:choices[name]=list(prerequisites)
    ROWS[key]={'atlas':domain,'description':description,'routes':choices,'anchors':tuple(anchors),'workflow':workflow}

family('narrative','D01','Source meaning, information, causal beats',('source interpretation','information ledger'),('source','review'))
family('creative_treatment','D02','Creative thesis, visual and sound treatment',('treatment alternatives','creative score'),('direction',))
family('speech_preparation','D03','Narration, aligned dialogue and immutable timing',('prepared narration','supplied voice stems','protected soundtrack','tools dialogue','tools align-words','tools reconcile-words'),('source','audio'))
family('character_identity','D04','Character identity and suitable foundation',('native character reuse','new_character.py','Character Atelier','native publication'),('binding','cast','place'), 'identity')
family('wardrobe','D04','Clothing, accessories and wardrobe adaptation',('image outfit projection','native wardrobe','Starter wardrobe','visual surface-fit','visual native-garment-bake'),('wardrobe','outfit_assets','cast','binding'), 'wardrobe')
family('face','D05','Prepared facial artwork, expression, gaze and blink',('prepared native face','authored native facial action'),('facial','articulated','do','binding'), 'face')
family('lip_sync','D05','Speaker-specific speech articulation and visemes',('motion.dialogue','motion_studio phonemes','tools rig-phonemes'),('motion.dialogue','facial','articulated','audio'))
family('prop','D06','Prop identity, construction and selection',('native publication','registered prop','construction'),('props','binding'), 'prop')
family('procedural_modeling','D06','Measured primitives, profiles, lathe, swept and custom meshes',('Forma','construction component operations'),('binding','construction'))
family('sculpting','D06','Sculpted geometry, detail and native mesh authoring',('visual sculpt','visual native-sculpt','visual sculpt-assembly','visual sculpt-rig','Blender sculpting','visual foundation-edit','visual foundation-extract','visual native-foundation-inspect','visual native-foundation-edit','visual foundation-transfer','visual native-foundation-retopo'),('binding','construction'))
family('articulated_modeling','D06','Moving components, native hierarchy and editable actions',('visual sculpt-assembly','native collection publication','construction'),('binding','construction','props','articulated'))
family('image_reconstruction','D06','Image masks, calibrated hull, textures and image mesh',('tools foreground','tools semantic-mask','tools hull','tools texture-atlas','tools repair-texture','tools image-mesh'),('binding','construction'))
family('graphics','D06','Exact typography, imagery and physical graphic surfaces',('native text','native panel','construction'),('binding','construction','props'), 'fabrication')
family('photography','D06','Cast-consistent staged photographs',(),('binding','construction','props'), 'photography')
family('display','D06','Timed screen and image-state content',('native animated panel','native text'),('binding','construction','props'), 'display')
family('environment','D07','Location, geometry and environmental identity',('native collection publication','construction'),('set','binding','construction'), 'set')
family('architecture','D07','Measured architecture, openings and irregular forms',('tools world','tools world-fit','native construction'),('set','binding','construction'))
family('dressing','D07','Story props, zones, dressing and practical detail',('world architecture dressing','native set dressing','registered prop placement'),('set','props','binding','construction'))
family('extras','D07','Ambient life and background extras',('life walkers','life idle','authored cast'),('life','place'))
family('blocking','D08','Placement, staging and spatial marks',('native place','authored blocking'),('place','props','set','binding'))
family('navigation','D08','Routes, terrain-aware motion and grounding',('tools route','tools terrain-route','tools crowd-route','tools apply-crowd'),('do','motion','place'), 'grounding')
family('crowd','D08','Crowd spacing and coordinated routes',('tools crowd-route','tools apply-crowd','life'),('life','place','motion','do'))
family('body_performance','D09','Native body action, gesture, pose and alive holds',('Bounce native actions','authored motion','native actor actions'),('do','motion','articulation','articulated','place'))
family('motion','D10','Motion tracks, layered clips, reconstructed and authored action',('motion clips','motion tracks','native internal animation'),('motion','do','articulated','articulation'), 'motion')
family('gaze','D10','Motivated character gaze and attention',('motion.gaze','native facial timeline','native look action','authored rig action'),('motion.gaze','facial','do','articulated'))
family('contact','D10','Contact solving and target alignment',('motion.contacts','native mesh relationship'),('motion.contacts','motion.attachments','articulation','articulated','binding','rehearsal'), 'contact')
family('attachments','D10','Held objects, moving attachments and object transfers',('motion.attachments','native hold/give action','authored native attachment'),('motion.attachments','do','props','articulated'))
family('animal','D10','Species-specific or authored articulated animal performance',('native dog','authored articulated animal'),('motion.animals','articulated','binding'))
family('rigging','D11','Skeletal articulation, skinning and native deformation',('tools apply-rig','visual sculpt-rig','visual native-foundation-rig','visual native-foundation-retopo','native publication','authored rig action'),('articulated','articulation','binding','construction'))
family('secondary','D11','Secondary movement, cloth and garment dynamics',('Component Dynamics','fit-garment-sequence','native secondary animation','physics cloth'),('articulation','articulated','physics','motion','binding'))
family('physics','D12','Authored or simulated object interactions',('native physics','native mesh distance/clearance'),('physics','rehearsal','binding','props'), 'interaction')
family('weather','D12','Bounded weather, rain, snow, wind and particles',('native weather','native timed raincloud','native environment effects'),('physics','cinematic','binding'), 'effect')
family('rigid_bodies','D12','Rigid or convex object dynamics, impact and breakup',('convex-bodies','impact-break','authored joint tracks'),('physics','props','binding','rehearsal'))
family('liquid','D12','Supported stylized liquid movement and surface appearance',('liquid cache','authored liquid state','water material'),('physics','props','cinematic','binding'))
family('cloth','D12','Supported cloth collision or authored fabric movement',('cloth cache','fit-garment-sequence','visual native-garment-bake','authored garment action'),('physics','articulated','binding','motion'))
family('camera','D13','Shot purpose, camera framing and path',('native camera adjustment','THE LOOM','authored camera keys'),('shots','cinematic','direction'), 'composition')
family('focus','D13','Depth of field, focus keys and rack focus',('cinematic focus','authored focus keys'),('cinematic','shots'))
family('lighting','D14','Motivated light, practicals and authored light tracks',('native lighting rig','cinematic light tracks','authored environment lighting'),('cinematic','direction','set'))
family('materials','D14','Native surface materials, textures and optical appearance',('Principled materials','authored native materials','material-evidence'),('cinematic','binding','construction','set','props'))
family('grade','D14','Colour grading and reference look matching',('cinematic grade','reference grade proposal','authored look'),('cinematic','direction'))
family('atmosphere','D14','HDRI, volumetrics, haze and atmospheric look',('HDRI','native volumetrics','authored atmosphere'),('cinematic','physics','set'))
family('render','D15','Native Blender preview and final production rendering',('EEVEE','Cycles','configured native renderer'),('preview','film'))
family('preflight','D15','Diagnostic stills, motion windows and visual inspection',('preflight-stills','motion-preflight','native sampled review'),('preview','review','rehearsal'), 'motion_evidence')
family('sound','D16','Audible source or authored production sound',('protected soundtrack','native audio mix','supplied speech stems','authored audio'),('audio','film','source'), 'sound')
family('foley','D16','Motivated sound effects and physical cues',('native foley','authored sound_cues','provided effects'),('sound_cues','audio','direction'))
family('ambience','D16','Ambience, room tone, acoustics, stereo and silence',('native ambience','authored ambience','room response','motivated silence'),('audio','sound_cues','direction'))
family('editorial','D17','Purposeful cuts, shot rhythm and continuity',('hard cut','authored editorial sequence'),('shots','direction'))
family('transitions','D17','Dissolves, wipes, fades, morphs and audio bridges',('editorial transition','audio bridge'),('shots','direction','audio'))
family('retime_media','D17','Supported time remapping and supplementary media',('authored visual time remap','registered editorial media'),('shots','direction'))
family('continuity','D18','Identity, persistent state, spatial and clock continuity',('tools continuity','native binding continuity','editorial continuity review'),('review','binding','shots'))
family('quality_review','D19','Actual shot, playback and positive improvement review',('native preview review','seven critic perspectives'),('review','preview','film'))
family('recovery','D20','Candidate comparison and recovery where improvement warrants it',('candidate comparison','restore-candidate'),('comparison',))
family('reference_intelligence','D21','Reference interpretation and visual-source fidelity',('reference evidence','REPLICA','frame extraction'),('source','review'))
family('reference_geometry','D21','Multi-view correspondence and measured architecture reconstruction',('tools world-reconstruct','tools world-fit','calibrated triangulation'),('binding','construction','source'))
family('reference_motion','D21','Tracked pose and reconstructed performance',('tracked-pose → apply-motion','multi-view triangulation','apply-rig'),('motion','articulated','source'))
family('feature_binding','D22','Exact native asset revision, instance and required interval',('registered exact binding','native adoption'),('binding',))
family('external_assets','D23','Authorized external discovery and reviewed acquisition',(),('binding','construction'), 'external_asset')
family('timing','D03','Protected picture and audio clock and alignment',(),('source','preview'), 'timing')
family('appearance_evidence','D19','Reference material or actual still evidence',(),('review','preview','source'), 'appearance_evidence')

# Every legacy candidate and all ATLAS disciplines are represented. Construction
# methodologies retain their more granular M0–M5 compiler rather than being
# incorrectly treated as 104 executable algorithms or mandatory tools per beat.
K.need({v['workflow'] for v in ROWS.values() if v['workflow']}==set(T.WORKFLOWS),'Capability catalogue misses a workflow family')
K.need({v['atlas'] for v in ROWS.values()}=={f'D{i:02}' for i in range(1,24)},'Capability catalogue misses an ATLAS discipline')

BASE={'narrative','creative_treatment','environment','blocking','camera','lighting','render','preflight','editorial','continuity','quality_review','feature_binding','timing'}
# Artistic families share the existing critic axes. Source preparation, fixed
# reference timing and pure verification are not experimental styling tasks.
EMPIRICAL_AXES={
    'creative_treatment':'story','character_identity':'character_continuity','wardrobe':'character_continuity','face':'face_speech','lip_sync':'face_speech',
    'prop':'objects','procedural_modeling':'objects','sculpting':'objects','articulated_modeling':'objects','image_reconstruction':'objects','graphics':'objects','photography':'objects','display':'objects',
    'environment':'environment','architecture':'environment','dressing':'environment','extras':'environment','reference_geometry':'environment',
    'blocking':'performance','body_performance':'performance','motion':'performance','gaze':'performance','animal':'performance','reference_motion':'performance',
    'navigation':'motion_physics','crowd':'motion_physics','contact':'motion_physics','attachments':'motion_physics','rigging':'motion_physics','secondary':'motion_physics','physics':'motion_physics','weather':'motion_physics','rigid_bodies':'motion_physics','liquid':'motion_physics','cloth':'motion_physics',
    'camera':'camera','focus':'camera','lighting':'light_look','materials':'light_look','grade':'light_look','atmosphere':'light_look',
    'sound':'sound','foley':'sound','ambience':'sound','editorial':'editorial','transitions':'editorial','retime_media':'editorial',
}
PEAK=set(EMPIRICAL_AXES)
# A single experiment may support several families only where its relevant
# changed input controls actually cover each of them.
EXPERIMENT_INPUTS={
    'character_identity':('cast','characters','articulated','requirement_bindings','outfit_assets','subject/'),'wardrobe':('wardrobe','outfit_assets','cast','characters','requirement_bindings'),
    'prop':('props','requirement_bindings','subject/'),'procedural_modeling':('props','set','requirement_bindings','subject/'),'sculpting':('props','set','requirement_bindings','articulated','subject/'),'articulated_modeling':('articulated','props','requirement_bindings','motion'),'image_reconstruction':('props','set','requirement_bindings','subject/'),'graphics':('props','requirement_bindings','subject/'),'photography':('props','requirement_bindings','subject/'),'display':('props','requirement_bindings','subject/'),
    'environment':('set','props','requirement_bindings','subject/'),'architecture':('set','requirement_bindings','props','subject/'),'dressing':('props','set','requirement_bindings'),'extras':('life','place'),'reference_geometry':('set','props','requirement_bindings','subject/'),
    'blocking':('place','do','props'),'navigation':('place','motion','do'),'crowd':('life','place','motion'),'contact':('motion','articulated','articulation','do','props','place','requirement_bindings'),'attachments':('motion','props','do','articulated'),'rigging':('articulated','articulation','motion','requirement_bindings'),'secondary':('articulated','articulation','motion','physics'),'physics':('physics','motion','props'),'weather':('physics','cinematic'),'rigid_bodies':('physics','motion','props'),'liquid':('physics','props'),'cloth':('physics','motion','articulated'),'animal':('motion','articulated','do','requirement_bindings'),'reference_motion':('motion','articulated','do'),
    'camera':('shots','camera','focus','dof','motion_blur'),'focus':('shots','focus','dof','camera'),
    'lighting':('lighting','light','look','set'),'grade':('grade','grade_adjust','view_transform','look'),'materials':('materials','requirements','subject/','set','props'),'atmosphere':('atmosphere','lighting','look','set'),
    'face':('facial','motion','do','articulated','subject/'),'lip_sync':('facial','motion','do','articulated','subject/'),
    'body_performance':('do','motion','articulated','articulation','performance','place','subject/'),'motion':('motion','do','articulated','articulation','subject/'),'gaze':('motion','facial','do','articulated'),
    'sound':('audio','sound','sfx','sound_cues','ambience','music','dialogue','sound_design','audio_bridges'),'foley':('sfx','sound_cues','audio','sound','sound_design'),'ambience':('ambience','sfx','sound_cues','audio','sound','sound_design'),
    'editorial':('shots','editorial','transition','transitions'),'transitions':('shots','editorial','transition','transitions','audio'),'retime_media':('editorial','shots','transition','transitions'),
}

def empirical_evidence(family,ids,findings,closed,ctx,selected):
    if family not in EMPIRICAL_AXES:return []
    if family=='sound' and set(selected)=={'protected soundtrack'}:return []
    axis=EMPIRICAL_AXES[family];evidence=[]
    for fid in ids:
        f=findings[fid]['finding'];r=closed[fid];scope=r.get('experiment_scope',{})
        if not (ctx['interval'][0]<=f['interval'][0]<f['interval'][1]<=ctx['interval'][1]) or f.get('axis')!=axis or scope.get('axis')!=axis or scope.get('interval')!=f.get('interval') or scope.get('before')==scope.get('after'):continue
        keys=scope.get('changed_inputs',{});allowed=EXPERIMENT_INPUTS.get(family)
        if keys and (allowed is None or any(any(k.endswith('/'+v) or v.endswith('/') and k.startswith(v) for v in allowed) for k in keys)):evidence.append(fid)
    return evidence

REFERENCE_ONLY={'reference_intelligence'}
REFERENCE_PROTECTED={'foley','ambience'}
CAP_TAGS={
 'calibrated_atelier_foundation':'rigging',
 'bone_articulation':'rigging','deforming_sculpt':'rigging','articulated_prop':'articulated_modeling',
 'custom_sculpted_geometry':'sculpting','topology_changing_sculpt':'sculpting','topology_preserving_deformation':'sculpting',
 'authored_architecture':'architecture','measured_architectural_forms':'architecture','structural_openings':'architecture',
 'calibrated_architectural_reconstruction':'reference_geometry','constraint_dressed_environment':'dressing',
 'authored_typography':'graphics','mapped_graphic_surface':'graphics','static_graphic_content':'graphics','authored_surface_imagery':'graphics',
 'identity_bound_imagery':'photography','dynamic_display':'display','functional_visual_state':'display','streamed_surface':'display','canonical_mechanism':'articulated_modeling','surface_control':'contact',
 'architectural_graphic_mounts':'graphics','source_matched_motion':'motion','evaluated_contact':'contact',
 'continuous_motion_review':'preflight','independent_facial_artwork':'face','deforming_garment':'secondary',
 'world_space_effect':'weather','actor_anchored_effect':'weather','authored_sculpt':'sculpting',
 'native_collection':'feature_binding','native_materials':'materials','native_evaluated_geometry':'feature_binding','native_authored_motion':'motion','native_bone_deformation':'rigging','native_content':'graphics','native_set':'environment',
}
# Unknown native capability tags are not guessed; exact binding verification remains
# mandatory, and each tag is surfaced in the review context.


# Lexical hints mirror the Showrunner SCANNER. A match is a review lead, not a
# semantic fact or mandatory effect. Negation, metaphor, framing and protected
# sound may make an otherwise relevant-looking hint inappropriate.
SIGNALS=(
 (r"\b(?:later|years? later|months? later|evening|morning|season)\b",('lighting','grade','wardrobe','dressing','transitions','ambience')),
 (r"\b(?:rain(?:ing)?|snow(?:ing)?|fog|mist|wind(?:y)?|storm)\b",('weather','atmosphere','ambience','secondary')),
 (r"\b(?:door|window|stairs?|threshold|hallway)\b",('architecture','navigation','camera','continuity')),
 (r"\b(?:hold(?:s|ing)?|held|hug(?:s|ged|ging)?|grab(?:s|bed|bing)?|hand(?:s|ed)? over|open(?:s|ed|ing)?|pour(?:s|ed|ing)?|carry|carries|carried)\b",('contact','attachments','camera','foley')),
 (r"\b(?:look(?:s|ed|ing)?|notic(?:e|es|ed|ing)|watch(?:es|ed|ing)?|wait(?:s|ed|ing)?|sees?|saw)\b",('gaze','face','camera')),
 (r"\b(?:say|says|said|speak(?:s|ing)?|spoke|dialogue|whisper(?:s|ed|ing)?|shout(?:s|ed|ing)?)\b",('speech_preparation','lip_sync','face','sound','camera')),
 (r"\b(?:smile(?:s|d)?|cry|cries|cried|crying|angry|sad|happy|fear|afraid|shock(?:ed)?|emotion)\b",('face','body_performance','grade','camera')),
 (r"\b(?:crowd|everyone|students|group|audience)\b",('crowd','extras','navigation','camera')),
 (r"\b(?:dog|cat|animal|horse|bird|creature)\b",('animal','rigging','sculpting','foley')),
 (r"\b(?:break(?:s|ing)?|broke|smash(?:es|ed|ing)?|drop(?:s|ped|ping)?|shatter(?:s|ed|ing)?|impact|explosion)\b",('rigid_bodies','physics','foley','camera')),
 (r"\b(?:liquid|water|pour(?:s|ed|ing)?|spill(?:s|ed|ing)?|puddle)\b",('liquid','materials','physics')),
 (r"\b(?:cloth|hair|cape|flag|garment|dress|coat)\b",('wardrobe','cloth','secondary','materials')),
 (r"\b(?:rotate(?:s|d)?|hinge|joint|mechanical|deform(?:s|ed|ing)?|articulated)\b",('articulated_modeling','rigging','physics')),
 (r"\b(?:hospital|school|institution|uniform|occupation|historical|brand|logo|sign|letter|book)\b",('architecture','graphics','dressing','prop','wardrobe')),
 (r"\b(?:read(?:s|ing)?|write(?:s|ing)?|wrote|dial(?:s|ed|ing)?|scroll(?:s|ed|ing)?|screen|phone|display|message)\b",('graphics','display','contact','attachments','camera')),
 (r"\b(?:photograph|portrait|family photo|picture frame)\b",('photography','graphics','prop')),
 (r"\b(?:night|dusk|dawn|sunset|sunrise|dark|lamp)\b",('lighting','atmosphere','dressing')),
 (r"\b(?:chase|run(?:s|ning)?|ran|fall(?:s|ing)?|fell|jump(?:s|ed|ing)?)\b",('body_performance','motion','navigation','camera','foley','physics')),
 (r"\b(?:silence|silent|lonely|alone|loneliness)\b",('ambience','body_performance','camera')),
 (r"\b(?:memory|dream|flashback|reveal|secret)\b",('editorial','transitions','grade','camera','narrative')),
 (r"\b(?:reference image|silhouette|image projection|texture projection)\b",('image_reconstruction','sculpting','materials')),
)


def scanner(facts):
    hits={}
    for ref,obj in facts.items():
        # Text from protected narration and authored design observations only;
        # do not invent visual contents for reference frames.
        if ref=='source_beat':text=obj.get('text','')
        elif ref=='beat':text=' '.join(obj[k] for k in ('intent','performance','light','sound'))
        elif ref.startswith(('requirement:','subject:')):text=obj['description']
        else:continue
        for pattern,keys in SIGNALS:
            matches=sorted(set(m.group(0).casefold() for m in re.finditer(pattern,text,re.I)))
            if matches:
                for k in keys:hits.setdefault(k,{}).setdefault(ref,set()).update(matches)
    return {k:{ref:sorted(v) for ref,v in sorted(rows.items())} for k,rows in sorted(hits.items())}


def catalog():
    from . import craftsmanship as C
    return {'schema':'studio-capability-catalog/v1','coverage_target_percent':TARGET,'families':ROWS,'empirical_axes':EMPIRICAL_AXES,'empirical_inputs':EXPERIMENT_INPUTS,'specific_route_anchors':{k:sorted(v) for k,v in ROUTE_ANCHORS.items()},
            'construction_methodologies':C.catalog(),'construction_operations':C.operation_catalog(),'scanner_signals':[{'pattern':p,'families':list(k)} for p,k in SIGNALS],
            'native_capability_tags':{**{x:CAP_TAGS.get(x,'feature_binding') for x in T.CAPABILITIES},**CAP_TAGS},
            'scope':'Bounded instrument families and alternatives. Authored semantic applicability and saturation; no automatic artistic optimality claim.'}


def contexts(policy):
    d,src=policy['design'],policy['source'];subs={x['id']:x for x in d['subjects']};req={x['id']:x for x in d['requirements']}
    result={}
    for b in d['beats']:
        i=b['index'];a,z=b['shots'][0]['interval'][0],b['shots'][-1]['interval'][1]
        active=[x for x in d['instances'] if max(a,x['interval'][0])<min(z,x['interval'][1])]
        facts={'beat':b,'source_beat':src['beats'][i],'scope':d['scope'],'rights':d['rights'],'source_mode':src['mode'],'source_audio':src['audio'],'thesis':d['thesis']}
        if 'art_direction' in d:facts['art_direction']=d['art_direction']
        facts.update({'requirement:'+k:req[k] for k in b['requirements']})
        facts.update({'instance:'+x['id']:x for x in active});facts.update({'subject:'+x['subject']:subs[x['subject']] for x in active})
        facts.update({'interface:'+x['id']:x for x in d['interfaces'] if max(a,x['interval'][0])<min(z,x['interval'][1])})
        required={k:['beat'] for k in BASE};forbidden={}
        if 'art_direction' in facts:required['creative_treatment'].append('art_direction')
        def add(key,ref):required.setdefault(key,[]).append(ref)
        if src['audio']['present']:
            add('sound','source_audio')
            if src['mode']!='reference':add('speech_preparation','source_audio')
        if src['mode'] in ('reference','hybrid'):add('reference_intelligence','source_mode')
        else:forbidden.update({k:'source_mode' for k in REFERENCE_ONLY})
        if src['mode']=='reference':forbidden.update({k:'source_mode' for k in REFERENCE_PROTECTED})
        for x in active:
            k=subs[x['subject']]['kind'];ref='instance:'+x['id']
            if k in ('character','articulated_rig'):add('character_identity',ref);add('body_performance',ref)
            if k=='articulated_rig':add('rigging',ref)
            if k=='prop':add('prop',ref)
            if k=='effect':add('weather',ref)
            if any(y['position']!=x['keys'][0]['position'] for y in x['keys'][1:]) and k in ('character','articulated_rig'):add('motion',ref)
            if x.get('content'):add('graphics',ref)
            for tag in x['capabilities']:add(CAP_TAGS.get(tag,'feature_binding'),ref)
        for k in b['requirements']:
            r=req[k];ref='requirement:'+k
            for capability in {'material':('materials',),'content':('graphics',),'interaction':('physics',),'performance':('body_performance',),'camera':('camera',),'lighting':('lighting',),'audio':('sound',),'editorial':('editorial',),'continuity':('continuity',)}.get(r['kind'],()):add(capability,ref)
        # An explicit typed feature wins over a broad mode heuristic; the native
        # verifier still rejects any actual violation of protected reference audio.
        for k in required:forbidden.pop(k,None)
        result[str(i)]={'interval':[a,z],'facts':facts,'required':{k:sorted(set(v)) for k,v in required.items()},'forbidden':forbidden,'scanner_hints':scanner(facts)}
    return result


def _policy(s):
    from .progressive import policy
    return policy(s)


def _identity(s):
    p=_policy(s)
    return {'design_sha256':K.canonical(p['design']),'source_sha256':K.canonical(p['source']),'catalog_sha256':K.canonical(catalog())}


def _text(value,label):
    K.text(value,label)
    K.need(value.strip().casefold() not in {'not needed','n/a','none','na','no','yes','pending','todo','not applicable','unused','ok','pass','done'},'Specific evidence-based '+label+' required')


def _basis(row,ctx):
    b=row['basis'];K.need(isinstance(b,list) and b and len(b)==len(set(b)) and set(b)<=set(ctx['facts']),'Cite current beat, source, requirement or instance facts')
    return b


def _depth(family,heat,ctx=None):
    depth=3 if heat==3 and family in PEAK else 2 if heat>=2 and family in PEAK else 1
    if ctx and family in EMPIRICAL_AXES and any(ref.startswith('requirement:') and ctx['facts'][ref]['kind'] in ('performance','interaction','camera','lighting','audio','editorial','material','content') for ref in ctx['required'].get(family,[])):
        depth=max(depth,2)
    return depth


def plan_template(root):
    s,_=K.load(root);ctx=contexts(_policy(s))
    return {'schema':PLAN,**_identity(s),'reviewer':'','beats':{i:{'heat':None,'heat_reason':'','capabilities':{k:{'classification':'pending','depth':'none','basis':sorted(set(ctxrow['required'].get(k,[ctxrow['forbidden'].get(k,'beat')]))|set(ctxrow['scanner_hints'].get(k,{}))),'reason':'','routes':{}} for k,spec in ROWS.items()}} for i,ctxrow in ctx.items()},'context':ctx,'catalog':catalog()}


def validate_plan(s,r):
    K.fields(r,('schema','design_sha256','source_sha256','catalog_sha256','reviewer','beats'),('context','catalog'))
    K.need(r['schema']==PLAN and all(r[k]==v for k,v in _identity(s).items()),'Capability plan is stale or for another design/source/catalogue')
    _text(r['reviewer'],'capability plan reviewer');ctx=contexts(_policy(s));K.need(isinstance(r['beats'],dict) and set(r['beats'])==set(ctx),'Capability discovery must cover every beat')
    for i,b in r['beats'].items():
        K.fields(b,('heat','heat_reason','capabilities'));K.integer(b['heat'],0,3,'Capability heat');_text(b['heat_reason'],'heat rationale');c=ctx[i];rows=b['capabilities'];K.need(isinstance(rows,dict) and set(rows)==set(ROWS),'Capability discovery must classify every catalogue family in beat '+i)
        for k,x in rows.items():
            K.fields(x,('classification','depth','basis','reason','routes'));cl=x['classification'];K.need(cl in ('required','beneficial','not_applicable','unsupported'),'Unresolved applicability: '+i+'/'+k);_basis(x,c);_text(x['reason'],'applicability rationale');K.need(x['depth'] in DEPTH,'Invalid execution depth')
            K.need(set(c['scanner_hints'].get(k,{}))<=set(x['basis']),'Review every source/design SCANNER hint: '+i+'/'+k)
            if k in c['required']:K.need(cl=='required' and set(c['required'][k])<=set(x['basis']),'Cannot omit or weaken typed required capability: '+i+'/'+k)
            if k in c['forbidden']:K.need(cl=='not_applicable' and c['forbidden'][k] in x['basis'],'Protected source mode excludes capability: '+i+'/'+k)
            relevant=cl in ('required','beneficial');K.need((DEPTH.index(x['depth'])>=_depth(k,b['heat'],c)) if relevant else x['depth']=='none','Insufficient or inappropriate depth: '+i+'/'+k)
            routes=x['routes'];K.need(isinstance(routes,dict) and set(routes)==(set(ROWS[k]['routes']) if relevant or cl=='unsupported' else set()),'Review all alternatives for relevant/unsupported capability; omit routes for inapplicable family: '+i+'/'+k);selected=[]
            for name,y in routes.items():
                K.fields(y,('decision','reason','inputs'));K.need(y['decision'] in ('selected','deferred','rejected','unavailable','not_applicable'),'Unresolved candidate route');_text(y['reason'],'candidate route rationale')
                inputs=y['inputs'];K.need(isinstance(inputs,dict) and set(inputs)==set(ROWS[k]['routes'][name]),'Review all registered input prerequisites: '+name)
                for fact,v in inputs.items():
                    K.fields(v,('status','basis','observation'));K.need(v['status'] in ('available','obtainable','missing','not_applicable'),'Unknown prerequisite status');_basis(v,c);_text(v['observation'],'prerequisite observation')
                if y['decision']=='selected':
                    K.need(all(v['status'] in ('available','obtainable') for v in inputs.values()),'Selected route has unresolved prerequisites: '+name);selected.append(name)
                if not relevant:K.need(y['decision'] not in ('selected','deferred') or cl=='unsupported' and y['decision']=='deferred','Excluded capability cannot select or defer a route')
            if c['facts']['source_mode']=='reference' and k=='sound':K.need((set(selected)|{n for n,v in routes.items() if v['decision']=='deferred'})<= {'protected soundtrack','direct playback'},'Reference soundtrack cannot be redesigned')
            if c['facts']['source_mode']=='reference' and k=='speech_preparation':K.need((set(selected)|{n for n,v in routes.items() if v['decision']=='deferred'})<= {'protected soundtrack'},'Reference speech/audio is protected')
            if cl=='beneficial':K.need(selected or any(y['decision']=='deferred' for y in routes.values()),'Relevant beneficial family requires a selected or deferred instrument: '+i+'/'+k)
            if cl=='required':K.need(bool(selected),'Required capability needs a supported selected route: '+i+'/'+k)
            if cl=='unsupported':K.need(routes and any(y['decision']=='deferred' for y in routes.values()) and all(y['decision']!='selected' for y in routes.values()),'Unsupported capability needs an explicit deferred instrument and unavailable prerequisite/representation rationale')
    return {k:r[k] for k in ('schema','design_sha256','source_sha256','catalog_sha256','reviewer','beats')}


def _record(root,s,event):
    from .progressive import _artifact
    return _artifact(root,s,event)


def plan_proof(root,s):
    r,e=_record(root,s,'capability_plan');validate_plan(s,r)
    return r,e


def register_plan(root,generation,r):
    from . import progressive as F, progressive_design as D
    root=Path(root)
    with K.locked(root):
        s,g=K.load(root);K._generation(s,generation);D.current_source(root,_policy(s),native=True)
        K.need(not (root/'release.json').exists(),'Released production is immutable')
        # Planning is required by engineering, but can be prepared immediately
        # after enrollment, without manufacturing or rendering privileges.
        r=validate_plan(s,r);prior=N.last_event(s,'capability_plan')
        if prior:
            old,_=_record(root,s,'capability_plan')
            for i,b in old['beats'].items():
                K.need(i in r['beats'],'Cannot remove prior capability beat')
                for k,x in b['capabilities'].items():
                    if x['classification']=='required':K.need(r['beats'][i]['capabilities'][k]['classification']=='required','Cannot erase previously registered mandatory capability: '+i+'/'+k)
                    if x['classification'] in ('beneficial','unsupported'):K.need(r['beats'][i]['capabilities'][k]['classification'] in ('required','beneficial','unsupported'),'Previously relevant capability needs explicit audit disposition: '+i+'/'+k)
                    for name,v in x['routes'].items():
                        if v['decision'] in ('selected','deferred'):K.need(r['beats'][i]['capabilities'][k]['routes'].get(name,{}).get('decision') in ('selected','deferred'),'Previously applicable instrument requires use or evidenced waiver: '+i+'/'+k+'/'+name)
        return F._register(root,s,'capability_plan',F._dir(root,'progressive/capabilities')/f'plan_{generation+1}.json',r)


def _current(root,s,cid):
    from . import elevation as E
    c,e,_=E._current(root,s,cid);p=E.proof(root,s);K.need(p['candidate']==cid,'Capability audit requires current elevated candidate');return c,e,p


def _native_context(root,s,c,e):
    """Read only registered candidate snapshots and verified production artifacts."""
    from . import progressive as F, craftsmanship as C
    base=K.safe_file(root,e['path']).parent
    docs={name:K.read(K.safe_file(base,name)) for name in ('plan.json','direction.json','preview_report.json','preview_review.json')}
    if 'cinematic.json' in c['files']:docs['cinematic.json']=K.read(K.safe_file(base,'cinematic.json'))
    reh,re=N.verify_rehearsal(root,s);bindings=N.bindings(root,s)
    craft={}
    for sid,sub in N.subject_map(s).items():
        if sub['route']=='construct':craft[sid]={'plan':C.current_plan(root,sid),'m5':F._craft(root,s,sid,5),'adoption':N.adoption(root,s,sid)}
    return docs,reh,re,bindings,craft


def _anchors(root,s,c,e,native,i,family,ctx=None,cache=None):
    """Enumerate relevant, machine-resolved evidence; no arbitrary caller paths."""
    docs,reh,re,bindings,craft=native;ctx=ctx or contexts(_policy(s))[i];a,z=ctx['interval'];beat=docs['plan.json']['beats'][int(i)];allowed={};cache={} if cache is None else cache
    for name in ROWS[family]['anchors']:
        key=(i,name)
        if key in cache:
            if cache[key] is not None:allowed[name]=cache[key]
            continue
        if name=='source':value={'source':_policy(s)['source'],'beat':ctx['facts']['source_beat']}
        elif name=='film':value={'pixels':c['pixels'],'audio':c['audio'],'film_sha256':c['files']['film.mp4']}
        elif name=='audio':
            if c['audio'] is None:continue
            value={'decoded_audio':c['audio'],'film_sha256':c['files']['film.mp4']}
        elif name=='preview':value=docs['preview_report.json']
        elif name=='review':value=docs['preview_review.json']
        elif name=='direction':value=docs['direction.json']
        elif name=='cinematic':
            if 'cinematic.json' not in docs:continue
            value=docs['cinematic.json']
        elif name=='rehearsal':value={'report_sha256':re['report_sha256'],'beat':reh['beats'][int(i)],'interfaces':reh.get('interfaces',{})}
        elif name=='binding':value=[b for b in bindings if max(a,b['start_frame'])<min(z,b['end_frame'])]
        elif name=='construction':value={k:v for k,v in craft.items() if 'subject:'+k in ctx['facts']}
        elif name=='cast':value={k:v for k,v in docs['plan.json'].get('cast',{}).items() if k in beat.get('place',{})}
        elif name=='comparison':
            from . import elevation as E
            findings,closed=E._frontier(root,s);value={k:v for k,v in closed.items() if 'experiment_sha256' in v and max(a,findings[k]['finding']['interval'][0])<min(z,findings[k]['finding']['interval'][1])}
        else:
            value=beat
            for part in name.split('.'):
                value=value.get(part) if isinstance(value,dict) else None
        cache[key]=K.canonical(value) if value else None
        if cache[key] is not None:allowed[name]=cache[key]
    return allowed


def audit_template(root,cid):
    s,_=K.load(root);plan,pe=plan_proof(root,s);c,e,p=_current(root,s,cid);native=_native_context(root,s,c,e);ctx=contexts(_policy(s));beats={};available={};cache={}
    for i,b in plan['beats'].items():
        a,z=ctx[i]['interval'];frames=sorted(int(n[7:-4]) for n in c['files'] if n.startswith('frames/') and n.endswith('.png') and a<=int(n[7:-4])<z);available[i]={k:_anchors(root,s,c,e,native,i,k,ctx[i],cache) for k in ROWS}
        beats[i]={k:{'disposition':'pending','observation':'','saturation':'','remaining':[],'frames':frames,'basis':x['basis'],'uses':{name:{'anchor':'','observation':''} for name,y in x['routes'].items() if y['decision']=='selected'},'depth_achieved':'none','finding_ids':[],'route_waivers':{name:{'observation':'','finding_ids':[]} for name,y in x['routes'].items() if y['decision']=='deferred'}} for k,x in b['capabilities'].items()}
    return {'schema':AUDIT,**_identity(s),'plan_sha256':pe['sha256'],'candidate':cid,'candidate_sha256':e['sha256'],'critique_sha256':p['critique_sha256'],'reviewer':'','beats':beats,'available_evidence':available}


ROUTE_ANCHORS={'motion.contacts':{'motion.contacts'},'motion.attachments':{'motion.attachments'},'motion.gaze':{'motion.gaze'},'motion.dialogue':{'motion.dialogue'},'native timed raincloud':{'physics'},'Bounce native actions':{'do','place'},'native place':{'place'},'native facial timeline':{'facial'},'native lighting rig':{'cinematic','direction','set'},'native foley':{'audio','sound_cues'},'protected soundtrack':{'audio','source','film'},'registered exact binding':{'binding'},'native mesh relationship':{'rehearsal'},'native mesh distance/clearance':{'rehearsal'},'candidate comparison':{'comparison'},'restore-candidate':{'comparison'}}

def subject_experiments(root,s,ctx,family,cache):
    kinds={'character_identity':{'character','articulated_rig'},'prop':{'prop'},'environment':{'set'}}.get(family)
    if not kinds:return []
    from . import progressive as F, design_selection as S, design_exploration as X
    subjects=[v for key,v in ctx['facts'].items() if key.startswith('subject:') and v['kind'] in kinds and X.required(s,v['id'])['required']]
    if not subjects:return []
    if 'subject_experiments' not in cache:
        S.proof(root,s);record,event=F._artifact(root,s,'design_selection');cache['subject_experiments']=(record,event)
    record,event=cache['subject_experiments'];out=[]
    for sub in subjects:
        evidence=record['dependencies'][sub['id']]['exploration'];trials=[t for runs in evidence['trials'].values() for t in runs]
        inspected=([evidence['inspection']] if evidence.get('inspection') else [])+evidence.get('additional_inspections',[])
        proofs={t['run']:t for t in trials+inspected}
        chosen=evidence.get('selected_run');compared=evidence.get('compared_runs',[])
        if not evidence['floor']['required'] or not chosen or not compared or not set([chosen,*compared])<=set(proofs):return []
        out.append({'subject':sub['id'],'comparison_sha256':event['sha256'],'selected_sha256':proofs[chosen]['manifest_sha256'],'trial_sha256s':[proofs[t]['manifest_sha256'] for t in compared]})
    return out


def validate_audit(root,s,r,*,native=None,current=None):
    from . import elevation as E
    K.fields(r,('schema','design_sha256','source_sha256','catalog_sha256','plan_sha256','candidate','candidate_sha256','critique_sha256','reviewer','beats'),('available_evidence',))
    K.need(r['schema']==AUDIT and all(r[k]==v for k,v in _identity(s).items()),'Capability audit stale or from another design/source/catalogue')
    plan,pe=plan_proof(root,s);K.need(r['plan_sha256']==pe['sha256'],'Capability plan changed');c,e,p=current or _current(root,s,r['candidate']);K.need(r['candidate_sha256']==e['sha256'] and r['critique_sha256']==p['critique_sha256'],'Capability audit must match current candidate and critique');_text(r['reviewer'],'capability audit reviewer');K.need(r['reviewer']!=plan['reviewer'],'Saturation audit requires a distinct reviewer label');native=native or _native_context(root,s,c,e);ctx=contexts(_policy(s));K.need(isinstance(r['beats'],dict) and set(r['beats'])==set(ctx),'Audit every source beat')
    critique=E._read(root,N.last_event(s,'elevation_critique'))['review'];heats={str(b['index']):b['heat'] for b in critique['beats']};findings,closed=E._frontier(root,s);summary=Counter();instruments=Counter();proofs={};cache={};mapped_findings=set()
    for i,rows in r['beats'].items():
        b=plan['beats'][i];K.need(b['heat']>=heats[i],'Critic heat exceeds planned depth; revise capability plan for beat '+i);K.need(isinstance(rows,dict) and set(rows)==set(ROWS),'Audit must rescan every capability family: '+i);a,z=ctx[i]['interval'];proofs[i]={}
        for k,x in rows.items():
            label=i+'/'+k;y=b['capabilities'][k];cl=y['classification'];K.fields(x,('disposition','observation','saturation','remaining','frames','basis','uses','depth_achieved','finding_ids','route_waivers'));_text(x['observation'],'actual capability observation');_text(x['saturation'],'positive opportunity and saturation assessment');_basis(x,ctx[i]);K.need(set(y['basis'])<=set(x['basis']),'Audit omitted planned source/design facts: '+label);K.need(x['remaining']==[],'Unresolved capability opportunities: '+label)
            fs=x['frames'];K.need(isinstance(fs,list) and fs and len(fs)==len(set(fs)) and all(type(f) is int and a<=f<z and f'frames/{f}.png' in c['files'] for f in fs),'Cite actual registered candidate samples inside beat: '+label)
            fids=x['finding_ids'];K.need(isinstance(fids,list) and len(fids)==len(set(fids)) and all(f in findings and f in closed and closed[f]['candidate']==c['id'] and max(a,findings[f]['finding']['interval'][0])<min(z,findings[f]['finding']['interval'][1]) for f in fids),'Capability findings must be resolved against current beat/candidate: '+label)
            mapped_findings.update(fids)
            disp=x['disposition'];selected={name for name,v in y['routes'].items() if v['decision']=='selected'};deferred={name for name,v in y['routes'].items() if v['decision']=='deferred'};uses=x['uses'];K.need(isinstance(uses,dict),'Capability route evidence must be an object');K.need(x['depth_achieved'] in DEPTH,'Unknown achieved depth');relevant=cl in ('required','beneficial','unsupported')
            if relevant:summary['applicable']+=1;instruments['applicable']+=len(selected|deferred)
            if cl=='required':K.need(disp=='used','Required capability cannot be waived or excluded: '+label)
            waivers=x['route_waivers'];expected_waivers=deferred|(selected if disp=='waived' else set());K.need(isinstance(waivers,dict) and set(waivers)==expected_waivers,'Account for every unused applicable instrument: '+label)
            for name,w in waivers.items():
                K.fields(w,('observation','finding_ids'));_text(w['observation'],'instrument-specific exclusion observation');ids=w['finding_ids'];K.need(isinstance(ids,list) and ids and len(ids)==len(set(ids)) and set(ids)<=set(fids) and all(findings[f]['finding']['kind']=='opportunity' and findings[f]['finding']['severity']=='optional' and closed[f]['disposition'] in ('disproven','protected_conflict','resource_limited') for f in ids),'Instrument waiver needs current evidenced optional finding: '+label+'/'+name)
            instruments['waived']+=len(waivers)
            if not relevant:
                K.need(disp==cl and not uses and x['depth_achieved']=='none' and not fids,'Excluded or unsupported capability must be re-evaluated, not falsely credited: '+label);summary[cl]+=1;continue
            if disp=='used':
                K.need(cl!='unsupported','Unsupported capability cannot be credited as used');K.need(selected and set(uses)==selected and DEPTH.index(x['depth_achieved'])>=DEPTH.index(y['depth']),'All selected routes and planned depth need evidence: '+label)
                available=_anchors(root,s,c,e,native,i,k,ctx[i],cache);routeproof={}
                for name,u in uses.items():
                    K.fields(u,('anchor','observation'));K.need(u['anchor'] in available and (name not in ROUTE_ANCHORS or u['anchor'] in ROUTE_ANCHORS[name]),'Missing relevant current native/source evidence: '+label+'/'+name);_text(u['observation'],'route-specific execution observation');routeproof[name]={'anchor':u['anchor'],'sha256':available[u['anchor']]}
                operation_proofs={}
                if k in ('procedural_modeling','articulated_modeling','sculpting','rigging','architecture','graphics','display','prop','environment','character_identity'):
                    for sid,v in native[4].items():
                        if 'subject:'+sid not in ctx[i]['facts']:continue
                        m=v['m5'];ops=m.get('native_obligations',{})
                        if ops:operation_proofs[sid]={'candidate':m['candidate'],'manifest_sha256':m['manifest_sha256'],'model_sha256':m['model_sha256'],'evaluated_operations':ops}
                if k=='sculpting' and selected & {'visual sculpt','visual native-sculpt','visual sculpt-assembly','visual sculpt-rig','Blender sculpting','visual foundation-edit','visual native-foundation-edit'}:
                    actual_sculpt={}
                    for sid,op in operation_proofs.items():
                        edits={n:v for n,v in op['evaluated_operations'].items() if n.startswith('edited:') and v.get('pass') is True and any(q['tool']!='subdivide' and q['input_sha256']!=q['output_sha256'] for q in v.get('evidence',{}).get('operations',[]))}
                        if edits:actual_sculpt[sid]={'evaluated_edits':edits}
                    for sid in {v['id'] for f,v in ctx[i]['facts'].items() if f.startswith('subject:') and v['route']=='reuse' and v['kind']!='effect'}:
                        key='sculpt_registry:'+sid
                        if key not in cache:cache[key]=N.adoption(root,s,sid)['dependency']
                        dep=cache[key]
                        if 'custom_sculpted_geometry' in dep['capabilities'] or dep.get('atelier',{}).get('foundation_edits'):actual_sculpt[sid]={'registry_revision':dep['revision'],'verified_files':dep['files']}
                    K.need(actual_sculpt,'Sculpting requires bound sculpted geometry or evaluated changing sculpt operations, not an inspection or mesh label: '+label)
                    operation_proofs['sculpt_lineage']=actual_sculpt
                experiments=empirical_evidence(k,fids,findings,closed,ctx[i],selected);subject_trials=[]
                if DEPTH.index(y['depth'])>=2 and k in EMPIRICAL_AXES and not (k=='sound' and selected=={'protected soundtrack'}):
                    if not experiments:subject_trials=subject_experiments(root,s,ctx[i],k,cache)
                    K.need(experiments or subject_trials,'Enhanced or peak artistic depth requires an interval-bound comparative experiment for '+label)
                if cl=='required':summary['required_used']+=1
                summary['used']+=1;instruments['used']+=len(selected);proofs[i][k]={'routes':routeproof,'frames':{str(f):c['files'][f'frames/{f}.png'] for f in fs},'depth':x['depth_achieved'],'waived_routes':waivers,'experiments':experiments,'subject_trials':subject_trials,'operation_proofs':operation_proofs,'evidence_scope':'verified artifact identity, required local comparisons and authored observations; not per-function invocation telemetry'}
            else:
                K.need(cl in ('beneficial','unsupported') and disp=='waived' and not uses and x['depth_achieved']=='none','Only beneficial capability can be waived: '+label)
                K.need(fids and all(findings[f]['finding']['kind']=='opportunity' and findings[f]['finding']['severity']=='optional' and closed[f]['disposition'] in ('disproven','protected_conflict','resource_limited') for f in fids),'Waiver requires current evidenced rejected experiment, protected conflict or authorized resource limit: '+label);summary['waived']+=1
                if cl=='unsupported':summary['unsupported']+=1
                proofs[i][k]={'waived_routes':waivers,'frames':{str(f):c['files'][f'frames/{f}.png'] for f in fs},'evidence_scope':'resolved optional opportunity; not credited as utilization'}
    K.need(mapped_findings==set(findings),'Every registered elevation finding must be mapped to a capability assessment')
    K.need(summary['applicable']>0 and summary['used']+summary['waived']==summary['applicable'],'Incomplete capability utilization accounting')
    # The historical target is not a license to omit requirements. Every miss is
    # accounted for even above the target; below it, explicit waivers are required.
    counts={k:summary[k] for k in ('applicable','required_used','used','waived','not_applicable','unsupported')};counts['coverage_percent']=round(100*summary['used']/summary['applicable'],6);counts['target_percent']=TARGET;counts['target_met']=100*summary['used']>=TARGET*summary['applicable'];counts['all_misses_evidenced']=True
    K.need(instruments['applicable']>0 and instruments['used']+instruments['waived']==instruments['applicable'],'Incomplete instrument accounting')
    counts['instruments']={k:instruments[k] for k in ('applicable','used','waived')};counts['instruments'].update(coverage_percent=round(100*instruments['used']/instruments['applicable'],6),target_percent=TARGET,target_met=100*instruments['used']>=TARGET*instruments['applicable'],all_misses_evidenced=True)
    return {'summary':counts,'evidence':proofs,'scope':'Authored relevance, alternative selection, execution depth and saturation review bound to verified source/candidate artifacts; no proof of absolute optimality or automatic per-tool invocation.'}


def register_audit(root,generation,r):
    from . import progressive as F
    root=Path(root)
    with K.locked(root):
        s,g=K.load(root);K._generation(s,generation);K.need(not (root/'release.json').exists(),'Released production is immutable');result=validate_audit(root,s,r);clean={k:v for k,v in r.items() if k!='available_evidence'};return F._register(root,s,'capability_audit',F._dir(root,'progressive/capabilities')/f'audit_{generation+1}.json',{'review':clean,'result':result})


def proof(root,s):
    record,event=_record(root,s,'capability_audit');result=validate_audit(root,s,record['review']);K.need(result==record['result'],'Capability evidence or utilization calculation changed');return {'report_sha256':event['sha256'],'plan_sha256':record['review']['plan_sha256'],'candidate_sha256':record['review']['candidate_sha256'],'summary':result['summary'],'scope':result['scope']}


def status(root):
    s,_=K.load(root);result={'plan_current':False,'audit_current':False,'coverage':None}
    try:r,e=plan_proof(root,s);result.update(plan_current=True,plan_sha256=e['sha256'])
    except (ValueError,OSError,KeyError,TypeError) as exc:result['plan_blocker']=str(exc);return result
    try:p=proof(root,s);result.update(audit_current=True,coverage=p['summary'],audit_sha256=p['report_sha256'])
    except (ValueError,OSError,KeyError,TypeError,IndexError) as exc:result['audit_blocker']=str(exc)
    return result


def main(argv=None):
    import json
    ap=argparse.ArgumentParser(prog='production_studio.py capabilities');sub=ap.add_subparsers(dest='op',required=True)
    sub.add_parser('catalog')
    for op in ('plan-template','plan','audit-template','audit','status','report'):
        p=sub.add_parser(op);p.add_argument('project')
        if op=='audit-template':p.add_argument('candidate')
        if op in ('plan','audit'):p.add_argument('input',type=Path);p.add_argument('--generation',type=int,required=True)
    a=ap.parse_args(argv)
    if a.op=='catalog':r=catalog()
    else:
        root=project(a.project)
        if a.op=='plan-template':r=plan_template(root)
        elif a.op=='plan':r=register_plan(root,a.generation,K.read(a.input))
        elif a.op=='audit-template':r=audit_template(root,a.candidate)
        elif a.op=='audit':r=register_audit(root,a.generation,K.read(a.input))
        elif a.op=='status':r=status(root)
        else:
            s,_=K.load(root);p=proof(root,s);record,_=_record(root,s,'capability_audit');r={'proof':p,**record}
    print(json.dumps(r,indent=2,ensure_ascii=False));return 0
