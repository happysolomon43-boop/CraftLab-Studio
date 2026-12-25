"""Energy-triggered floor-impact breakup for a prepartitioned rectangular block."""
import itertools
import math
import numpy as np
from . import convex
from .sequence_writer import publish as publish_sequence


def prepare(doc):
    allowed={'size','center','divisions','mass','frames','fps','gravity','floor','downward_speed','break_energy','fragment_energy_fraction','restitution','friction','substeps'}
    if not isinstance(doc,dict) or set(doc)-allowed:raise ValueError('Unknown impact breakup field')
    size=convex.vec(doc['size'],'block size',100);center=convex.vec(doc['center'],'block center');mass=convex.number(doc.get('mass',1),.012,100000,'mass');floor=convex.number(doc.get('floor',0),-1000,1000,'floor');g=convex.number(doc.get('gravity',9.81),0,100,'gravity');down=convex.number(doc.get('downward_speed',0),0,40,'initial downward speed');threshold=convex.number(doc['break_energy'],.000001,1e8,'break energy');fraction=convex.number(doc.get('fragment_energy_fraction',.2),0,1,'fragment energy fraction');bounce=convex.number(doc.get('restitution',.1),0,1,'restitution');fps=convex.integer(doc.get('fps',30),1,120,'fps');frames=convex.integer(doc.get('frames',60),2,600,'frames')
    if np.min(size)<.05 or fraction+bounce*bounce>1+1e-12:raise ValueError('Invalid dimensions or impact energy allocation')
    height=float(center[2]-size[2]/2-floor)
    if height<0:raise ValueError('Initial block penetrates floor')
    impact_speed=math.sqrt(down**2+2*g*height);impact_time=2*height/(down+impact_speed) if down+impact_speed>0 else math.inf
    impact_energy=.5*mass*impact_speed**2;trigger=int(math.ceil(impact_time*fps-1e-10)) if math.isfinite(impact_time) and impact_energy>=threshold else None
    if trigger is not None and trigger>=frames:trigger=None
    verts=[(size/2*np.array(q)).tolist() for q in itertools.product((-1,1),repeat=3)];shape=convex.geometry(verts,mass)
    common={'frames':frames,'fps':fps,'gravity':g,'floor':floor,'restitution':bounce,'friction':doc.get('friction',.4),'substeps':doc.get('substeps',12)}
    base={**common,'bodies':[{'vertices':verts,'mass':mass,'position':center.tolist(),'velocity':[0,0,-down]}]}
    convex.prepare(base)
    # Validate partition even if the impact does not occur in the requested clock.
    hit=center.copy();hit[2]=floor+size[2]/2
    fragments=convex.block_fragments({**common,'size':size.tolist(),'center':hit.tolist(),'mass':mass,'divisions':doc.get('divisions',[2,2,2]),'speed':1,'spin':0})
    raw=np.asarray([b['velocity'] for b in fragments['bodies']]);weights=np.asarray([b['mass'] for b in fragments['bodies']]);energy=float(.5*np.sum(weights[:,None]*raw**2))
    amplitude=math.sqrt(fraction*impact_energy/energy)
    # Radial motion has zero net momentum; the vertical rebound draws on a separate energy allocation.
    velocity=raw*amplitude+[0,0,bounce*impact_speed]
    for body,v in zip(fragments['bodies'],velocity):body['velocity']=v.tolist()
    fragments['frames']=max(2,frames-trigger) if trigger is not None else 2
    if trigger is not None:convex.prepare(fragments)
    return locals()


def simulate(doc):
    s=prepare(doc);trigger=s['trigger'];summary={'impact_time_seconds':s['impact_time'] if math.isfinite(s['impact_time']) else None,'impact_normal_energy':s['impact_energy'],'break_energy':s['threshold'],'break_frame':trigger,'fragment_mass_total':s['mass'] if trigger is not None else None,'fragment_launch_energy':float(.5*np.sum(s['weights'][:,None]*s['velocity']**2)) if trigger is not None else None}
    if trigger is None:
        for frame,stats in convex.simulate(s['base']):yield frame,{**stats,**summary,'broken':False}
        return
    shape=s['shape'];faces=shape['triangles'].tolist()
    for index in range(trigger):
        t=index/s['fps'];p=s['center']+[0,0,-s['down']*t-.5*s['g']*t*t];yield {'vertices':(shape['vertices']+p).tolist(),'triangles':faces},{**summary,'broken':False,'body_count':1}
    for frame,stats in itertools.islice(convex.simulate(s['fragments']),s['frames']-trigger):yield frame,{**stats,**summary,'broken':True}


def publish(doc,output):
    return publish_sequence(doc,output,simulate,'energy-triggered-block-breakup','Prepartitioned vertical drop; first floor impact normal kinetic energy threshold, frame-quantized transition and bounded convex fragments. Not material stress, crack propagation or arbitrary object fracture.')
