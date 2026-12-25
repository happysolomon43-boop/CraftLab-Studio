"""Deterministic, seekable weather/burst simulation in scene-local Blender studs."""
import math, random

WEATHER={'rain':(16.,.045,.65),'snow':(2.,.09,.12),'dust':(.22,.035,.035),'leaves':(2.5,.12,.24)}
BURSTS={'sparks','splash','debris','fire'}
VOLUMES={'fog','smoke','mist'}
KINDS=set(WEATHER)|BURSTS|VOLUMES|{'lightning','wind'}

def envelope(e,t):
    if not e['at']<=t<e['until']:return 0.
    a,b=e['fade_in'],e['fade_out'];return e['intensity']*min(1.,(t-e['at'])/a if a else 1.,(e['until']-t)/b if b else 1.)

def seeds(e):
    r=random.Random(e['seed']);return [tuple(r.random() for _ in range(9)) for _ in range(e['count'])]

def sample(e,t,randoms=None):
    """Returns visible (position, half-extents, rotation radians) triples. Pure/random-access."""
    w=envelope(e,t);kind=e['kind'];age=t-e['at'];p=e['pos'];size=e['size'];wind=e['wind'];scale=e['scale']
    if w<=0 or kind not in (set(WEATHER)|BURSTS):return []
    result=[]
    for q in (seeds(e) if randoms is None else randoms):
        if q[8]>=w:continue
        if kind in WEATHER:
            speed,r,h=WEATHER[kind];speed*=e['speed']*(.7+.6*q[3]);drift=math.sin(age*1.4+q[4]*math.tau)*(.22 if kind in ('snow','leaves','dust') else .03)
            x=p[0]+((q[0]+(wind[0]*age+drift)/size[0])%1-.5)*size[0];y=p[1]+((q[1]+wind[1]*age/size[1])%1-.5)*size[1];z=p[2]+((q[2]-speed*age/size[2])%1-.5)*size[2]
            angle=-math.atan2(wind[0],speed) if kind=='rain' else q[6]*math.tau+age*q[7];result.append(((x,y,z),(r*scale,r*scale,h*scale),angle))
        else:
            # Continuous fire emits repeated small rising particles; other kinds are single ballistic bursts.
            life=e['until']-e['at'];fl=min(.8,life);a=(age+q[2]*fl)%fl if kind=='fire' else age-q[2]*min(.12,life/3)
            if a<0:continue
            az=q[0]*math.tau;speed=e['speed']*(.6+q[1]*1.4);vz=(.6+q[3])*speed
            g=-.35 if kind=='fire' else (9.81 if kind=='splash' else 7.)
            z=p[2]+vz*a-.5*g*a*a
            if z<e['floor']:continue
            x=p[0]+(math.cos(az)*speed+wind[0])*a;y=p[1]+(math.sin(az)*speed+wind[1])*a
            r=scale*(.045 if kind in ('sparks','splash') else .11)*(.6+q[5]);result.append(((x,y,z),(r,r,r*(2.8 if kind=='sparks' else 1.)),q[6]*math.tau+a*4))
    return result

def flash(e,t):
    w=envelope(e,t);age=t-e['at'];return w*max(0.,1.-age/.09, .7*(1.-abs(age-.17)/.045))
