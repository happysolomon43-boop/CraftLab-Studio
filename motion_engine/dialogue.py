"""Reviewed per-speaker phoneme alignments -> layered-face visemes. No inference claim."""
import math
# ARPAbet (stress removed), with a few IPA symbols; unsupported phonemes fail loudly.
GROUPS={'a':'AA AE AH AO AW AY EH ER', 'e':'EY IH IY Y', 'o':'OW OY', 'u':'UH UW W', 'm':'M B P', 'f':'F V', 'l':'L R D T N TH DH S Z SH ZH CH JH K G NG HH', 'rest':'SIL SP SPN PAU'}
MAP={p:v for v,ps in GROUPS.items() for p in ps.split()}
MAP.update({'ɑ':'a','æ':'a','ə':'a','ɛ':'a','i':'e','ɪ':'e','o':'o','ɔ':'o','u':'u','ʊ':'u','m':'m','b':'m','p':'m','f':'f','v':'f','l':'l','ɹ':'l','t':'l','d':'l','n':'l','s':'l','z':'l','ʃ':'l','ʒ':'l','θ':'l','ð':'l','k':'l','g':'l','ŋ':'l','h':'l'})

def viseme(p):
    if not isinstance(p,str) or not p:raise ValueError('Phoneme must be a nonempty string')
    p=p.strip();key=p.upper().rstrip('012')
    if p in MAP:return MAP[p]
    if key in MAP:return MAP[key]
    raise ValueError('Unsupported phoneme '+p+'; supply explicit reviewed viseme')

def schedule(segments,duration):
    if type(duration) not in (int,float) or not math.isfinite(duration) or duration<=0:raise ValueError("Invalid dialogue duration")
    if not isinstance(segments,list):raise ValueError('Phonemes must be a list')
    keys={};last=0.
    for s in segments:
        if not isinstance(s,dict) or set(s)-{'start','end','phoneme','viseme'} or not {'start','end'}<=set(s) or ('phoneme' in s)==('viseme' in s):raise ValueError('Invalid phoneme segment')
        a,b=s['start'],s['end']
        if any(type(v) not in (int,float) or not math.isfinite(v) for v in (a,b)) or not last<=a<b<=duration+1e-8:raise ValueError('Overlapping or out-of-range phoneme timing')
        v=s['viseme'] if 'viseme' in s else viseme(s['phoneme'])
        if v not in GROUPS:raise ValueError('Unknown viseme '+str(v))
        keys[a]=v;keys[b]='rest';last=b
    return [{'at':t,'viseme':v} for t,v in sorted(keys.items())]

def merge(existing,generated):
    # Phoneme visemes are authoritative at their authored timestamps; explicitly reject competing tracks.
    if any('viseme' in k for k in existing):raise ValueError('Use either explicit facial visemes or phoneme performance, not both')
    d={k['at']:dict(k) for k in existing}
    for k in generated:d.setdefault(k['at'],{'at':k['at']}).update(k)
    return [d[t] for t in sorted(d)]
