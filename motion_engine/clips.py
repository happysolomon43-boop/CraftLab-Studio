"""Normalized, reusable R6 motion clips. Angles in degrees, root in studs."""
import math

# A clip's channels are explicit; missing channels are not overridden.
# Every pose has the same channel set within a clip.
LIBRARY = {
 'breathe': [(0,{'torso.pitch':0,'head.nod':0}),(.5,{'torso.pitch':1.4,'head.nod':-1}),(1,{'torso.pitch':0,'head.nod':0})],
 'talk': [(0,{'rarm.swing':5,'rarm.raise':10,'head.nod':0}),(.25,{'rarm.swing':35,'rarm.raise':22,'head.nod':-5}),(.6,{'rarm.swing':18,'rarm.raise':12,'head.nod':7}),(1,{'rarm.swing':5,'rarm.raise':10,'head.nod':0})],
 'wave': [(0,{'rarm.swing':0,'rarm.raise':0}),(.2,{'rarm.swing':55,'rarm.raise':65}),(.4,{'rarm.swing':55,'rarm.raise':100}),(.6,{'rarm.swing':55,'rarm.raise':65}),(.8,{'rarm.swing':55,'rarm.raise':100}),(1,{'rarm.swing':0,'rarm.raise':0})],
 'walk': [(0,{'lleg.swing':30,'rleg.swing':-30,'larm.swing':-22,'rarm.swing':22,'torso.roll':2}),(.25,{'lleg.swing':0,'rleg.swing':0,'larm.swing':0,'rarm.swing':0,'torso.roll':0}),(.5,{'lleg.swing':-30,'rleg.swing':30,'larm.swing':22,'rarm.swing':-22,'torso.roll':-2}),(.75,{'lleg.swing':0,'rleg.swing':0,'larm.swing':0,'rarm.swing':0,'torso.roll':0}),(1,{'lleg.swing':30,'rleg.swing':-30,'larm.swing':-22,'rarm.swing':22,'torso.roll':2})],
 'run': [(0,{'lleg.swing':55,'rleg.swing':-55,'larm.swing':-40,'rarm.swing':40,'torso.pitch':12}),(.25,{'lleg.swing':0,'rleg.swing':0,'larm.swing':0,'rarm.swing':0,'torso.pitch':15}),(.5,{'lleg.swing':-55,'rleg.swing':55,'larm.swing':40,'rarm.swing':-40,'torso.pitch':12}),(.75,{'lleg.swing':0,'rleg.swing':0,'larm.swing':0,'rarm.swing':0,'torso.pitch':15}),(1,{'lleg.swing':55,'rleg.swing':-55,'larm.swing':-40,'rarm.swing':40,'torso.pitch':12})],
 'reach': [(0,{'rarm.swing':0,'torso.pitch':0}),(.2,{'rarm.swing':-8,'torso.pitch':-3}),(.65,{'rarm.swing':85,'torso.pitch':8}),(1,{'rarm.swing':85,'torso.pitch':8})],
 'hug': [(0,{'larm.swing':0,'rarm.swing':0,'larm.raise':0,'rarm.raise':0}),(.25,{'larm.swing':65,'rarm.swing':65,'larm.raise':35,'rarm.raise':35}),(.6,{'larm.swing':88,'rarm.swing':88,'larm.raise':-8,'rarm.raise':-8}),(1,{'larm.swing':88,'rarm.swing':88,'larm.raise':-8,'rarm.raise':-8})],
 'handshake': [(0,{'rarm.swing':0,'head.nod':0}),(.25,{'rarm.swing':65,'head.nod':5}),(.45,{'rarm.swing':75,'head.nod':0}),(.65,{'rarm.swing':65,'head.nod':5}),(.85,{'rarm.swing':75,'head.nod':0}),(1,{'rarm.swing':0,'head.nod':0})],
 'recoil': [(0,{'torso.pitch':0,'head.nod':0,'arms.raise':0}),(.15,{'torso.pitch':-20,'head.nod':-12,'arms.raise':30}),(.55,{'torso.pitch':5,'head.nod':6,'arms.raise':15}),(1,{'torso.pitch':0,'head.nod':0,'arms.raise':0})],
 'sit': [(0,{'torso.pitch':0,'legs.swing':0,'arms.swing':0,'root.ground':1,'root.z':0}),(.25,{'torso.pitch':22,'legs.swing':0,'arms.swing':25,'root.ground':1,'root.z':0}),(.75,{'torso.pitch':8,'legs.swing':98,'arms.swing':12,'root.ground':1,'root.z':0}),(1,{'torso.pitch':5,'legs.swing':95,'arms.swing':0,'root.ground':1,'root.z':0})],
 'sleep': [(0,{'torso.pitch':0,'head.nod':0,'arms.raise':0}),(.65,{'torso.pitch':-90,'head.nod':4,'arms.raise':8}),(1,{'torso.pitch':-90,'head.nod':0,'arms.raise':8})],
 'pet': [(0,{'rarm.swing':0,'torso.pitch':0}),(.25,{'rarm.swing':45,'torso.pitch':20}),(.5,{'rarm.swing':58,'torso.pitch':24}),(.75,{'rarm.swing':45,'torso.pitch':20}),(1,{'rarm.swing':0,'torso.pitch':0})],
 'kneel_approx': [(0,{'torso.pitch':0,'legs.swing':0,'arms.swing':0}),(.45,{'torso.pitch':30,'legs.swing':52,'arms.swing':25}),(1,{'torso.pitch':18,'legs.swing':70,'arms.swing':10})],
 'crawl_approx': [(0,{'torso.pitch':80,'larm.swing':35,'rarm.swing':-15,'lleg.swing':20,'rleg.swing':-15}),(.5,{'torso.pitch':80,'larm.swing':-15,'rarm.swing':35,'lleg.swing':-15,'rleg.swing':20}),(1,{'torso.pitch':80,'larm.swing':35,'rarm.swing':-15,'lleg.swing':20,'rleg.swing':-15})],
 'jump_pose': [(0,{'torso.pitch':0,'arms.swing':0,'legs.swing':0}),(.2,{'torso.pitch':24,'arms.swing':-18,'legs.swing':10}),(.45,{'torso.pitch':-5,'arms.swing':110,'legs.swing':-22}),(.75,{'torso.pitch':15,'arms.swing':25,'legs.swing':15}),(1,{'torso.pitch':0,'arms.swing':0,'legs.swing':0})],
 'startle': [(0,{'torso.pitch':0,'arms.raise':0,'head.nod':0}),(.2,{'torso.pitch':-12,'arms.raise':45,'head.nod':-10}),(.55,{'torso.pitch':-4,'arms.raise':20,'head.nod':4}),(1,{'torso.pitch':0,'arms.raise':0,'head.nod':0})],
}

def smooth(u):
    u=max(0.,min(1.,u));return u*u*(3-2*u)

def weight(t,start,end,fade_in,fade_out):
    if t<start or t>end:return 0.
    return min(smooth((t-start)/fade_in) if fade_in else 1.,smooth((end-t)/fade_out) if fade_out else 1.)

def sample(keys,u,interp='smooth'):
    if u<=keys[0][0]:return dict(keys[0][1])
    for (a,p),(b,q) in zip(keys,keys[1:]):
        if u<=b:
            f=(u-a)/(b-a);f=smooth(f) if interp=='smooth' else f
            return {k:v+(q[k]-v)*f for k,v in p.items()}
    return dict(keys[-1][1])

def clip_sample(track,t):
    start,end=track['at'],track['until'];w=weight(t,start,end,track['fade_in'],track['fade_out'])*track['weight']
    if not w:return {},0.
    u=(t-start)/(end-start)*track['cycles']
    u=(u%1 if track['loop'] else min(1.,u))
    return sample(track['keys'],u,track['interpolation']),w
