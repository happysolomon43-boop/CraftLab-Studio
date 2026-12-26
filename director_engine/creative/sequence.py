"""Editorial score: native cut boundaries and duration-preserving transitions."""
from studio_core.types import need, fields, text, ident, integer, number, array, token, clock_check
from .compositing import OVERLAPS, mesh, window, check_retime
from .media import range_ref

def recut_allowed(context):
    return context.get("editorial_policy", {}).get("reference") == "visual_recut"

CUTS={'cut','match_cut','reaction_cut','motivated_cut'}
FADES={'fade_black','fade_white'}

def compile_shots(score,context):
    clock=context['clock'];rows=[];trans=[]
    for i,(b,s) in enumerate(zip(score['beats'],clock['segments'])):
        dur=s['end_frame']-s['start_frame'];previous=-1;ss=array(b['shots'],120,'beat shots');need(bool(ss),'every beat requires a camera')
        need(context['mode']!='reference' or recut_allowed(context) or len(ss)==1,'reference source cut clock is protected')
        for sh in ss:
            fields(sh,('frame','purpose','observable','requires','camera','transition'),label='shot');integer(sh['frame'],0,dur-1,'shot frame')
        for j,sh in enumerate(ss):
            fields(sh,('frame','purpose','observable','requires','camera','transition'),label='shot');f=integer(sh['frame'],0,dur-1,'shot frame')
            need((f==0 if j==0 else f>previous and f>=2),'camera cuts must start at zero and increase; first later cut at least two frames in');previous=f
            text(sh['purpose'],'shot purpose');text(sh['observable'],'observable visual intention');end=ss[j+1]['frame'] if j+1<len(ss) else dur
            rows.append({'id':f'b{i:03d}s{j:03d}','beat':i,'index':j,'start_frame':s['start_frame']+f,'end_frame':s['start_frame']+end,'purpose':sh['purpose'],'observable':sh['observable'],'requires':sh['requires'],'transition':sh['transition']})
    need(len(rows)<=240,'too many shots in one creative score')
    for i,row in enumerate(rows):
        t=fields(row['transition'],('kind','reason'),('out_frames','in_frames','resample','landmarks','outgoing','incoming'),label='transition');text(t['reason'],'transition reason');k=t['kind'];need(k in CUTS|FADES|OVERLAPS,'unsupported transition')
        if i==0:need(k=='cut','first shot starts without incoming transition')
        if k in CUTS:need(set(t)=={'kind','reason'},'hard cuts cannot have fade handles')
        else:
            need(context['mode']!='reference' or recut_allowed(context),'reference editorial transitions are protected');need(i>0,'fade requires previous shot')
            if k in OVERLAPS:need(t.get('resample') in ('stretch','handles'),'unsupported transition: overlap needs explicit stretch or registered handles')
            prev=rows[i-1];out=integer(t.get('out_frames'),2,min(48,prev['end_frame']-prev['start_frame']),'fade out frames');inc=integer(t.get('in_frames'),2,min(48,row['end_frame']-row['start_frame']),'fade in frames')
            edit={'frame':row['start_frame'],'kind':k,'out_frames':out,'in_frames':inc,'reason':t['reason']}
            if k in OVERLAPS:
                need(t.get('resample') in ('stretch','handles'),'unsupported transition: overlap needs explicit stretch or registered handles')
                edit['resample']=t['resample']
                if t['resample']=='handles':
                    edit['outgoing']=range_ref(t.get('outgoing'),out+inc,context);edit['incoming']=range_ref(t.get('incoming'),out+inc,context)
                else:need(not set(t)&{'outgoing','incoming'},'stretch uses native adjacent shot windows')
                if k=='morph':mesh(t.get('landmarks'));edit['landmarks']=t['landmarks']
                else:need('landmarks' not in t,'landmarks belong only to morph')
            else:need(not set(t)&{'resample','landmarks','outgoing','incoming'},'fade has no overlapping source windows')
            trans.append(edit)
    for t in array(score.get('retimes',[]),64,'visual retimes'):
        need(context['mode']!='reference' or recut_allowed(context),'reference editorial timing is protected')
        edit=check_retime(t,clock['total_frames']);a,z=window(edit)
        need(any(sh['start_frame']<=a<z<=sh['end_frame'] for sh in rows),'retime must stay within one shot')
        trans.append(edit)
    # A visual recut can place an independent registered shot in a bounded interval.
    # This preserves the master clock but permits reviewed visual reordering.
    for t in array(score.get('visual_edits',[]),64,'visual edits'):
        need(context['mode']!='reference' or recut_allowed(context),'reference editorial timing is protected')
        fields(t,('start_frame','end_frame','source','reason'),label='visual edit');a=integer(t['start_frame'],0,clock['total_frames']-1,'visual edit start');z=integer(t['end_frame'],a+1,min(clock['total_frames'],a+240),'visual edit end');text(t['reason'])
        need(any(sh['start_frame']<=a<z<=sh['end_frame'] for sh in rows),'visual replacement must stay within one authored shot')
        trans.append({'kind':'replace','start_frame':a,'end_frame':z,'source':range_ref(t['source'],z-a,context),'reason':t['reason']})
    occupied=[]
    trans.sort(key=lambda t:window(t)[0])
    for t in trans:
        a,z=window(t);need(not any(max(a,c)<min(z,d) for c,d in occupied),'overlapping edit windows');occupied.append((a,z))
    return rows,trans
