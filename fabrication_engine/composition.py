"""Deterministic, bounded raster composition in top-left pixel coordinates.
Artwork is independent of physical geometry. Text is never silently clipped, rewritten, substituted or shrunk to fit.
Explicit word wrapping preserves the original content in the evidence record.
"""
import io
import hashlib
import unicodedata
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont,ImageFilter,ImageOps,features
from .contracts import *
from reference_engine.common import ROOT


def sha(data):return hashlib.sha256(data).hexdigest()

def resources(spec,base):
    require(isinstance(spec,dict) and len(spec)<=64,'Invalid resource map')
    result={};total=0;base=Path(base).resolve()
    for name,r in sorted(spec.items()):
        identifier(name);resource_spec(r)
        if 'photograph' in r:
            from .photography import resource
            path,_=resource(r)
        elif 'studio_font' in r:
            path=ROOT/'assets'/'fonts'/FONT_NAMES[r['studio_font']]
        else:
            raw=Path(r['path']);require(not raw.is_absolute() and '..' not in raw.parts,'Resource path must be relative to recipe directory')
            path=base/raw;require(path.resolve().is_relative_to(base),'Resource escapes recipe directory')
        require(path.is_file() and not path.is_symlink(),'Resource must be a regular local file')
        n=path.stat().st_size;total+=n;require(0<n<=MAX_INPUT_BYTES and total<=MAX_INPUT_BYTES,'Resource byte budget exceeded')
        data=path.read_bytes();require(len(data)==n,'Resource changed during read');result[name]=data
    return result


def image_bytes(data):
    with Image.open(io.BytesIO(data)) as im:
        require(im.format in ('PNG','JPEG','WEBP') and getattr(im,'n_frames',1)==1,'Use a static PNG, JPEG or WebP image')
        require(0<im.width<=8192 and 0<im.height<=8192 and im.width*im.height<=MAX_PIXELS,'Image exceeds input pixel budget')
        return ImageOps.exif_transpose(im).convert('RGBA')


def png(im):
    out=io.BytesIO();im.save(out,format='PNG',compress_level=9);return out.getvalue()


def _font(data,px,axes=None):
    f=ImageFont.truetype(io.BytesIO(data),px)
    if axes is not None:
        require(isinstance(axes,list) and len(axes)<=16,'Invalid variable font axes')
        limits=f.get_variation_axes();require(len(axes)==len(limits),'Provide every variable font axis in font order')
        f.set_variation_by_axes([number(v,a['minimum'],a['maximum'],'font axis') for v,a in zip(axes,limits)])
    return f


