"""Sample-clock multi-speaker dialogue assembly and reviewed phoneme integration."""
from pathlib import Path
import math, subprocess, tempfile
import numpy as np
import soundfile as sf
from scipy.signal import resample_poly
from reference_engine.common import read,write,digest,identifier
from motion_engine.dialogue import schedule
SR=48000


def render(recipe,base,output):
    """Mix explicitly timed isolated speech stems; preserve overlapping speakers and stereo pan.
    Source tracks are never overwritten. Returns timed per-speaker evidence.
    """
    duration=recipe['duration'];segments=recipe['segments'];base=Path(base).resolve();out=Path(output)
    if type(duration) not in (int,float) or not math.isfinite(duration) or not 0<duration or not isinstance(segments,list) or not 1<=len(segments)<=4096:raise ValueError('Invalid dialogue timeline')
    if out.exists() or out.suffix.lower()!='.wav':raise ValueError('Choose unused WAV output')
    n=round(duration*SR);records=[];windows={}
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='perf_mix_',dir=out.parent) as tmp:
        mix=np.memmap(Path(tmp)/'mix.f32',dtype=np.float32,mode='w+',shape=(n,2))
        for s in segments:
            actor=identifier(s['actor']);p=(base/s['file']).resolve()
            if not p.is_relative_to(base):raise ValueError('Audio source escapes recipe directory')
            a=s['at'];gain=s.get('gain_db',0);pan=s.get('pan',0)
            if not all(type(x) in (int,float) and math.isfinite(x) for x in (a,gain,pan)) or not 0<=a<duration or not -60<=gain<=12 or not -1<=pan<=1:raise ValueError('Invalid audio placement')
            with sf.SoundFile(p) as f:
                if f.frames<=0:raise ValueError('Empty dialogue stem')
                x=f.read(dtype='float32',always_2d=True).mean(axis=1);rate=f.samplerate
            if rate!=SR:
                g=math.gcd(SR,rate);x=resample_poly(x,SR//g,rate//g).astype(np.float32)
            if not len(x) or not np.isfinite(x).all():raise ValueError('Empty or nonfinite dialogue stem')
            expression=None
            if 'expression' in s:
                from .expression import transform
                x,expression=transform(x,SR,s['expression'])
            start=round(a*SR);end=start+len(x)
            if end>n:raise ValueError('Dialogue stem exceeds production clock')
            if any(start<b and end>c for c,b in windows.get(actor,[])):raise ValueError('Overlapping segments for the same speaker')
            windows.setdefault(actor,[]).append((start,end))
            fade=min(round(.008*SR),len(x)//2)
            if fade:x[:fade]*=np.linspace(0,1,fade);x[-fade:]*=np.linspace(1,0,fade)
            if 'spatial' in s:
                if 'pan' in s:raise ValueError('Choose static pan or spatial track')
                from audio_tools.spatial import pan_curve
                stereo=pan_curve(x,SR,s['spatial'])
            else:
                angle=(pan+1)*math.pi/4;stereo=x[:,None]*np.array([math.cos(angle),math.sin(angle)])
            room=None
            if 'room' in s:
                from .master import convolve_chunked_overlap_add
                spec=s['room'];rp=(base/spec['file']).resolve()
                if not rp.is_relative_to(base):raise ValueError('Room response escapes recipe directory')
                with sf.SoundFile(rp) as f:
                    if f.channels not in (1,2) or not 0<f.frames/f.samplerate<=2:raise ValueError('Room response must be mono/stereo and at most 2 seconds')
                    impulse=f.read(dtype='float32',always_2d=True);irate=f.samplerate
                if impulse.shape[1]==1:impulse=np.repeat(impulse,2,axis=1)
                if irate!=SR:
                    g=math.gcd(SR,irate);impulse=resample_poly(impulse,SR//g,irate//g,axis=0)
                stereo=convolve_chunked_overlap_add(stereo,impulse,spec['wet']);room={'impulse_sha256':digest(rp),'wet':spec['wet'],'tail_samples':len(stereo)-len(x),'trimmed_samples':max(0,start+len(stereo)-n)}
            rendered_end=min(n,start+len(stereo));mix[start:rendered_end]+=stereo[:rendered_end-start]*10**(gain/20)
            phonemes=s.get('phonemes',[]);schedule(phonemes,len(x)/SR)
            records.append({'actor':actor,'start_sample':start,'end_sample':end,'source_sha256':digest(p),'phonemes':[{**ph,'start':ph['start']+start/SR,'end':ph['end']+start/SR} for ph in phonemes]})
            if room:records[-1]['room']=room
            if expression is not None:records[-1]['expression']=expression
        mix.flush()
        step=SR*20
        peak=0.0
        for pos in range(0,n,step):
            bp=float(np.max(abs(mix[pos:min(n,pos+step)])))
            if bp>peak:peak=bp
        factor=min(1.,.95/max(peak,1e-9))
        with sf.SoundFile(out,mode='w',samplerate=SR,channels=2,subtype='PCM_24',format='WAV') as wf:
            for pos in range(0,n,step):
                wf.write(mix[pos:min(n,pos+step)]*factor)
        del mix
    return {'schema':'dialogue-performance/v1','sample_rate':SR,'samples':n,'duration':n/SR,'peak_before_limiter':peak,'gain_applied':factor,'audio_sha256':digest(out),'segments':records,'limits':'Phonemes supplied by caller or an external aligner; not inferred from amplitude.'}


def align(source,transcript):
    """PocketSphinx forced phoneme alignment; requires its local acoustic model/dictionary."""
    from pocketsphinx import Decoder
    if not isinstance(transcript,str) or not transcript.strip():raise ValueError('Transcript required')
    with tempfile.TemporaryDirectory() as temp:
        wav=Path(temp)/'audio.raw';subprocess.run(['ffmpeg','-v','error','-y','-i',str(source),'-ar','16000','-ac','1','-f','s16le',str(wav)],check=True);data=wav.read_bytes()
    if not data:raise ValueError('No decoded audio')
    d=Decoder(samprate=16000);d.set_align_text(transcript);d.start_utt();d.process_raw(data,False,True);d.end_utt();d.set_alignment();d.start_utt();d.process_raw(data,False,True);d.end_utt()
    alignment=d.get_alignment();out=[]
    if alignment is None:raise ValueError('Phoneme alignment failed')
    for word in alignment:
        for ph in word:
            if ph.duration>0:out.append({'start':ph.start/100,'end':(ph.start+ph.duration)/100,'phoneme':ph.name})
    if not out:raise ValueError('No aligned phonemes')
    schedule(out,len(data)/32000+.02)
    return {'phonemes':out,'source_sha256':digest(source),'transcript':transcript,'requires_review':True}


def beat_dialogue(report,start,end):
    """Clip absolute sample-clock phonemes to a beat's local time for native motion.dialogue."""
    if not 0<=start<end<=report['duration']+1e-8:raise ValueError('Invalid beat interval')
    actors={}
    for r in report['segments']:
        for ph in r['phonemes']:
            a=max(start,ph['start']);b=min(end,ph['end'])
            if a<b:actors.setdefault(r['actor'],[]).append({**ph,'start':a-start,'end':b-start})
    result=[]
    for actor,ph in sorted(actors.items()):
        ph.sort(key=lambda x:x['start']);schedule(ph,end-start);result.append({'actor':actor,'phonemes':ph})
    return result
