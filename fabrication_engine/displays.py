"""Immutable display artwork and random-access canonical frame scheduling."""
from bisect import bisect_right
from reference_engine.common import read,digest
from .contracts import *


def definitions(spec):
    raw=spec.get('displays',{})
    require(isinstance(raw,dict) and len(raw)<=8,'At most eight named display surfaces')
    total=0
    for surface,row in raw.items():
        identifier(surface);fields(row,('initial','states'),label='display')
        states=row['states'];require(isinstance(states,dict) and 2<=len(states)<=(256 if surface in spec.get('programs',{}) else 32),'Display needs 2–32 named states')
        total+=len(states);require(total<=(512 if spec.get('programs') else 64),'Display state budget exceeded')
        require(surface in spec['surfaces'] and 'artwork' in spec['surfaces'][surface],'Display must be an artwork-bearing surface')
        identifier(row['initial']);require(row['initial'] in states and states[row['initial']]==spec['surfaces'][surface]['artwork'],'Initial display artwork must match physical surface')
        for state,art in states.items():
            identifier(state);identifier(art);require(art in spec['artworks'],'Unknown display artwork')
            require(spec['artworks'][art]['size']==spec['artworks'][states[row['initial']]]['size'],'Display states need identical canvas dimensions')
        require(len(set(states.values()))==len(states),'Display states must refer to distinct artworks')
    return raw


def attachment(spec):
    if 'attachment' not in spec:return None
    row=fields(spec['attachment'],('anchors',),label='attachment');anchors=row['anchors']
    require(isinstance(anchors,dict) and 1<=len(anchors)<=64,'Attachment needs measured named anchors')
    for name,value in anchors.items():identifier(name);vector(value,3,-100,100,'normalized attachment anchor')
    return {'capabilities':['attachment'],'anchors':anchors,'joints':{}}


def build_atlases(stage,displays,surfaces,art,texture,positions,reports,programs=()):
    from .surfaces import atlas
    from .composition import png
    require(sum(len(x['states']) for x in displays.values())*texture.width*texture.height<=MAX_PIXELS*4,'Display atlas pixel budget exceeded')
    result={};count=0
    for name,row in sorted(displays.items()):
        states={}
        for state,art_id in sorted(row['states'].items()):
            mapped={**surfaces,name:{**surfaces[name],'artwork':art_id}}
            im,tiles=atlas(mapped,art);require(tiles==positions and im.size==texture.size,'Display changed physical UV layout')
            filename=f'fabrication_display_{count:03d}.png';count+=1;path=stage/filename;path.write_bytes(png(im))
            states[state]={'artwork':art_id,'file':filename,'sha256':digest(path),'pixel_sha256':reports[art_id]['pixel_sha256']}
        require(name in programs or len({s['pixel_sha256'] for s in states.values()})==len(states),'Display states must visibly differ')
        result[name]={'initial':row['initial'],'states':states}
    return result


def validate_atlases(spec,e,m):
    defs=definitions(spec);actual=e.get('displays',{});require(set(actual)==set(defs),'Display evidence mismatch');count=0;names=set()
    w,h=e['atlas_size'];require(sum(len(x['states']) for x in defs.values())*w*h<=MAX_PIXELS*4,'Display atlas pixel budget exceeded')
    for name,row in sorted(defs.items()):
        got=actual[name];require(got['initial']==row['initial'] and set(got['states'])==set(row['states']),'Display state evidence mismatch')
        for state,art in sorted(row['states'].items()):
            r=got['states'][state];filename=f'fabrication_display_{count:03d}.png';count+=1;names.add(filename)
            require(r=={'artwork':art,'file':filename,'sha256':m['files'].get(filename),'pixel_sha256':e['artworks'][art]['pixel_sha256']} and filename in m['files'],'Display atlas dependency mismatch')
        require(name in spec.get('programs',{}) or len({s['pixel_sha256'] for s in got['states'].values()})==len(got['states']),'Display states must visibly differ')
    require(names=={n for n in m['files'] if n.startswith('fabrication_display_')},'Unexpected display atlas')


def asset_displays(asset):
    from physics_engine import assets
    d,m=assets.get(asset)
    if 'fabrication_evidence.json' not in m['files']:return {}
    e=read(d/'fabrication_evidence.json');return {**e.get('displays',{}),**e.get('streams',{})}


def validate_tracks(asset,raw,total=None):
    defs=asset_displays(asset);require(defs and isinstance(raw,dict) and set(raw)==set(defs),'Display tracks must cover every published display surface')
    for surface,keys in raw.items():
        require(isinstance(keys,list) and 1<=len(keys)<=4096,'Invalid display track count');previous=-1
        for key in keys:
            require(isinstance(key,list) and len(key)==2,'Display key must be [canonical frame, state]');f=integer(key[0],0,(total-1) if total is not None else 10_000_000,'display frame');require(f>previous and isinstance(key[1],str) and key[1] in defs[surface]['states'],'Unordered or unknown display state');previous=f
        require(keys[0][0]==0,'Display track must define canonical frame zero')
    return raw


