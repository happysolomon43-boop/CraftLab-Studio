"""Source-anchored narrative claims, audience knowledge and chronological presentation ledger."""
from .contracts import *


def analyze(score,context,shots):
    canon={};coverage=set();cast=score['cast'];segments=context['clock']['segments']
    for fact in array(score['canon'],512,'canon'):
        fields(fact,('id','beat','evidence','meaning'),label='canonical claim');fid=ident(fact['id']);need(fid not in canon,'duplicate claim '+fid)
        b=integer(fact['beat'],0,len(segments)-1,'claim beat');e=text(fact['evidence'],'source evidence');text(fact['meaning'],'claim meaning')
        if context['mode']!='reference':need(e in context['beats'][b]['text'],'claim lacks exact source quotation: '+fid)
        else:need(e==str(segments[b]['shot_id']),'reference claim must identify source shot')
        canon[fid]=fact;coverage.add(b)
    need(coverage==set(range(len(segments))),'each source beat needs an anchored claim (interpretations remain provisional)')
    dossier=score['dossiers'];need(isinstance(dossier,dict) and set(dossier)==set(cast),'one dossier per cast role')
    for role,row in dossier.items():
        fields(row,('identity','motivation','behavior'),label='character dossier');need(row['identity']==cast[role],'dossier identity differs from cast');text(row['motivation']);text(row['behavior'])
    initial=score['initial_knowledge'];need(isinstance(initial,dict) and set(initial)==set(cast)|{'audience'},'knowledge must declare audience and every character')
    def facts(values):
        array(values,512,'claim IDs');need(all(isinstance(x,str) and x in canon for x in values) and len(set(values))==len(values),'unknown or repeated claim ID');return set(values)
    known={k:facts(v) for k,v in initial.items()}
    state={};history=[]
    def state_key(x):
        return (ident(x['entity'],'entity'),ident(x['property'],'property'))
    for row in array(score['initial_states'],512,'initial states'):
        fields(row,('entity','property','value'),label='initial state');k=state_key(row);need(k not in state,'duplicate initial state');state[k]=text(row['value'],'state value',512)
    events=[];last=-1
    for row in array(score['events'],2048,'events'):
        fields(row,('beat','frame','kind','basis','operation'),('role','facts','entity','property','before','after'),label='continuity event')
        b=integer(row['beat'],0,len(segments)-1,'event beat');s=segments[b];f=integer(row['frame'],0,s['end_frame']-s['start_frame']-1,'event frame')+s['start_frame'];need(f>=last,'events must follow presentation order');last=f
        text(row['basis'],'event rationale');op=text(row['operation'],'operation reference',128)
        # Bind events to an actual scheduled operation, not a claim of rendered success.
        local=f-s['start_frame'];native=score['beats'][b]['native']
        match=__import__('re').fullmatch(r'(action|shot):(\d+)',op);need(match is not None,'operation must reference action:N or shot:N')
        typ,index=match[1],int(match[2]);seq=native.get('do',[]) if typ=='action' else score['beats'][b]['shots'];need(index<len(seq),'event operation does not exist')
        event_start=integer(seq[index]['frame'],0,s['end_frame']-s['start_frame']-1,typ+' frame');need(event_start<=local,'event precedes its operation')
        if typ=='shot':need(local<(seq[index+1]['frame'] if index+1<len(seq) else s['end_frame']-s['start_frame']),'event outside its shot')
        if row['kind']=='learn':
            need(set(row)=={'beat','frame','kind','basis','operation','role','facts'} and row['role'] in known,'invalid knowledge event');new=facts(row['facts']);need(bool(new),'empty knowledge event')
            events.append((f,0,row,new))
        elif row['kind']=='state':
            need(set(row)=={'beat','frame','kind','basis','operation','entity','property','before','after'},'invalid state event');k=state_key(row);text(row['before'],'prior state',512);text(row['after'],'new state',512);need(row['before']!=row['after'],'state event has no change');events.append((f,0,row,k))
        else:raise ValueError('Cinematic Atelier: unknown continuity event')
    # Shot dependencies must hold at the first frame; revelations can be explicitly timed within it.
    for shot in shots:
        req=facts(shot['requires']);events.append((shot['start_frame'],1,{'kind':'requires','shot':shot['id']},req))
    for frame,order,row,data in sorted(events,key=lambda x:(x[0],x[1])):
        if row['kind']=='learn':known[row['role']].update(data)
        elif row['kind']=='state':
            need(data in state and state[data]==row['before'],'state discontinuity at frame '+str(frame)+': '+str(data));state[data]=row['after']
        else:need(data<=known['audience'],'shot depends on information not yet established: '+row['shot'])
        history.append({**row,'frame':frame})
    return {'canon':list(canon.values()),'events':history,'final_knowledge':{k:sorted(v) for k,v in known.items()},'final_states':[{'entity':k[0],'property':k[1],'value':v} for k,v in sorted(state.items())],'limits':'Authored semantic ledger; exact quotation proves anchoring, not interpretation. Events require actual rendered observation.'}
