"""Source-anchored narrative claims, audience knowledge and chronological presentation ledger."""
import re

from studio_core.types import need, fields, text, ident, integer, number, array, token, clock_check

_OP_RE = re.compile(r'(action|shot):(\d+)')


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
        match=_OP_RE.fullmatch(op);need(match is not None,'operation must reference action:N or shot:N')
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


NARRATIVE_GRAPH_SCHEMA = 'studio-narrative-graph/v1'
_CAUSAL_KINDS = frozenset({'causes', 'enables', 'contrasts', 'pays_off'})
_ACYCLIC_CAUSAL = frozenset({'causes', 'enables'})
_IMPORTANCE_KINDS = frozenset({'protected', 'connective'})


def validate_narrative_graph(graph):
    """Validate a ``studio-narrative-graph/v1`` causal beat DAG fail-closed."""
    from collections import deque

    fields(graph, ('schema', 'beats'), ('facts', 'sequences', 'shots', 'assets', 'environments', 'vfx_briefs'), label='narrative_graph')
    need(graph['schema'] == NARRATIVE_GRAPH_SCHEMA, 'unsupported narrative graph schema')
    beats = array(graph['beats'], 2048, 'narrative beats')
    by_id = {}
    for b in beats:
        fields(
            b,
            (
                'beat_id',
                'start_frame',
                'end_frame',
                'objective',
                'conflict',
                'subtext',
                'emotional_arc',
                'causal_links',
                'audience_knowledge',
                'world_state',
                'motifs',
                'dialogue_meaning',
                'silence_meaning',
                'importance',
            ),
            label='narrative beat',
        )
        bid = text(b['beat_id'], 'beat_id', 128)
        need(bid not in by_id, 'duplicate beat_id: ' + bid)
        integer(b['start_frame'], 0, 10_000_000, 'beat start_frame')
        integer(b['end_frame'], b['start_frame'] + 1, 10_000_000, 'beat end_frame')
        arc = fields(b['emotional_arc'], ('valence', 'arousal', 'turn'), label='emotional_arc')
        number(arc['valence'], -1.0, 1.0, 'emotional_arc.valence')
        number(arc['arousal'], 0.0, 1.0, 'emotional_arc.arousal')
        need(isinstance(arc['turn'], str) and bool(arc['turn'].strip()), 'emotional_arc.turn required')
        need(isinstance(b['world_state'], dict), 'world_state must be a dict')
        need(isinstance(b['audience_knowledge'], list)
             and all(isinstance(f, str) and f.strip() for f in b['audience_knowledge']),
             'audience_knowledge must be a list of fact ids')
        need(all(isinstance(f, str) and f.strip() for f in b['world_state']), 'world_state keys must be fact ids')
        need(isinstance(b['motifs'], list) and all(isinstance(m, str) for m in b['motifs']), 'motifs must be list[str]')
        need(b['importance'] in _IMPORTANCE_KINDS, 'invalid beat importance: ' + str(b['importance']))
        # audience_knowledge must remain distinct from world_state container
        need(b['audience_knowledge'] is not b['world_state'], 'audience_knowledge must remain distinct from world_state')
        by_id[bid] = b

    # Track facts established strictly earlier in presentation order
    fact_birth = {}
    for b in sorted(beats, key=lambda x: (x['start_frame'], x['end_frame'], x['beat_id'])):
        for fid in b['audience_knowledge']:
            fact_birth.setdefault(fid, b['start_frame'])
        for fid in b['world_state'].keys():
            fact_birth.setdefault(fid, b['start_frame'])
    if isinstance(graph.get('facts'), dict):
        for fid, frame_idx in graph['facts'].items():
            fact_birth[fid] = min(fact_birth.get(fid, frame_idx), int(frame_idx))

    adj = {bid: [] for bid in by_id}
    indeg = {bid: 0 for bid in by_id}
    for b in beats:
        for link in array(b['causal_links'], 128, 'causal_links'):
            fields(link, ('to_beat', 'kind', 'fact_id'), label='causal_link')
            to_bid = link['to_beat']
            kind = link['kind']
            fid = link['fact_id']
            need(to_bid in by_id, 'dangling causal_link to_beat: ' + str(to_bid))
            need(kind in _CAUSAL_KINDS, 'invalid causal_link kind: ' + str(kind))
            need(isinstance(fid, str) and bool(fid.strip()), 'causal_link fact_id required')
            need(fid in fact_birth, 'causal_link names a fact no beat or facts table establishes: ' + fid)
            if kind in _ACYCLIC_CAUSAL:
                need(fact_birth[fid] < b['end_frame'],
                     f"{b['beat_id']} cannot cause anything with fact {fid}: it is established only later")
                need(to_bid != b['beat_id'], 'self-loop causal edge on ' + b['beat_id'])
                adj[b['beat_id']].append(to_bid)
                indeg[to_bid] += 1
            elif kind == 'pays_off':
                need(
                    fid in fact_birth and fact_birth[fid] < by_id[to_bid]['end_frame'] and fact_birth[fid] <= b['start_frame'],
                    'pays_off references unestablished or future fact_id: ' + fid,
                )

    q = deque(bid for bid, deg in indeg.items() if deg == 0)
    visited = 0
    while q:
        u = q.popleft()
        visited += 1
        for v in adj[u]:
            indeg[v] -= 1
            if indeg[v] == 0:
                q.append(v)
    need(visited == len(by_id), 'causal_links cycle detected across causes/enables edges')
    return graph


def can_trim_or_merge_beat(beat):
    """Protected beats cannot be trimmed or merged during pacing compression."""
    return beat.get('importance') != 'protected'


def narrative_graph_sha256(graph):
    """Return canonical SHA-256 hex digest of a validated narrative graph."""
    validate_narrative_graph(graph)
    return token(graph)


def dramatic_irony_facts(beat):
    """Return fact IDs known to the audience but absent from world_state (or vice versa)."""
    aud = set(beat.get('audience_knowledge') or ())
    world = set((beat.get('world_state') or {}).keys())
    return {'audience_only': sorted(aud - world), 'world_only': sorted(world - aud)}


def connective_beats(graph):
    """Return only beats eligible for pacing trim/merge (never protected beats)."""
    return [b for b in graph.get('beats', []) if can_trim_or_merge_beat(b)]