def _text(layer,draw,resource,canvas):
    w,h=canvas
    fields(layer,('kind','id','bounds','text','font','font_size','color'),('align','valign','line_spacing','tracking','stroke_width','stroke_color','axes','direction','language','clip','opacity','shadow','wrap','flow'),'text layer')
    x,y,bw,bh=rect(layer['bounds'],w,h);s=text(layer['text'],'authored text',8192)
    f=_font(resource(layer['font'],'font'),integer(layer['font_size'],6,1024,'font size'),layer.get('axes'))
    spacing=integer(layer.get('line_spacing',0),0,512,'line spacing');tracking=integer(layer.get('tracking',0),-32,128,'tracking')
    stroke=integer(layer.get('stroke_width',0),0,32,'stroke width');align=layer.get('align','left');valign=layer.get('valign','top')
    require(align in ('left','center','right') and valign in ('top','center','bottom'),'Invalid text alignment')
    kwargs={}
    if 'direction' in layer or 'language' in layer:
        require(features.check_feature('raqm'),'Directional/language shaping requires Pillow RAQM')
        if 'direction' in layer:require(layer['direction'] in ('ltr','rtl'),'Direction must be ltr or rtl');kwargs['direction']=layer['direction']
        if 'language' in layer:kwargs['language']=text(layer['language'],'language',32)
    # Fail closed on missing glyphs rather than drawing a box in place of authored lettering.
    missing=f.getmask('\U0010ffff');missing_key=(missing.size,bytes(missing))
    for c in set(s):
        if c.isspace() or unicodedata.category(c) in ('Cf','Mn','Me'):continue
        mask=f.getmask(c);require((mask.size,bytes(mask))!=missing_key,f'Font has no glyph for U+{ord(c):04X}')
    require(not tracking or (s.isascii() and not kwargs),'Custom tracking supports simple ASCII only; shaped Unicode uses font kerning')
    ink=color(layer['color']);stroke_fill=color(layer.get('stroke_color',layer['color']))
    require(ink[3]>0 or (stroke and stroke_fill[3]>0),'Text must have visible ink')
    ascent,descent=f.getmetrics();line_height=ascent+descent+spacing
    if 'flow' in layer:
        require(not tracking and 'wrap' not in layer,'Editorial flow owns line wrapping and spacing')
        from .editorial import render
        boxes,flow=render(layer,draw,f,s,(x,y,bw,bh),kwargs,ink,stroke,stroke_fill,line_height)
        return {'text':s,'font':layer['font'],'font_sha256':sha(resource(layer['font'],'font')),'ink_bounds':boxes,'flow':flow}
    lines=s.split('\n')
    if 'wrap' in layer:
        require(layer['wrap']=='word','Text wrap must be word')
        require(not tracking,'Word wrap with custom tracking is not supported')
        import re
        wrapped=[]
        for line in lines:
            if not line:wrapped.append('');continue
            current=''
            for word in re.findall(r'\S+|[^\S\n]+',line):
                candidate=current+word
                box=f.getbbox(candidate,anchor='ls',stroke_width=stroke,**kwargs)
                if box[2]-box[0]>bw and current.strip() and word.strip():
                    wrapped.append(current.rstrip());current=word
                else:current=candidate
            wrapped.append(current.rstrip())
        lines=wrapped
    require(len(lines)<=128,'Text line budget exceeded');rows=[]
    for line in lines:
        if tracking:
            positions=[];pen=0.
            for i,c in enumerate(line):
                positions.append((pen,c));pen+=f.getlength(c)+tracking
                if i+1<len(line):pen+=f.getlength(c+line[i+1])-f.getlength(c)-f.getlength(line[i+1])
            boxes=[(p+a,b,p+c,d) for p,ch in positions for a,b,c,d in [f.getbbox(ch,anchor='ls',stroke_width=stroke)]]
            bb=(min((b[0] for b in boxes),default=0),min((b[1] for b in boxes),default=0),max((b[2] for b in boxes),default=0),max((b[3] for b in boxes),default=0))
        else:
            positions=None;bb=f.getbbox(line,anchor='ls',stroke_width=stroke,**kwargs)
        rows.append((line,positions,bb))
    top=min(i*line_height+b[1] for i,(_,_,b) in enumerate(rows));bottom=max(i*line_height+b[3] for i,(_,_,b) in enumerate(rows));height=bottom-top
    require(height>0 and height<=bh,'Text does not fit vertical bounds; edit layout or font size')
    baseline=y-top+({'top':0,'center':(bh-height)/2,'bottom':bh-height}[valign]);boxes=[]
    for i,(line,positions,bb) in enumerate(rows):
        width=bb[2]-bb[0];require(width<=bw,'Text does not fit horizontal bounds; edit layout or insert explicit line break')
        left=x-bb[0]+({'left':0,'center':(bw-width)/2,'right':bw-width}[align]);by=baseline+i*line_height
        if positions is None:draw.text((left,by),line,font=f,anchor='ls',fill=ink,stroke_width=stroke,stroke_fill=stroke_fill,**kwargs)
        else:
            for pen,c in positions:draw.text((left+pen,by),c,font=f,anchor='ls',fill=ink,stroke_width=stroke,stroke_fill=stroke_fill)
        if line.strip():boxes.append([round(left+bb[0],3),round(by+bb[1],3),round(left+bb[2],3),round(by+bb[3],3)])
    return {'text':s,'font':layer['font'],'font_sha256':sha(resource(layer['font'],'font')),'ink_bounds':boxes}


