"""Measured stereo room impulse response convolution on the native sample clock."""
import numpy as np
from scipy.signal import fftconvolve


def reflections(stereo,impulse,wet):
    """Keep direct signal at its clock, append wet tail, bounded stereo FIR."""
    x=np.asarray(stereo,float);h=np.asarray(impulse,float)
    if x.ndim!=2 or x.shape[1]!=2 or not len(x) or h.ndim!=2 or h.shape[1]!=2 or not 1<=len(h)<=96000 or not np.isfinite(x).all() or not np.isfinite(h).all() or type(wet) not in (int,float) or not 0<=wet<=1:raise ValueError('Invalid stereo room response')
    # Do not fabricate gain: constrain impulse L1 to prevent unstable amplification.
    gain=max(1.,float(np.max(np.sum(abs(h),axis=0))));h=h/gain
    out=np.zeros((len(x)+len(h)-1,2),float);out[:len(x)]=x*(1-wet)
    for i in range(2):out[:,i]+=fftconvolve(x[:,i],h[:,i])*wet
    return out
