"""Deterministic vignette pass for renderer output, without altering frame count or audio."""
def vignette(path,strength):
    if not strength: return
    import numpy as np
    from PIL import Image
    with Image.open(path) as im:
        a=np.asarray(im.convert('RGB'),dtype=np.float32)
    h,w=a.shape[:2]; y,x=np.ogrid[-1:1:complex(0,h),-1:1:complex(0,w)]
    r=np.clip((x*x+y*y-.22)/1.78,0,1); factor=1-strength*r*r*(3-2*r)
    out=Image.fromarray(np.clip(a*factor[:,:,None]+.5,0,255).astype(np.uint8),'RGB'); out.save(path)