def validate_plan(plan,clock):
    # A named display instance has one unambiguous schedule for the entire film.
    # Different phones using the same geometry use different instance names.
    seen={};occurrences={}
    for beat in plan['beats']:
        local=set()
        for prop in beat.get('props',[]):
            name=prop.get('name',prop.get('prop'));occurrences.setdefault(name,[]).append(prop)
            if 'display_tracks' in prop:require(isinstance(name,str) and name and name not in local and 'prop' in prop,'Display needs a unique named managed instance')
            local.add(name)
            if 'display_tracks' not in prop:
                # Ordinary props remain unaffected; a programmed carrier requires its schedule.
                if 'prop' in prop:
                    from physics_engine import assets
                    if not (assets.LIB/identifier(prop['prop'])).exists():continue
                    d,m=assets.get(prop['prop'])
                    if 'fabrication_evidence.json' in m['files']:
                        require(not read(d/'fabrication_evidence.json').get('functional_tracks'),'Functional prop requires its canonical display schedule')
                continue
            track=validate_tracks(prop['prop'],prop['display_tracks'],clock['total_frames']);binding=(prop['prop'],track)
            from physics_engine import assets
            d,m=assets.get(prop['prop'])
            if 'fabrication_evidence.json' in m['files']:
                programs=read(d/'fabrication_evidence.json').get('functional_tracks',{})
                for surface,row in programs.items():
                    require(row['frames']==clock['total_frames'] and row['fps']==clock['fps'] and track[surface]==row['keys'],'Functional program must retain its protected canonical schedule')
            require(name not in seen or seen[name]==binding,'Display instance changes its canonical schedule across cuts');seen[name]=binding
    for name,(asset,track) in seen.items():
        require(all(p.get('prop')==asset and p.get('display_tracks')==track for p in occurrences[name]),'Every occurrence of a timed display must retain its canonical schedule')
        d,m=assets.get(asset)
        contract=read(d/'fabrication_evidence.json').get('interaction_contract') if 'fabrication_evidence.json' in m['files'] else None
        if contract:
            import math
            segments=clock.get('segments')
            require(isinstance(segments,list) and len(segments)==len(plan['beats']),'Interactive placement requires the full canonical shot clock')
            for event in contract['events']:
                for f in (event['frame'],event['frame']+event['delay']):
                    matches=[]
                    for beat,seg in zip(plan['beats'],segments):
                        for p in beat.get('props',[]):
                            if p.get('name')!=name:continue
                            a=seg['start_frame']+math.ceil(p.get('show',0)*clock['fps']-1e-8)
                            z=min(seg['end_frame'],seg['start_frame']+math.ceil(p.get('hide',(seg['end_frame']-seg['start_frame'])/clock['fps'])*clock['fps']-1e-8))
                            if a<=f<z:matches.append(p)
                    require(len(matches)==1,'Interactive contact or response falls outside its visible canonical placement')



def state_at(keys,frame):
    index=bisect_right([k[0] for k in keys],frame)-1
    require(index>=0,'Display missing initial state');return keys[index][1]


def slice_tracks(prop,raw,first,end):
    if raw is None:return None
    require(prop.get('kind')=='premium' and 0<=first<end,'Invalid display placement')
    validate_tracks(prop['asset'],raw)
    return {'first_frame':first,'end_frame':end,'tracks':{name:[[0,state_at(keys,first)]]+[[f-first,s] for f,s in keys if first<f<end] for name,keys in raw.items()}}


def validate_baked(prop,length):
    if 'display_timeline' not in prop:return
    timeline=fields(prop['display_timeline'],('first_frame','end_frame','tracks'),label='baked display')
    start=integer(timeline['first_frame'],0,10_000_000,'display start');require(type(timeline['end_frame']) is int and timeline['end_frame']==start+length,'Display slice clock mismatch')
    require(prop.get('kind')=='premium','Display needs managed geometry');validate_tracks(prop['asset'],timeline['tracks'],length)
    from physics_engine import assets
    d,m=assets.get(prop['asset'])
    if 'fabrication_evidence.json' in m['files']:
        for surface,row in read(d/'fabrication_evidence.json').get('functional_tracks',{}).items():
            end=start+length;keys=row['keys']
            require(end<=row['frames'],'Functional slice exceeds protected clock')
            expected=[[0,state_at(keys,start)]]+[[f-start,v] for f,v in keys if start<f<end]
            require(timeline['tracks'][surface]==expected,'Baked functional state differs from protected schedule')


def verify_render(bake,report):
    from physics_engine import assets
    expected={p['name']:p for p in bake.get('props',[]) if 'display_timeline' in p};actual=report.get('fabricated_display_states',{})
    require(set(actual)==set(expected),'Renderer display instances differ from bake')
    if not expected:return
    length=len(bake['frames']);requested=report.get('still_frames')
    if requested is None:
        a,z=report.get('rendered_frame_range',[0,length]);integer(a,0,length-1,'render range start');integer(z,a+1,length,'render range end');requested=range(a,z)
    for name,p in expected.items():
        validate_baked(p,length);d,_=assets.get(p['asset']);e=read(d/'fabrication_evidence.json');row=actual[name];timeline=p['display_timeline'];first=timeline['first_frame']
        require(row['asset']==p['asset'] and row['revision']==digest(d/'manifest.json') and set(row['surfaces'])==set(timeline['tracks']),'Rendered display revision mismatch')
        for surface,keys in timeline['tracks'].items():
            r=row['surfaces'][surface];states={**e.get('displays',{}),**e.get('streams',{})}[surface]['states'];require(r['atlas_sha256']=={s:states[s]['sha256'] for s in {k[1] for k in keys}},'Rendered display image hashes differ')
            samples=r['frames'];require(all(str(first+i) in samples for i in requested),'Missing rendered display frame')
            for frame,state in samples.items():
                require(frame.isdigit() and 0<=int(frame)-first<length and state_at(keys,int(frame)-first)==state,'Wrong display state at canonical frame')
