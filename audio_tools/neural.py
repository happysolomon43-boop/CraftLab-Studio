"""Model-specific mono waveform separation with overlap-add and explicit sample clock."""
from pathlib import Path
import math
import numpy as np
import cv2
import soundfile as sf
from scipy.signal import resample_poly
from reference_engine.common import digest,write


def separate(x, model, window, sources=2):
    """Callable receives a float32 (1,1,T) waveform and returns (1,S,T) or (S,T)."""
    x=np.asarray(x,np.float32)
    if x.ndim!=1 or not len(x) or not np.isfinite(x).all() or type(window) is not int or not 1024<=window<=262144 or window%2 or type(sources) is not int or not 2<=sources<=8:raise ValueError('Invalid separation clock or source count')
    hop=window//2;pad=np.pad(x,(hop,window));out=np.zeros((sources,len(pad)),np.float32);norm=np.zeros(len(pad),np.float32);w=np.hanning(window+2)[1:-1].astype(np.float32)
    previous=None
    from scipy.optimize import linear_sum_assignment
    for i in range(0,len(pad)-window+1,hop):
        y=np.asarray(model(pad[i:i+window][None,None,:]),np.float32)
        if y.shape==(1,sources,window):y=y[0]
        if y.shape!=(sources,window) or not np.isfinite(y).all():raise ValueError('Model must return finite source waveforms matching window')
        if previous is not None:
            # Resolve window-order ambiguity using signed overlap similarity. Refuse to infer identity during silence.
            a=previous[:,hop:];b=y[:,:hop];den=np.linalg.norm(a,axis=1)[:,None]*np.linalg.norm(b,axis=1)[None,:];scores=a@b.T/np.maximum(den,1e-8)
            if np.any(den.max(axis=1)<1e-8) or np.any(den.max(axis=0)<1e-8):
                # Identity after silence is not recoverable; preserve model order and flag this limitation in report.
                pass
            else:
                rows,cols=linear_sum_assignment(-scores);y=y[cols[np.argsort(rows)]]
        out[:,i:i+window]+=y*w;norm[i:i+window]+=w;previous=y
    result=out[:,hop:hop+len(x)]/np.maximum(norm[hop:hop+len(x)],1e-8)
    if not np.isfinite(result).all():raise ValueError('Nonfinite separated audio')
    return result


def infer(audio,model,output,rate=16000,window=32000,sources=2):
    if type(rate) is not int or not 8000<=rate<=48000:raise ValueError('Invalid model sample rate')
    out=Path(output)
    if out.exists():raise ValueError('Choose unused separation directory')
    with sf.SoundFile(audio) as f:
        if f.frames/f.samplerate>300:raise ValueError('Audio exceeds model duration limit')
        x=f.read(dtype='float32',always_2d=True).mean(axis=1);old=f.samplerate
    g=math.gcd(old,rate);x=resample_poly(x,rate//g,old//g).astype(np.float32);net=cv2.dnn.readNetFromONNX(str(model))
    def predict(a):net.setInput(a);return net.forward()
    y=separate(x,predict,window,sources);peak=float(np.max(abs(y)));gain=min(1.,.99/max(peak,1e-9));out.mkdir(parents=True);files=[]
    for i,row in enumerate(y):
        p=out/f'source_{i+1}.wav';sf.write(p,row*gain,rate,subtype='PCM_24');files.append({'file':p.name,'sha256':digest(p)})
    result={'schema':'neural-separation/v1','input_sha256':digest(audio),'model_sha256':digest(model),'sample_rate':rate,'samples':len(x),'gain':gain,'sources':files,'requires_review':True,'limits':'External model-specific waveform contract. Source order across silence and ambiguous overlaps is uncertain; listen before use.'};write(out/'report.json',result);return result
