"""Strict final-audio word alignment. No fabricated timestamps or implicit model downloads."""
import difflib
import hashlib
import math
import re
import subprocess
import unicodedata
from pathlib import Path
import numpy as np
import soundfile as sf
from reference_engine.common import digest

SR = 48000


def need(ok, message):
    if not ok:
        raise ValueError(message)


def token(value):
    return ''.join(c for c in unicodedata.normalize('NFKC', value).casefold().replace('’', "'") if c.isalnum() or c == "'")


def text_hash(text):
    return hashlib.sha256(' '.join(text.split()).encode('utf-8')).hexdigest()


def audio_contract(audio):
    h = digest(audio)
    with sf.SoundFile(audio) as f:
        need(f.format == 'WAV' and f.samplerate == SR and f.channels == 1 and 0 < f.frames <= SR * 3600, 'Supply final mono 48 kHz WAV (maximum one hour)')
        count = f.frames
    need(digest(audio) == h, 'Audio changed during inspection')
    return {'audio_sha256': h, 'sample_rate': SR, 'samples': count}


def reconcile(text, observations, contract, minimum=.65):
    """Monotone exact normalized token match. Unmatched/low-confidence tokens stay unresolved.
    An ASR probability is not calibrated alignment accuracy. Numbers/contractions that do
    not match one-to-one require a corrected transcript/observations, not guessed times.
    """
    need(isinstance(text, str) and 0 < len(text.split()) <= 5000, 'Invalid transcript')
    need(type(minimum) in (int, float) and math.isfinite(minimum) and 0 <= minimum <= 1, 'Invalid probability threshold')
    need(type(contract['samples']) is int and contract['samples'] > 0 and contract['sample_rate'] == SR, 'Invalid sample clock')
    need(isinstance(observations, list) and len(observations) <= 10000, 'Invalid observations')
    words = text.split(); norms = [token(w) for w in words]
    observed = []; last = 0
    for row in observations:
        need(isinstance(row, dict) and set(row) == {'word','start','end','probability'} and isinstance(row['word'], str), 'Invalid observation')
        s,e,p = (row[k] for k in ('start','end','probability'))
        need(all(type(v) in (float,int) and math.isfinite(v) for v in (s,e,p)) and 0 <= s < e and 0 <= p <= 1, 'Invalid observed interval')
        a,b = round(s*SR),round(e*SR)
        need(last <= a < b <= contract['samples'], 'Observed words overlap or exceed final audio clock')
        last = b
        if token(row['word']): observed.append({'word':row['word'],'start_sample':a,'end_sample':b,'probability':p})
    rows = [{'index':i,'word':w,'status':'unmatched','start_sample':None,'end_sample':None,'probability':None} for i,w in enumerate(words)]
    # SequenceMatcher's repeated-token anchors are ambiguous when a repeated word
    # is omitted. Never turn partial alignment into an automatic native schedule.
    used = set()
    m = difflib.SequenceMatcher(None,norms,[token(x['word']) for x in observed],autojunk=False)
    for i,j,n in m.get_matching_blocks():
        for k in range(n):
            if not norms[i+k]: continue
            x=observed[j+k];used.add(j+k)
            rows[i+k].update(status='matched' if x['probability']>=minimum else 'low_probability', start_sample=x['start_sample'],end_sample=x['end_sample'],probability=x['probability'])
    extras=[x for i,x in enumerate(observed) if i not in used]
    ready=all(x['status']=='matched' for x in rows) and not extras
    return {'schema':'final-word-alignment/v1',**contract,'transcript_sha256':text_hash(text),'minimum_probability':minimum,'words':rows,'unmatched_observations':extras,'matched_words':sum(x['status']=='matched' for x in rows),'ready':ready,'requires_listening_review':True}


def align(audio, text, model_dir, language=None, minimum=.65):
    contract=audio_contract(audio);model_dir=Path(model_dir).resolve(strict=True)
    files=[model_dir/n for n in ('model.bin','tokenizer.json','config.json')]
    need(model_dir.is_dir() and all(p.is_file() and not p.is_symlink() for p in files), 'Supply complete installed local Faster Whisper model directory')
    hashes={p.name:digest(p) for p in files}
    if language is not None: need(isinstance(language,str) and re.fullmatch('[a-z]{2,3}',language), 'Invalid language code')
    from faster_whisper import WhisperModel
    pcm=subprocess.run(['ffmpeg','-nostdin','-v','error','-i',str(audio),'-ac','1','-ar','16000','-f','f32le','pipe:1'],check=True,capture_output=True).stdout
    signal=np.frombuffer(pcm,dtype='<f4').copy();need(len(signal)>0 and np.isfinite(signal).all(),'Invalid decoded audio')
    model=WhisperModel(str(model_dir),device='cpu',compute_type='int8',local_files_only=True)
    segments,info=model.transcribe(signal,word_timestamps=True,vad_filter=False,language=language,condition_on_previous_text=False)
    observed=[]
    for s in segments:
        for w in s.words or []:
            observed.append({'word':w.word,'start':w.start,'end':w.end,'probability':w.probability})
    need(audio_contract(audio)==contract,'Audio changed during alignment')
    need({p.name:digest(p) for p in files}==hashes,'Model changed during alignment')
    r=reconcile(text,observed,contract,minimum);r['provider']='faster-whisper';r['language']=info.language;r['model_sha256']=hashes['model.bin'];r['model_files_sha256']=hashes
    return r


def native_timings(report,audio,text):
    """Validate evidence before using it as the studio's authoritative script clock."""
    contract=audio_contract(audio)
    need(report.get('schema')=='final-word-alignment/v1' and all(report.get(k)==v for k,v in contract.items()) and report.get('transcript_sha256')==text_hash(text),'Stale or incompatible audio/transcript evidence')
    minimum=report.get('minimum_probability');need(type(minimum) in (int,float) and 0<=minimum<=1,'Invalid alignment threshold')
    rows=report.get('words');words=text.split()
    need(isinstance(rows,list) and len(rows)==len(words)>0 and report.get('ready') is True and report.get('unmatched_observations')==[] and report.get('matched_words')==len(words) and report.get('requires_listening_review') is True,'Alignment unresolved; review and correct observations first')
    times=[];last=0
    for i,(w,r) in enumerate(zip(words,rows)):
        a,b,p=r.get('start_sample'),r.get('end_sample'),r.get('probability')
        need(r.get('index')==i and r.get('word')==w and r.get('status')=='matched' and type(a) is int and type(b) is int and last<=a<b<=contract['samples'] and type(p) in (int,float) and minimum<=p<=1,'Invalid aligned word evidence')
        last=b;times.append([a/SR,b/SR])
    return {'words':words,'times':times,'duration':contract['samples']/SR,'audio_sha256':contract['audio_sha256'],'sample_rate':SR,'samples':contract['samples'],'alignment':'final-word-alignment/v1'}
