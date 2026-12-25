"""Execute one compiled coordinator task inside the isolated runtime."""
from pathlib import Path
import copy, json, math, shutil, sys, subprocess, importlib
from reference_engine.common import ROOT, read, write, digest, project, run
from . import workflow, audit, review
from .coordination import need, relfile, SOLVERS


def environment():
    """Required local media/math dependencies; Blender is verified at render time."""
    mods={}
    for name in ('numpy','scipy','cv2','PIL','yaml','skimage','soundfile'):
        module=importlib.import_module(name);mods[name]=str(getattr(module,'__version__','unknown'))
    tools={}
    for name in ('ffmpeg','ffprobe'):
        p=shutil.which(name);need(p is not None,name+' unavailable');p=Path(p).resolve();tools[name]={'path':str(p),'sha256':digest(p),'version':run([p,'-version'],capture_output=True,text=True).stdout.splitlines()[0]}
    return {'python':sys.version,'executable':str(Path(sys.executable).resolve()),'modules':mods,'tools':tools}


def character_inputs(recipe):
    """Bind the known file-bearing character fields to the copied recipe directory."""
    d=read(recipe);base=recipe.parent
    for k in ('atlas','face_decal'):
        if k in d:relfile(base,d[k])
    for path in d.get('references',[]):relfile(base,path)
    for path in d.get('templates',{}).values():relfile(base,path)
    for overlay in d.get('overlays',[]):relfile(base,overlay['image'])
    for field in ('hair','identity_accessories','clothing','accessories','attachments'):
        for comp in d.get(field,[]):
            for k in ('mesh','texture'):
                if k in comp:relfile(base,comp[k])
    for item in d.get('parts',{}).values():
        for k in ('mesh','texture'):
            if k in item:relfile(base,item[k])
    for k in ('normal','roughness_map','mask'):
        if k in d.get('fabric',{}):relfile(base,d['fabric'][k])
    for item in d.get('patches',[]):
        if 'mask' in item:relfile(base,item['mask'])


def prepare_dialogue(recipe_path,art,clock_doc):
    """Copy stems, synthesize declared speech, and translate beat-relative times once."""
    from audio_tools import expression,performance
    src=read(recipe_path);base=recipe_path.parent;duration=clock_doc['total_frames']/clock_doc['fps'];need(abs(src.get('duration',duration)-duration)<1e-8,'Dialogue duration differs from production clock')
    out=art/'dialogue_sources';out.mkdir();segments=[]
    for i,raw in enumerate(src['segments']):
        row=dict(raw);need(('file' in row)!=('speech' in row),'Dialogue segment needs one recording or expressive speech recipe')
        if 'beat' in row:
            b=row.pop('beat');offset=row.pop('offset',0);need('at' not in row and type(b) is int and 0<=b<len(clock_doc['segments']) and type(offset) in (int,float) and math.isfinite(offset),'Invalid beat-relative dialogue time');s=clock_doc['segments'][b];need(0<=offset<(s['end_frame']-s['start_frame'])/clock_doc['fps'],'Dialogue offset outside beat');row['at']=s['start_frame']/clock_doc['fps']+offset
        need('at' in row and 'offset' not in row,'Dialogue time is required')
        align=row.pop('align',False);need(type(align) is bool and not (align and row.get('phonemes')),'Choose explicit phonemes or alignment')
        if 'speech' in row:
            sp=read(relfile(base,row.pop('speech')));file=out/f'stem_{i:03d}.wav';report=expression.synthesize(sp,file);write(out/f'stem_{i:03d}_report.json',report);transcript=sp['text']
        else:
            source=relfile(base,row.pop('file'));file=out/f'stem_{i:03d}{source.suffix.lower()}';shutil.copyfile(source,file);transcript=row.pop('transcript',None)
        if align:
            need(isinstance(transcript,str) and transcript.strip(),'Dialogue alignment requires a transcript');alignment=performance.align(file,transcript);row['phonemes']=alignment['phonemes'];write(out/f'stem_{i:03d}_alignment.json',alignment)
        row['file']=file.name
        if 'room' in row:
            room=dict(row['room']);source=relfile(base,room['file']);target=out/f'room_{i:03d}{source.suffix.lower()}';shutil.copyfile(source,target);room['file']=target.name;row['room']=room
        segments.append(row)
    return {'duration':duration,'segments':segments},out