def compose(spec,resource_specs,blobs):
    from .layout import expand
    spec=expand(spec)
    fields(spec,('size','background','layers'),('category',),'artwork')
    w,h=size(spec['size']);layers=spec['layers'];require(isinstance(layers,list) and 1<=len(layers)<=MAX_LAYERS and w*h*len(layers)<=300_000_000,'Artwork layer/work budget exceeded')
    if 'category' in spec:text(spec['category'],'artwork category',128)
    require(set(resource_specs)==set(blobs),'Resource snapshot mismatch')
    used=set()
    def resource(name,kind):
        identifier(name);require(name in blobs and resource_specs[name]['kind']==kind,'Missing or incompatible resource: '+name);used.add(name);return blobs[name]
    canvas=Image.new('RGBA',(w,h),color(spec['background']));seen=set();records=[];text_masks={}
    shared=('clip','opacity','shadow')
    for layer in layers:
        require(isinstance(layer,dict),'Layer must be object');name=identifier(layer.get('id'));require(name not in seen,'Duplicate layer id');seen.add(name);kind=layer.get('kind')
        overlay=Image.new('RGBA',(w,h));d=ImageDraw.Draw(overlay);record={'id':name,'kind':kind}
        if kind=='text' and 'rich' in layer:
            fields(layer,('kind','id','bounds','text','font','font_size','color','rich'),('align','valign',*shared),'rich text layer')
            integer(layer['font_size'],6,1024,'font size');require(color(layer['color'])[3]>0,'Invisible base text')
            from .rich_text import render
            tile,xy,proof=render(layer,resource,(w,h));overlay.alpha_composite(tile,xy);record.update(proof)
        elif kind=='text':record.update(_text(layer,d,resource,(w,h)))
        elif kind in ('rectangle','ellipse'):
            fields(layer,('kind','id','bounds','fill'),('outline','width','radius',*shared),kind)
            x,y,a,b=rect(layer['bounds'],w,h);box=(x,y,x+a-1,y+b-1);fill=color(layer['fill']);outline=color(layer['outline']) if 'outline' in layer else None;sw=integer(layer.get('width',1),1,min(a,b), 'outline width')
            if kind=='ellipse':require('radius' not in layer,'Ellipse does not accept radius');d.ellipse(box,fill,outline,sw)
            else:d.rounded_rectangle(box,radius=integer(layer.get('radius',0),0,min(a,b)//2,'radius'),fill=fill,outline=outline,width=sw)
        elif kind in ('polygon','path'):
            fields(layer,('kind','id','points','fill'),('width',*shared),kind);p=points(layer['points'],w,h,3 if kind=='polygon' else 2)
            if kind=='polygon':require('width' not in layer,'Polygon uses fill only');d.polygon(p,fill=color(layer['fill']))
            else:d.line(p,fill=color(layer['fill']),width=integer(layer.get('width',1),1,128,'path width'),joint='curve')
        elif kind=='compound_vector':
            from .compound import raster
            tile,xy,proof=raster(layer,(w,h));overlay.alpha_composite(tile,xy);record.update(proof)
        elif kind=='gradient':
            fields(layer,('kind','id','bounds','from','to','axis'),shared,kind);x,y,a,b=rect(layer['bounds'],w,h);c0,c1=color(layer['from']),color(layer['to']);axis=layer['axis'];require(axis in ('x','y'),'Gradient axis must be x or y')
            n=a if axis=='x' else b
            for i in range(n):
                c=tuple(round(u+(v-u)*i/max(1,n-1)) for u,v in zip(c0,c1));d.line((x+i,y,x+i,y+b-1) if axis=='x' else (x,y+i,x+a-1,y+i),fill=c)
        elif kind=='gradient_stops':
            fields(layer,('kind','id','bounds','stops','axis'),shared,kind)
            x,y,a,b=rect(layer['bounds'],w,h);stops=layer['stops']
            require(isinstance(stops,list) and 2<=len(stops)<=16,'Gradient needs 2–16 stops')
            values=[]
            for stop in stops:
                require(isinstance(stop,list) and len(stop)==2,'Invalid gradient stop')
                values.append((number(stop[0],0,1,'gradient offset'),color(stop[1])))
            require(values[0][0]==0 and values[-1][0]==1 and all(t[0]<u[0] for t,u in zip(values,values[1:])),'Gradient stops must strictly cover 0–1')
            axis=layer['axis'];require(axis in ('x','y','radial'),'Invalid gradient axis')
            from bisect import bisect_right
            offsets=[t for t,_ in values]
            def sample(t):
                i=min(len(values)-2,max(0,bisect_right(offsets,t)-1))
                u,c=values[i];v,e=values[i+1];k=(t-u)/(v-u)
                return tuple(round(m+(n-m)*k) for m,n in zip(c,e))
            if axis=='radial':
                require(a*b<=4_194_304,'Radial gradient pixel budget exceeded')
                from math import hypot
                tile=Image.new('RGBA',(a,b))
                tile.putdata([sample(min(1,hypot((2*i+1-a)/a,(2*j+1-b)/b))) for j in range(b) for i in range(a)])
                overlay.alpha_composite(tile,(x,y))
            else:
                n=a if axis=='x' else b
                for i in range(n):
                    d.line((x+i,y,x+i,y+b-1) if axis=='x' else (x,y+i,x+a-1,y+i),fill=sample(i/max(1,n-1)))
        elif kind=='image':
            fields(layer,('kind','id','bounds','resource','fit'),('radius','crop',*shared),kind);x,y,a,b=rect(layer['bounds'],w,h);im=image_bytes(resource(layer['resource'],'image'))
            if 'crop' in layer:
                cx,cy,cw,ch=rect(layer['crop'],im.width,im.height,'image crop');im=im.crop((cx,cy,cx+cw,cy+ch))
            fit=layer['fit'];require(fit in ('contain','cover','stretch'),'Image fit must be explicit')
            if fit=='contain':im=ImageOps.contain(im,(a,b),Image.Resampling.LANCZOS)
            elif fit=='cover':im=ImageOps.fit(im,(a,b),Image.Resampling.LANCZOS)
            else:im=im.resize((a,b),Image.Resampling.LANCZOS)
            if 'radius' in layer:
                from PIL import ImageChops
                mask=Image.new('L',im.size);ImageDraw.Draw(mask).rounded_rectangle((0,0,im.width-1,im.height-1),radius=integer(layer['radius'],0,min(im.size)//2,'image radius'),fill=255);im.putalpha(ImageChops.multiply(im.getchannel('A'),mask))
            overlay.alpha_composite(im,(x+(a-im.width)//2,y+(b-im.height)//2));record.update(resource=layer['resource'],resource_sha256=sha(blobs[layer['resource']]))
        else:raise ValueError('Unknown artwork layer kind: '+str(kind))
        opacity=number(layer.get('opacity',1),0,1,'layer opacity')
        require(kind!='text' or opacity>0,'Authored text cannot be completely transparent')
        if 'clip' in layer:
            from PIL import ImageChops
            x,y,a,b=rect(layer['clip'],w,h,'clip');mask=Image.new('L',(w,h));ImageDraw.Draw(mask).rectangle((x,y,x+a-1,y+b-1),fill=255)
            if kind=='text':require(all(x<=p[0] and y<=p[1] and p[2]<=x+a and p[3]<=y+b for p in record['ink_bounds']),'Clip would remove authored text')
            overlay.putalpha(ImageChops.multiply(overlay.getchannel('A'),mask))
        if opacity!=1:overlay.putalpha(overlay.getchannel('A').point(lambda x:round(x*opacity)))
        shadow_alpha=None
        if 'shadow' in layer:
            s=fields(layer['shadow'],('offset','blur','color'),label='shadow');dx,dy=vector(s['offset'],2,-256,256,'shadow offset');require(int(dx)==dx and int(dy)==dy,'Shadow offsets must be integers');c=color(s['color']);mask=overlay.getchannel('A').filter(ImageFilter.GaussianBlur(integer(s['blur'],0,64,'shadow blur')));shadow=Image.new('RGBA',(w,h),c);shadow.putalpha(mask.point(lambda x:round(x*c[3]/255)));canvas.alpha_composite(shadow,(int(dx),int(dy)));shadow_alpha=Image.new('L',(w,h));shadow_alpha.paste(shadow.getchannel('A'),(int(dx),int(dy)))
        # Track whether later layers cover authored lettering. This checks the
        # authored image, not eventual legibility under 3D camera/lighting.
        from PIL import ImageChops
        alpha=overlay.getchannel('A')
        for key,(mask,count,strength) in list(text_masks.items()):
            remain=ImageChops.multiply(mask,ImageChops.invert(alpha))
            if shadow_alpha is not None:remain=ImageChops.multiply(remain,ImageChops.invert(shadow_alpha))
            text_masks[key]=(remain,count,strength)
        if kind=='text':
            trial=Image.alpha_composite(canvas,overlay)
            delta=ImageChops.difference(canvas.convert('RGB'),trial.convert('RGB'))
            channels=delta.split();contrast=ImageChops.lighter(ImageChops.lighter(channels[0],channels[1]),channels[2])
            visible=ImageChops.multiply(alpha,contrast.point(lambda p:255 if p>=8 else 0))
            count=sum(visible.histogram()[1:]);require(count>0,'Authored text has no contrasting visible pixels')
            text_masks[name]=(visible,count,sum(i*n for i,n in enumerate(visible.histogram())))
        canvas.alpha_composite(overlay);records.append(record)
    for record in records:
        if record['kind']=='text':
            mask,count,strength=text_masks[record['id']];hist=mask.histogram();remaining=sum(hist[1:]);require(remaining>=.98*count and sum(i*n for i,n in enumerate(hist))>=.98*strength,'Later artwork layers obscure authored lettering; reorder or redesign')
            record['contrasting_ink_pixels']=count;record['uncovered_ink_pixels']=remaining
    return canvas,{'size':[w,h],'layers':records,'resources':sorted(used),'pixel_sha256':sha(canvas.tobytes()),'png_sha256':sha(png(canvas))}
