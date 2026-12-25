# python audio_tools/mix.py [total_seconds]   run inside the clip folder   (reads audio/vo.wav, sfx.json, optional audio/music.(wav|mp3)) -> audio/final_audio.wav
# numpy only. Builds a quiet upbeat bed if no music file exists, places sound effects, ducks the bed under the voice,
# then masters to the reference loudness (-14 LUFS, true peak -1 dB).
import json, os, sys, wave, subprocess, glob, tempfile
import numpy as np
SR = 48000
def load(p):
    data=subprocess.run(['ffmpeg','-v','error','-i',p,'-ar',str(SR),'-ac','1','-f','s16le','-'],check=True,capture_output=True).stdout
    return np.frombuffer(data,dtype='<i2').astype(np.float32)/32768
def save(p, x):
    w = wave.open(p, 'w'); w.setnchannels(x.shape[1] if x.ndim==2 else 1); w.setsampwidth(2); w.setframerate(SR); w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes()); w.close()
rms = lambda x: 20 * np.log10(np.sqrt(np.mean(x * x)) + 1e-9) if len(x) else -99.
t_ = lambda d: np.arange(int(d * SR)) / SR
rs = np.random.RandomState(7)
def env(d, a=0.005, r=None): t = t_(d); r = r or d; return np.minimum(1, t / a) * np.exp(-t / (r / 4))
def tone(f, d, a=0.004, harm=(1, 0.3, 0.1)): t = t_(d); return sum(h * np.sin(2 * np.pi * f * (i + 1) * t) for i, h in enumerate(harm)) * env(d, a)
def noise(d): return rs.randn(int(d * SR))
def smooth(x, n): return np.convolve(x, np.ones(min(n,len(x))) / min(n,len(x)), 'same')
SFX = {
    'whoosh': lambda: smooth(noise(0.34), 60) * np.sin(np.pi * t_(0.34) / 0.34) ** 2 * 5.0,                       # big camera moves, entrances
    'pop': lambda: np.sin(2 * np.pi * (520 * t_(0.09) + 2600 * t_(0.09) ** 2)) * env(0.09, 0.002),                # things appearing, face snaps
    'sparkle': lambda: sum(np.pad(tone(f, 0.5, 0.002, (1, 0.2)), (int(i * 0.045 * SR), int((4 - i) * 0.045 * SR))) for i, f in enumerate([1568, 1976, 2349, 3136, 3951])) * 0.5,  # the rule firing
    'ding': lambda: tone(1760, 0.7, 0.002, (1, 0.4, 0.15)) * 0.7,                                                  # idea bulb
    'boing': lambda: np.sin(2 * np.pi * np.cumsum(180 + 240 * np.abs(np.sin(2 * np.pi * 7 * t_(0.38)))) / SR) * env(0.38, 0.004),
    'thud': lambda: np.sin(2 * np.pi * np.cumsum(120 * np.exp(-t_(0.25) * 14) + 45) / SR) * env(0.25, 0.002) * 1.4,
    'sad': lambda: np.concatenate([tone(392, 0.28, 0.01, (1, 0.5)), tone(311, 0.5, 0.01, (1, 0.5))]) * 0.6,
    'rise': lambda: np.sin(2 * np.pi * np.cumsum(300 + 900 * (t_(0.5) / 0.5) ** 2) / SR) * np.sin(np.pi * t_(0.5) / 0.5) * 0.6,   # floating up, growing
    'fall': lambda: np.sin(2 * np.pi * np.cumsum(1100 - 800 * (t_(0.5) / 0.5)) / SR) * np.sin(np.pi * t_(0.5) / 0.5) * 0.6,
    'tick': lambda: tone(2400, 0.04, 0.001, (1,)) * 0.5,
}
def bed(d):  # 112 bpm, C major I-V-vi-IV, marimba plucks + soft bass + shaker. Deliberately simple and quiet.
    out = np.zeros(int(d * SR) + SR); beat = 60 / 112; chords = [[261.6, 329.6, 392.0], [196.0, 246.9, 293.7], [220.0, 261.6, 329.6], [174.6, 220.0, 261.6]]
    def put(x, t, g=1.0):
        i = int(t * SR)
        if i < len(out): n = min(len(x), len(out) - i); out[i:i + n] += x[:n] * g
    b = 0
    while b * beat < d:
        ch = chords[(b // 4) % 4]; step = b % 4
        put(tone(ch[0] / 2, 0.4, 0.004, (1, 0.5, 0.2)), b * beat, 0.5)
        put(tone(ch[[0, 2, 1, 2][step]] * 2, 0.3, 0.002, (1, 0.25)), b * beat, 0.35); put(tone(ch[[1, 0, 2, 1][step]] * 2, 0.25, 0.002, (1, 0.25)), (b + 0.5) * beat, 0.28)
        for k in (0, 0.5): put(smooth(noise(0.05), 3) * env(0.05, 0.002), (b + k) * beat, 0.05)
        b += 1
    return out[:int(d * SR)]
vo = load('audio/vo.wav'); voice_samples=len(vo)
exact = len(sys.argv)>1 and sys.argv[1]=='--samples'
n = int(sys.argv[2]) if exact else int(float(sys.argv[1]) * SR) if len(sys.argv)>1 else len(vo)+int(.35*SR)
if n<=0 or (exact and n<len(vo)):raise ValueError('Invalid audio mix clock')
pad = lambda x: np.pad(x, (0, max(0, n - len(x))))[:n]; vo = pad(vo)
mfile = next((f for f in sorted(glob.glob('audio/music.*'))), None)
creative=json.load(open('creative_direction.json',encoding='utf8')) if os.path.isfile('creative_direction.json') else None
choice=creative['sound_design']['music'] if creative else 'legacy'
if choice=='provided' and not mfile:raise ValueError('Approved supplied music is missing')
if choice=='none':music=np.zeros(n);music_name='none'
elif mfile and choice in ('provided','legacy'):
    track=load(mfile)
    if not len(track):raise ValueError('Music has no samples')
    music=pad(np.tile(track,1+n//len(track)));music_name=mfile
elif choice in ('legacy_synth','legacy'):music=pad(bed(n/SR));music_name='synth bed'
else:raise ValueError('Unsupported creative music policy')
# ---- sound effects: assets/sfx samples first (name_0..k.wav random variant, or name.wav), synth SFX as fallback
LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "sfx")
ALIAS = {"thud": "hit_soft", "pop": "ui_pop", "tick": "ui_toggle", "whoosh": "whoosh"}
_lib = {}
def sample(name, t):
    name = ALIAS.get(name, name)
    if name not in _lib:
        fs = sorted(glob.glob(os.path.join(LIB, name + "_[0-9]*.wav"))) or sorted(glob.glob(os.path.join(LIB, name + ".wav")))
        _lib[name] = [load(f) for f in fs]
    v = _lib[name]
    if not v:
        return None
    return v[int(t * 1000 + 7) % len(v)]
vr = rms(vo[np.abs(vo) > 0.01])
K = 10 ** ((vr + 5) / 20) / 0.9           # a gain-1.0 effect peaks ~5 dB over the voice RMS (v2: was +11, too loud)
sfx = np.zeros(n)
for ev in (json.load(open('sfx.json')) if os.path.exists('sfx.json') else []):
    t, name, gain = ev[:3]
    x = sample(name, t)
    if x is None and name in SFX:
        x = SFX[name](); x = x / (np.abs(x).max() + 1e-9) * 0.9
    if x is None:
        continue
    if len(ev) > 3 and ev[3]:                     # optional length (s): trim with a 0.25 s fade
        L = int(ev[3] * SR)
        if L < len(x):
            x = x[:L].copy(); f = min(L // 2, int(0.25 * SR)); x[-f:] *= np.linspace(1, 0, f)
    i = int(max(0, t) * SR); m = min(len(x), n - i)
    if m > 0:
        sfx[i:i + m] += x[:m] * gain * K
# ---- ambience beds: amb.json [[t0, t1, name, db_under_voice], ...], looped, 0.15 s fades at the cuts
amb = np.zeros(n)
for t0, t1, name, db in (json.load(open('amb.json')) if os.path.exists('amb.json') else []):
    x = sample(name, 0)
    if x is None:
        continue
    i0, i1 = int(t0 * SR), min(n, int(t1 * SR))
    if i1 <= i0:
        continue
    off = int((t0 * 7.3 % (len(x) / SR)) * SR)
    seg = np.tile(x, 2 + (i1 - i0) // len(x))[off:off + i1 - i0]
    seg = seg * 10 ** ((vr - db - rms(x)) / 20)
    f = min(int(0.15 * SR), len(seg) // 2)
    seg[:f] *= np.linspace(0, 1, f); seg[-f:] *= np.linspace(1, 0, f)
    amb[i0:i1] += seg
# duck the music under the voice; level relative to the voice (MUSIC_DB under, default 22)
e = smooth(np.abs(vo), int(0.12 * SR)); duck = 1 - 0.45 * np.clip(e / (e.max() * 0.25 + 1e-9), 0, 1)
music *= 10 ** ((vr - float(os.environ.get("MUSIC_DB", 22)) - rms(music)) / 20); music *= duck
mix = vo + music + sfx + amb
if creative and creative.get('audio_bridges'):
    sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from director_engine.creative.audio_edit import mix as bridge_mix
    mix = mix[:,None]+bridge_mix(creative['audio_bridges'],n,load,os.getcwd())
if os.path.isfile('audio/dialogue.wav'):
    import soundfile as sf
    dialogue,rate=sf.read('audio/dialogue.wav',dtype='float32',always_2d=True)
    if rate!=SR or dialogue.shape[1]!=2 or abs(len(dialogue)-n)>round(SR/24)+1 or not np.isfinite(dialogue).all():raise ValueError('Dialogue layer must match production sample clock and stereo format')
    dialogue=np.pad(dialogue,((0,max(0,n-len(dialogue))),(0,0)))[:n]
    mix=(mix[:,None] if mix.ndim==1 else mix)+dialogue
fade = min(n,int(0.05 * SR))
if exact: fade=min(fade,n-voice_samples)
if fade: mix[-fade:] *= np.linspace(1, 0, fade)[:,None] if mix.ndim==2 else np.linspace(1, 0, fade)
save('audio/mix.wav', mix * min(.8,.95/max(float(np.max(np.abs(mix))),1e-9)))
filters='acompressor=threshold=-18dB:ratio=3:attack=5:release=80,loudnorm=I=-14:TP=-1:LRA=5'
if exact:filters+=',aresample=48000,apad=whole_len='+str(n)+',atrim=end_sample='+str(n)
subprocess.run(['ffmpeg','-v','error','-y','-i','audio/mix.wav','-af',filters,'-ar','48000','-ac','2','audio/final_audio.wav'],check=True)
if exact:
    with wave.open('audio/final_audio.wav','rb') as f:
        if f.getnframes()!=n or f.getframerate()!=SR or f.getnchannels()!=2:raise ValueError('Mastered audio clock mismatch')
print(json.dumps({'seconds': round(n / SR, 2), 'voice_rms_db': round(float(vr), 1), 'bed_rms_db': round(float(rms(music)), 1), 'sfx_events': int(len(json.load(open('sfx.json')))) if os.path.exists('sfx.json') else 0, 'sfx_rms_db': round(float(rms(sfx[np.abs(sfx) > 1e-4])) if np.abs(sfx).max() > 0 else -99, 1), 'amb_rms_db': round(float(rms(amb)), 1), 'music': music_name}))