def clock(d,mode):
    if mode=='reference':
        m=read(d/'reference.json');fps=m['fps'] if 'fps' in m else 30
        segs=[{'shot_id':s['id'],'start_frame':s['start_frame'],'end_frame':s['end_frame']} for s in m['shots']]
        need(fps==30 and segs[-1]['end_frame']==m['total_frames'],'Reference clock mismatch')
    else:fps,segs=workflow.script_clock(d)
    need(type(fps) is int and fps>0 and segs and segs[0]['start_frame']==0 and all(x['end_frame']>x['start_frame'] for x in segs) and all(x['end_frame']==y['start_frame'] for x,y in zip(segs,segs[1:])),'Invalid production clock')
    return {'fps':fps,'total_frames':segs[-1]['end_frame'],'segments':segs}


def source_contract(p,old,mode):
    need(isinstance(p,dict) and isinstance(p.get('beats'),list) and isinstance(p.get('cast'),dict) and len(p['beats'])==len(old['beats']),'Manual plan changes beat count or schema')
    for a,b in zip(old['beats'],p['beats']):
        for k in ('text','shot_id','start_frame','end_frame'):
            if k in a:need(b.get(k)==a[k],'Manual plan changes immutable '+k)
    if mode=='reference':
        for k in ('schema','fps','source_sha256','total_frames'):need(p.get(k)==old[k],'Manual plan changes immutable '+k)
    return p


def simulation_schedule(spec,c):
    """Implicit source offsets are cumulative across ordered adjacent placements; explicit offsets permit cuts."""
    segs=c['segments'];last=None;end=0;result=[];required=0
    for row in spec['placements']:
        p=dict(row);i=p.pop('beat');need(0<=i<len(segs),'Simulation placement outside production clock');s=segs[i];length=s['end_frame']-s['start_frame']
        if 'start_frame' not in p:
            need(last is None or i==last+1,'Non-consecutive simulation placements require explicit source frame');p['start_frame']=end
        end=p['start_frame']+length;required=max(required,end);last=i;p['asset']=spec['asset'];result.append((i,p))
    return required,result


