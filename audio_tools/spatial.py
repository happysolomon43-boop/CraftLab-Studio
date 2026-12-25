"""Evidence-bound audio separation, speaker matching and time-varying spatial mixing."""
import math
import numpy as np
from scipy.signal import stft, istft
from scipy.fft import dct
from reference_engine.common import digest


def features(x,rate):
    """Compact spectral-envelope voice fingerprint, not a biometric identity guarantee."""
    x=np.asarray(x,float)
    if x.ndim!=1 or rate<8000 or len(x)<rate*.5 or not np.isfinite(x).all():raise ValueError('At least .5 s finite mono audio required')
    _,_,z=stft(x,rate,nperseg=min(512,len(x)),noverlap=256);power=abs(z)**2;energy=power.sum(axis=0);mask=energy>max(1e-12,np.max(energy)*.02)
    if mask.sum()<5:raise ValueError('Insufficient active speech evidence')
    bands=np.array_split(power[:,mask],32,axis=0);spec=np.stack([b.mean(axis=0) for b in bands]);coeff=dct(np.log(spec+1e-12),axis=0,norm='ortho')[1:14];return np.r_[coeff.mean(axis=1),coeff.std(axis=1)]


def match(recipe,base):
    from pathlib import Path
    import soundfile as sf
    from scipy.signal import resample_poly
    base=Path(base).resolve();models={}
    def load(p):
        p=(base/p).resolve()
        if not p.is_relative_to(base):raise ValueError('Audio path escapes recipe')
        with sf.SoundFile(p) as f:
            if f.frames/f.samplerate>120:raise ValueError('Speaker sample too long')
            x=f.read(always_2d=True).mean(axis=1);rate=f.samplerate
        g=math.gcd(rate,16000);return features(resample_poly(x,16000//g,rate//g),16000),digest(p)
    for name,paths in recipe['enrolled'].items():
        if not paths:raise ValueError('Missing voice examples')
        samples=[load(p) for p in paths];models[name]=(np.mean([f for f,h in samples],axis=0),[h for f,h in samples])
    if len(models)<2:raise ValueError('Enroll at least two candidate voices')
    threshold=float(recipe.get('max_distance',.25));margin=float(recipe.get('margin',.05))
    if not 0<threshold<=2 or not 0<=margin<=2:raise ValueError('Invalid match thresholds')
    results=[]
    for p in recipe['segments']:
        v,h=load(p);scores=sorted((float(1-np.dot(v,x)/(max(np.linalg.norm(v)*np.linalg.norm(x),1e-9))),name) for name,(x,_) in models.items());best,name=scores[0];gap=scores[1][0]-best;results.append({'file':p,'sha256':h,'candidate':name if best<=threshold and gap>=margin else None,'distance':best,'margin':gap,'scores':dict((n,s) for s,n in scores)})
    return {'schema':'speaker-candidates/v1','segments':results,'enrollment_hashes':{n:h for n,(_,h) in models.items()},'requires_review':True,'limits':'Spectral-envelope similarity on presegmented isolated speech; not general diarization or verified identity.'}


def separate(x,iterations=200):
    """Two-channel instantaneous blind source separation with symmetric FastICA."""
    x=np.asarray(x,float)
    if x.ndim!=2 or x.shape[1]!=2 or len(x)<1000 or not np.isfinite(x).all():raise ValueError('Need finite stereo mixture')
    centered=x-x.mean(axis=0);values,vectors=np.linalg.eigh(centered.T@centered/len(x))
    if values[0]<max(1e-10,values[1]*1e-5):raise ValueError('Channels do not contain independent mixtures')
    whiten=vectors@np.diag(1/np.sqrt(values));z=centered@whiten;W=np.array([[.8,.6],[-.6,.8]])
    for i in range(iterations):
        y=z@W.T;g=np.tanh(y);new=g.T@z/len(z)-np.diag((1-g*g).mean(axis=0))@W;d,U=np.linalg.eigh(new@new.T)
        if min(d)<1e-12:raise ValueError('Degenerate separation')
        new=U@np.diag(1/np.sqrt(d))@U.T@new;delta=np.max(abs(abs(np.diag(new@W.T))-1));W=new
        if delta<1e-7:break
    else:raise ValueError('Separation did not converge')
    y=z@W.T;return y/np.maximum(np.max(abs(y),axis=0),1e-9)*.9,{'iterations':i+1,'unmixing':(whiten@W.T).tolist(),'limits':'Two instantaneous independent sources; source ordering, scale and polarity ambiguous; no mono separation.'}


def pan_curve(x,rate,keys):
    """Equal-power stereo panning with inverse-distance gain from listener-relative positions."""
    a=np.asarray(keys,float)
    if a.ndim!=2 or a.shape[1]!=4 or len(a)<2 or not np.isfinite(a).all() or a[0,0]!=0 or a[-1,0]<len(x)/rate-1/rate or np.any(np.diff(a[:,0])<=0):raise ValueError('Spatial keyframes must cover stem, [time,right,forward,up]')
    t=np.arange(len(x))/rate;p=np.stack([np.interp(t,a[:,0],a[:,i]) for i in (1,2,3)],axis=1);dist=np.linalg.norm(p,axis=1);pan=p[:,0]/np.maximum(dist,1e-6);angle=(np.clip(pan,-1,1)+1)*math.pi/4;gain=1/np.maximum(1,dist);return x[:,None]*gain[:,None]*np.stack([np.cos(angle),np.sin(angle)],axis=1)
