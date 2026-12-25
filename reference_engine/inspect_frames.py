from .common import *

def inspect_frames(source,start,end,step,out):
    add_rea()
    from rea_video.media import video_info,extract_frames
    from PIL import Image,ImageDraw,ImageOps
    source=Path(source).resolve(strict=True); out=Path(out)
    info=video_info(source)
    if not (0<=start<=end and step>=1 and end<info.nb_frames and (end-start)//step<=499): raise ValueError('Frame range is invalid or exceeds 500 samples')
    picks=[(i,out/f'frame_{i:07d}.jpg') for i in range(start,end+1,step)]
    extract_frames(source,picks,width=640)
    for k in range(0,len(picks),16):
        w,h=240,426; sheet=Image.new('RGB',(4*w,4*(h+24)),'#101620'); draw=ImageDraw.Draw(sheet)
        for j,(i,p) in enumerate(picks[k:k+16]):
            x,y=j%4*w,j//4*(h+24); im=Image.open(p).convert('RGB'); sheet.paste(ImageOps.contain(im,(w,h)),(x,y+22)); draw.text((x+4,y+4),f'source frame {i}',fill='white')
        sheet.save(out/f'sheet_{k//16+1:03d}.jpg',quality=92)
    print(f'{len(picks)} exact source frames exported to {out}')
