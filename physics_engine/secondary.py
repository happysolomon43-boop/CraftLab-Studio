"""Frame-locked damped spring response and anchored mesh deformation helpers."""
import math

from .metric import clock

def spring_track(frames,actor,part,fps,spec,wind_tracks=()):
    from vfx_engine.recipe import envelope
    # Local bend response to root/part movement, plus deterministic wind. Explicitly stylized, not cloth FEM.
    timing=clock(fps);dt=1/timing.fps;steps=timing.substeps;h=timing.step;pos=[0.,0.];vel=[0.,0.];prev=None;last_v=[0.,0.];last_angles=None;last_cut=None;out=[]
    for i,fr in enumerate(frames):
        st=fr['actors'][actor];yaw=st['yaw'];world=st['loc'];ang=st['joints'].get(part,(0,0,0));t=timing.time(i)
        cut=fr.get('cut',0);reset=prev is None or cut!=last_cut or not st.get('vis',True)
        v=[0.,0.] if reset else [(world[j]-prev[j])/dt for j in (0,1)]
        acc=[0.,0.] if reset else [(v[j]-last_v[j])/dt for j in (0,1)];prev=world;last_v=v
        if reset:pos=[0.,0.];vel=[0.,0.]
        local=[math.cos(yaw)*acc[0]+math.sin(yaw)*acc[1],-math.sin(yaw)*acc[0]+math.cos(yaw)*acc[1]]
        omega=[0.,0.] if reset or last_angles is None else [math.atan2(math.sin(ang[j]-last_angles[j]),math.cos(ang[j]-last_angles[j]))/dt for j in (0,1)]
        last_angles=ang;last_cut=cut
        for _ in range(steps):
            for j in (0,1):
                wind=(spec['wind'][j]+sum(e['wind'][j]*envelope(e,t) for e in wind_tracks))*(.7+.3*math.sin(t*2.8+j*1.3));target=max(-1.,min(1.,(wind-.06*local[j]-.12*omega[1-j])*spec['response']))
                vel[j]+=(spec['stiffness']*(target-pos[j])-spec['damping']*vel[j])*h;pos[j]+=vel[j]*h
                if abs(pos[j])>1:pos[j]=math.copysign(1,pos[j]);vel[j]=0.
        active=spec['at']<=t<spec['until'] and st.get('vis',True);f=min(1.,(t-spec['at'])/spec['fade_in'] if spec['fade_in'] else 1.,(spec['until']-t)/spec['fade_out'] if spec['fade_out'] else 1.) if active else 0.;out.append([round(x*spec['amplitude']*f,8) for x in pos])
    return out

def deform(verts,axis,amount,anchor,weights=None):
    # Blender coordinates; top-attached garment/hair stays pinned near its top.
    lo=min(v[2] for v in verts);hi=max(v[2] for v in verts);height=max(1e-8,hi-lo);result=[]
    for i,(x,y,z) in enumerate(verts):
        u=(hi-z)/height;w=max(0.,(u-anchor)/(1-anchor));d=amount*(weights[i] if weights is not None else w*w)
        result.append((x+d if axis==0 else x,y+d if axis==1 else y,z))
    return result

def new_penetrations(rest,moved,bounds,margin=.025):
    lo,hi=bounds
    def inside(p):return all(lo[i]+margin<p[i]<hi[i]-margin for i in range(3))
    return sum(inside(b) and not inside(a) for a,b in zip(rest,moved))


def guarded_weights(verts,bounds,anchor,amplitude):
    """Per-vertex clearance cap; preserve a separating axis for vertices outside parent AABB."""
    lo,hi=bounds;bottom=min(v[2] for v in verts);top=max(v[2] for v in verts);height=max(1e-8,top-bottom);out=[]
    for x,y,z in verts:
        w=max(0.,((top-z)/height-anchor)/(1-anchor))**2
        if lo[2]<z<hi[2] and amplitude>0:
            gap=max(lo[0]-x,x-hi[0],lo[1]-y,y-hi[1],0.)
            w=min(w,.95*gap/amplitude)
        out.append(w)
    return out
