"""Pure, frame-locked animated light tracks. Values are in Blender scene units."""
import math

def linear_rgb(s):
    vals=[int(s[i:i+2],16)/255 for i in (1,3,5)]
    return tuple(v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4 for v in vals)

def samples(light,count):
    initial={'position':light['position'],'power':light['power'],'color':linear_rgb(light.get('color','#ffffff')),'size':light.get('size',1.)}
    if light['type']!='point': initial['target']=light['target']
    keys=light.get('keys',[])
    if keys and keys[-1]['frame']>=count: raise ValueError('Light key lies outside the baked shot')
    tracks={k:[(0,v)] for k,v in initial.items()}
    for key in keys:
        for k,v in key.items():
            if k=='frame': continue
            tracks[k].append((key['frame'],linear_rgb(v) if k=='color' else v))
    cursors={k:0 for k in tracks}; result=[]
    for frame in range(count if keys else 1):
        row={}
        for k,t in tracks.items():
            j=cursors[k]
            while j+1<len(t) and frame>=t[j+1][0]: j+=1
            cursors[k]=j; f,v=t[j]
            if j==len(t)-1: row[k]=v; continue
            z,w=t[j+1]; u=(frame-f)/(z-f); u=u*u*(3-2*u)
            row[k]=tuple(a+(b-a)*u for a,b in zip(v,w)) if isinstance(v,(list,tuple)) else v+(w-v)*u
        if 'target' in row and sum((a-b)**2 for a,b in zip(row['target'],row['position']))<1e-10: raise ValueError(f'Light position and target coincide at frame {frame}')
        result.append(row)
    return result