def run_task(doc,base,task,review_path=None):
    need(task['operation'] not in ('direction_review','preflight_stills','preview_selection','preview','final','preview_quality','final_quality','preview_review','final_review'),'Production rendering and acceptance require the production controller')
    name=doc['project'];mode=doc['mode'];d=project(name);art=ROOT/'coordination_artifacts';art.mkdir(exist_ok=True);op=task['operation'];v=task['params'];p=d/('reference_plan.json' if mode=='reference' else 'plan.json')
    def f(value,directory=False):return relfile(base,value,directory)
    def cli(*args):run([sys.executable,ROOT/'production_studio.py',*args],cwd=ROOT)
    def tool(*args):cli('tools',*args)
    def out(suffix):return art/(task['id']+suffix)
    def opts(obj,keys):return [str(z) for k in keys if k in obj for z in ('--'+k.replace('_','-'),obj[k])]
    def auth(obj):return [*opts(obj,('endpoint','model','key_env')),'--allow-external']
    def rights(obj):return opts(obj,('license','author','source'))
    def stable():
        c=read(art/'clock.json');need(clock(d,mode)==c,'Production clock changed after synchronization');return c
    def character_review():
        if 'tool_selection' in doc:
            from .tool_selection import validate_reviews
            report=art/('preview_selection' if op=='preview_review' else 'tool_selection')/'report.json'
            review=read(review_path)
            need(review.get('tool_selection_sha256')==digest(report),'Character review evidence changed')
            validate_reviews(read(report),review.get('character_reviews'),op=='preview_review')
    def simulate(spec,c,source,prefix):
        required,placements=simulation_schedule(spec,c)
        if spec['kind']=='evaluated':src=source
        else:
            src=art/(prefix+'_sequence');recipe=read(source);need(recipe.get('fps',c['fps'])==c['fps'],'Simulation FPS differs from production clock');need(recipe.get('frames',required)>=required,'Simulation recipe shorter than placements');default_frames=len(recipe['poses']) if spec['kind']=='garment' else max(2,required);recipe.update(fps=c['fps'],frames=recipe.get('frames',default_frames));recipe_path=art/(prefix+'_recipe.json');write(recipe_path,recipe);tool(SOLVERS[spec['kind']],recipe_path,src)
        manifest=read(src/'sequence.json');need(manifest['fps']==c['fps'] and len(manifest['frames'])>=required,'Simulation cache cannot cover production clock');tool('register-simulation',spec['asset'],src,*rights(spec))
        for i,(beat,placement) in enumerate(placements):
            path=art/(prefix+f'_placement_{i}.json');write(path,placement);tool('apply-simulation',name,beat,path)
        return {'asset':spec['asset'],'frames':len(manifest['frames']),'required_frames':required,'placements':[{'beat':b,'start_frame':x['start_frame']} for b,x in placements]}
    if op=='environment':write(art/'environment.json',environment());return
    need(environment()==read(art/'environment.json'),'Local media or numerical runtime changed; start a new job')
    if op=='prepare':
        workflow.initialize(name,mode,f(doc['source']),f(doc['reference']) if 'reference' in doc else None,doc.get('full_analysis',False),False,f(doc['cuts']) if 'cuts' in doc else None)
    elif op=='reference_brief':tool('reference-brief',name,out('.json'))
    elif op=='semantic':tool('semantic-evidence',name,*auth(v))
    elif op=='world':tool('world',f(v['recipe']),'--output',out('.json'))
    elif op=='fabrication':
        recipe=f(v['recipe'])
        if v['kind']=='world':tool('world',recipe,'--output',out('.json'))
        elif v['kind']=='prop':
            from fabrication_engine.publication import publish,inspect
            write(out('.json'),inspect(publish(recipe)['asset'],True))
        else:
            from fabrication_engine.photography import publish
            write(out('.json'),publish(recipe))
    elif op=='images':cli('visual','register-images',f(v['recipe']))
    elif op=='character':
        recipe=f(v['recipe']);character_inputs(recipe)
        if v['kind']=='managed':run([sys.executable,ROOT/'character_studio.py','build',recipe],cwd=ROOT)
        elif v['kind']=='import':cli('visual','import-character',recipe)
        else:
            target=out('_projection');cli('visual','project-outfit',recipe,target);cli('visual','publish-outfit',target/'outfit.json')
        from character_engine.library import validate_asset
        need(validate_asset(v['asset']) is not None,'Character was not published with managed identity')
    elif op=='visual':
        if v['kind'] in ('sculpt','sculpt-assembly'):
            if v['kind']=='sculpt':from visual_asset_engine.modeling.sculpt import publish
            else:from visual_asset_engine.modeling.sculpt_assembly import publish
            recipe=f(v['recipe']);spec=read(recipe);need(all(spec.get(k)==v[k] for k in ('asset','license','author','source')),'Sculpt rights or identity mismatch in sealed recipe');write(out('.json'),publish(recipe))
        elif v['kind'] in ('native-sculpt','sculpt-rig'):
            from visual_asset_engine.modeling.native_host import author,author_rig
            recipe=f(v['recipe']);spec=read(recipe);meta=spec['metadata'] if v['kind']=='native-sculpt' else spec['sculpt'];need(all(meta.get(k)==v[k] for k in ('asset','license','author','source')),'Native authoring rights or identity mismatch in sealed recipe')
            write(out('.json'),author(f(v['blend']),recipe) if v['kind']=='native-sculpt' else author_rig(recipe))
        else:tool(v['kind'],f(v['recipe']),out('.obj') if v['kind']=='hull' else out('_atlas'),'--register',v['asset'],*rights(v))
    elif op=='editorial_policy':
        from director_engine.creative.policy import authorize
        authorize(d,v['authorization'])
    elif op=='editorial_media':
        from director_engine.creative.media import register
        register(d,v['id'],f(v['file']),v['kind'],v['authorization'])
    elif op=='creative_prepare':
        # Preparation is intentionally before narration; creative cuts are compiled only after the clock.
        need(p.is_file(),'Creative source plan missing')
        if 'beat_groups' in v:
            from director_engine.creative.atelier import group_beats
            group_beats(d,v['beat_groups'])
    elif op=='creative_direction':
        from director_engine.creative.atelier import apply
        c=stable();apply(d,score=read(f(v['score'])) if 'score' in v else None,brief=v.get('brief',''),endpoint=v.get('endpoint'),model=v.get('model'),key_env=v.get('key_env'),allow_external=v.get('allow_external',False),images=v.get('images',False),clock=c);stable()
    elif op=='direction':
        if v['kind']=='manual':
            plan=source_contract(read(f(v['plan'])),read(p),mode)
            for b in plan['beats']:b['review']={'visual':False,'notes':''};b.pop('qc_waivers',None)
            if mode=='reference':plan['timeline_review']={'approved':False,'notes':''}
            write(p,plan)
        elif v['kind']=='automatic':
            from director_engine.automatic import build
            build(d,v['endpoint'],v['model'],v.get('key_env'),v['allow_external'])
            if 'cinematic' not in doc:
                overrides={}
                for b in read(p)['beats']:
                    on=b['shots'][0]['on'];on=on if isinstance(on,list) else [on];actors=[x for x in on if isinstance(x,str) and x in b['place']]
                    if actors:overrides[b['shot_id']]={'camera':{'frame_subjects':actors}}
                write(d/'cinematic.json',{'version':1,'defaults':{'profile':'cinematic','camera':{'collision':'warn'}},'shots':overrides})
        elif v['kind']=='local':tool('direct',name,'--cast',f(v['cast']),'--apply')
        else:tool('direct',name,*auth(v),*(['--images'] if v.get('images') else []),'--apply')
    elif op=='cinematic':shutil.copyfile(f(v['file']),d/'cinematic.json')
    elif op=='voice':
        if v['kind']=='aligned':
            from audio_tools.word_alignment import native_timings
            src=f(v['audio']);report=read(f(v['alignment']));text=(d/'script.txt').read_text(encoding='utf8');tm=native_timings(report,src,text)
            shutil.copyfile(src,d/'audio/vo.wav');write(d/'timings.json',tm);write(d/'word_alignment.json',report)
        elif v['kind']=='prepared':
            import soundfile as sf
            src=f(v['audio']);tm=read(f(v['timings']));words=(d/'script.txt').read_text().split();need(tm['words']==words and len(tm['times'])==len(words)>0,'Narration timing words do not match script')
            need(all(isinstance(t,list) and len(t)==2 and all(type(x) in (int,float) and math.isfinite(x) for x in t) and 0<=t[0]<=t[1]<=tm['duration']+1e-6 for t in tm['times']) and all(a[0]<=b[0] for a,b in zip(tm['times'],tm['times'][1:])),'Invalid narration word timings')
            with sf.SoundFile(src) as sound:need(sound.format=='WAV' and sound.frames>0 and abs(sound.frames/sound.samplerate-tm['duration'])<=.001+1/sound.samplerate,'Prepared WAV and timings disagree')
            shutil.copyfile(src,d/'audio/vo.wav');write(d/'timings.json',tm)
        else:
            if v['kind']=='recording':
                src=f(v['audio']);need(src.suffix.lower() in ('.wav','.mp3','.m4a','.ogg','.flac'),'Unsupported recording');shutil.copyfile(src,d/'audio'/('vo_raw'+src.suffix.lower()))
            else:
                import settings
                cfg=settings.load();cfg['voice']['allow_fallback']=False;write(ROOT/'settings.json',cfg)
            cli('voice',name,'--target',v['target'])
    elif op=='clock':write(art/'clock.json',clock(d,mode))
    elif op=='automatic_navigation':
        from director_engine.automatic import navigate
        c=stable();excluded=[(x['beat'],x['actor']) for k in ('motion','routes') for x in doc.get(k,[])]+[(x['beat'],x['actor']) for r in doc.get('rigs',[]) for x in r['placements']]
        navigate(d,c,excluded);stable()
    elif op=='motion':
        stable();src=f(v['file'])
        if v['kind']!='landmarks':tool(v['kind'],src,out('_world.json'));src=out('_world.json')
        if v.get('repair'):tool('repair-landmarks',src,out('_repaired.json'));src=out('_repaired.json')
        if v.get('auto_contact'):tool('auto-contact',src,out('_contact.json'));src=out('_contact.json')
        tool('apply-motion',name,v['beat'],v['actor'],src);stable()
    elif op=='rig':
        c=stable();mapping=None
        if 'blend' in v:blend=f(v['blend']);mapping=f(v['rig']) if 'rig' in v else None
        else:
            recipe=f(v['build_recipe']) if 'build_recipe' in v else out('_rig_recipe.json')
            if 'infer_mesh' in v:tool('infer-rig',f(v['infer_mesh']),recipe,out('_inference.json'))
            blend=out('.blend');mapping=out('_mapping.json');tool('build-rig',recipe,blend,mapping)
        if 'action' in v:action=f(v['action'])
        else:
            action=out('_action.json')
            if 'contacts' in v:tool('articulated-contact',f(v['landmarks']),f(v['contacts']),mapping,action,out('_contact_report.json'))
            else:tool('retarget',f(v['landmarks']),mapping,action)
        tool('register-rig',v['asset'],blend,action,'--collection',v['collection'],'--armature',v['armature'],*rights(v))
        measured=None
        if 'measure' in v:
            m=v['measure'];measured=out('_bounds.json');anchors=[z for a in m.get('anchors',[]) for z in ('--anchor',a)];tool('measure-rig',v['asset'],measured,'--head-bone',m['head_bone'],'--fps',c['fps'],*anchors)
        for a in v['placements']:
            bounds=measured or (f(a['bounds']) if 'bounds' in a else None)
            tool('apply-rig',name,a['beat'],a['actor'],v['asset'],*opts(a,('scale',)),*(['--bounds',bounds] if bounds else []),*(['--ground-mesh'] if a.get('ground_mesh') else []),*(['--attachments',f(a['attachments'])] if 'attachments' in a else []))
        stable()
    elif op=='route':
        stable();b=read(p)['beats'][v['beat']];spec=read(f(v['world']));need(spec['name']==b['set'],'Route world does not match placed set');start=b['place'][v['actor']][:2];terrain=spec.get('kind')=='terrain';cmd='terrain-route' if terrain else 'route';tool(cmd,f(v['world']),out('.json'),'--start',*start,'--goal',*v['goal'],*opts(v,('step','max_rise') if terrain else ('step','clearance')));tool('apply-route',name,v['beat'],v['actor'],out('.json'),'--gait',v.get('gait','walk'));stable()
    elif op=='starter_cast':
        stable();cast=out('.json');write(cast,v);tool('starter-cast',name,cast);stable()
    elif op=='starter':
        stable();placement=out('.json');write(placement,{k:x for k,x in v.items() if k not in ('beat','actor')});tool('starter-apply',name,v['beat'],v['actor'],placement);stable()
    elif op=='simulation':
        c=stable();simulate(v,c,f(v['recipe'],v['kind']=='evaluated'),task['id']);stable()
    elif op=='automatic_simulations':
        from director_engine.automatic import EFFECTS
        c=stable();report=read(d/'automatic_direction.json');plan=read(p);index={b['shot_id']:n for n,b in enumerate(plan['beats'])};results=[]
        explicit={s['asset'] for s in doc.get('simulations',[])}
        for i,e in enumerate(report.get('effects',[])):
            kind,preset=EFFECTS[e['preset']];asset=e['name'];need(asset not in explicit,'Automatic simulation conflicts with explicit asset')
            places=[{'beat':index[sid],'name':asset,'pos':e['position']} for sid in e['shot_ids']]
            if kind=='liquid':
                for row in places:row.update(color=[.35,.7,.9],roughness=.1,transmission=.9,ior=1.333,smooth=True)
            spec={'kind':kind,'asset':asset,'license':'MIT','author':'Roblox Reference Studio','source':'Built-in procedural preset; approximate reference interpretation','placements':places}
            required,_=simulation_schedule(spec,c);recipe=read(ROOT/'examples/simulation'/preset);recipe.update(fps=c['fps'],frames=max(2,required));recipe_path=out(f'_preset_{i}.json');write(recipe_path,recipe);results.append(simulate(spec,c,recipe_path,task['id']+f'_{i}'))
        write(d/'automatic_simulations.json',{'schema':'automatic-simulations/v1','decisions':results,'plan_sha256':digest(p),'review_required':True});stable()
    elif op=='dialogue':
        c=stable();recipe,sources=prepare_dialogue(f(v['recipe']),art,c)
        from audio_tools.performance import render
        result=render(recipe,sources,out('.wav'));write(out('_report.json'),result);tool('apply-dialogue',name,out('_report.json'),*(['--audio',out('.wav')] if mode!='reference' else []));stable()
    elif op=='staging_quality':
        from director_engine.staging import repair
        stable();repair(d,apply=v['repair']);stable()
    elif op=='continuity':stable();tool('continuity',name,art/'continuity.json')
    elif op=='tool_selection':
        from .tool_selection import run_preflight
        run_preflight(d,p,stable(),mode,art/op,v['motion_frames'],v.get('still_frames',0));stable()
    elif op=='amend_direction':
        stable();a=read(review_path);need(a['plan_sha256']==digest(p),'Amended plan changed');plan=read(p)
        for row in a['amendments']:
            b=plan['beats'][row['beat']];b['shots']=row['shots'];b['review']={'visual':False,'notes':''};b.pop('qc_waivers',None)
        write(p,plan);stable()
        from director_engine.continuity import review as check_continuity
        from reference_engine.runtime import town
        write(art/'continuity.json',check_continuity(plan,town().setinfo.SETS))
        if (d/'staging_quality.json').is_file():
            from director_engine.staging import repair
            repair(d,apply=False)
        selection=art/'tool_selection'
        if selection.is_dir():
            from .tool_selection import run_preflight
            old=read(selection/'report.json')
            shutil.rmtree(selection)
            run_preflight(d,p,stable(),mode,selection,old['frame_budget'],old.get('still_budget',0))
    else:raise ValueError('Unknown compiled task')


def main():
    recipe,base,graph,tid,*review_path=sys.argv[1:];doc=read(recipe);g=read(graph);task={'id':tid,'operation':tid,'params':{}} if tid=='amend_direction' and review_path else next(t for t in g['tasks'] if t['id']==tid);run_task(doc,Path(base),task,review_path[0] if review_path else None)

if __name__=='__main__':main()
