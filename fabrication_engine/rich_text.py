"""Source-bound rich typography with private font resources and native Pango shaping.

The host compositor uses Pango/Cairo for bidirectional layout, script shaping,
Unicode line breaking and styled runs. Native structural validators do not load
the graphical libraries. All fonts are explicitly declared local resources.
"""
import hashlib
import io
import math
import re
from .contracts import fields, require, identifier, integer, number, color, text

SCALE=1024

def validate(layer):
    rich=fields(layer['rich'],('runs',),('columns','gutter','indent','spacing','justify','direction','wrap','widow','orphan','justify_limit','column_order'),'rich text')
    source=text(layer['text'],'authored text',8192)
    runs=rich['runs'];require(isinstance(runs,list) and 1<=len(runs)<=256,'Rich text run count outside budget')
    used={identifier(layer['font'])}
    for r in runs:
        fields(r,('text',),('font','size','color','italic','underline','strike','rise','tracking','language','features'),'text run')
        require(isinstance(r['text'],str) and r['text'] and all(ord(c)>=32 or c=='\n' for c in r['text']),'Invalid rich text run')
        if 'font' in r:used.add(identifier(r['font']))
        if 'size' in r:integer(r['size'],6,1024,'run font size')
        if 'color' in r:require(color(r['color'])[3]>0,'Invisible text run')
        for k in ('italic','underline','strike'):
            if k in r:require(type(r[k]) is bool,'Run '+k+' must be boolean')
        for k in ('rise','tracking'):
            if k in r:number(r[k],-128,128,k)
        if 'language' in r:require(isinstance(r['language'],str) and re.fullmatch(r'[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*',r['language']),'Invalid run language')
        if 'features' in r:require(isinstance(r['features'],str) and re.fullmatch(r'[A-Za-z0-9]{4}=[01](?:,[A-Za-z0-9]{4}=[01])*',r['features']) and len(r['features'])<=128,'Invalid OpenType feature list')
    require(''.join(r['text'] for r in runs)==source,'Rich runs change protected text')
    integer(rich.get('columns',1),1,12,'columns');integer(rich.get('gutter',16),0,512,'gutter')
    integer(rich.get('indent',0),0,1024,'indent');integer(rich.get('spacing',0),0,512,'spacing')
    require(type(rich.get('justify',False)) is bool,'Justify must be boolean')
    if 'justify_limit' in rich:
        require(rich.get('justify',False),'Justification limit requires authored justification')
        number(rich['justify_limit'],0,1,'maximum proportional line expansion')
    require(rich.get('column_order','ltr') in ('ltr','rtl'),'Invalid editorial column order')
    require(rich.get('direction','auto') in ('auto','ltr','rtl'),'Invalid base direction')
    require(rich.get('wrap','word_char') in ('word','char','word_char'),'Invalid line breaking')
    integer(rich.get('widow',2),1,8,'widow lines');integer(rich.get('orphan',2),1,8,'orphan lines')
    return rich,used

def receipt(layer,row,hashes=None):
    rich,used=validate(layer)
    require(row.get('rich_runs')==rich['runs'],'Rich run styles differ from source')
    mapping=row.get('font_resources')
    require(isinstance(mapping,dict) and set(mapping)==used,'Rich font resource coverage differs')
    if hashes is not None:require(mapping=={k:hashes[k] for k in used},'Rich font resource fingerprints differ')

def _library():
    import ctypes as C, ctypes.util
    names=('pango-1.0','pangocairo-1.0','pangoft2-1.0','fontconfig','gobject-2.0')
    libs=[]
    for name in names:
        path=ctypes.util.find_library(name);require(path,'Rich typography requires native '+name)
        libs.append(C.CDLL(path))
    p,pc,pf,fc,g=libs
    ptr=C.c_void_p;i=C.c_int;s=C.c_char_p;u=C.c_uint
    class Rect(C.Structure):_fields_=[('x',i),('y',i),('width',i),('height',i)]
    class Line(C.Structure):_fields_=[('layout',ptr),('start_index',i),('length',i)]
    def bind(lib,name,result,*args):
        f=getattr(lib,name);f.restype=result;f.argtypes=args;return f
    api={}
    for lib,name,result,args in [
        (fc,'FcConfigCreate',ptr,()),(fc,'FcConfigAppFontAddFile',i,(ptr,s)),(fc,'FcConfigBuildFonts',i,(ptr,)),(fc,'FcConfigDestroy',None,(ptr,)),
        (pc,'pango_cairo_font_map_new',ptr,()),(pc,'pango_cairo_context_set_resolution',None,(ptr,C.c_double)),(pf,'pango_fc_font_map_set_config',None,(ptr,ptr)),
        (p,'pango_font_map_create_context',ptr,(ptr,)),(p,'pango_layout_new',ptr,(ptr,)),(p,'pango_context_set_base_dir',None,(ptr,i)),
        (p,'pango_layout_set_markup',None,(ptr,s,i)),(p,'pango_layout_get_text',s,(ptr,)),(p,'pango_layout_set_width',None,(ptr,i)),(p,'pango_layout_set_wrap',None,(ptr,i)),
        (p,'pango_layout_set_auto_dir',None,(ptr,i)),(p,'pango_layout_set_alignment',None,(ptr,i)),(p,'pango_layout_set_justify',None,(ptr,i)),
        (p,'pango_layout_set_indent',None,(ptr,i)),(p,'pango_layout_set_spacing',None,(ptr,i)),
        (p,'pango_layout_get_unknown_glyphs_count',i,(ptr,)),(p,'pango_layout_get_iter',ptr,(ptr,)),
        (p,'pango_layout_iter_get_line_readonly',ptr,(ptr,)),(p,'pango_layout_iter_get_line_extents',None,(ptr,C.POINTER(Rect),C.POINTER(Rect))),
        (p,'pango_layout_iter_get_baseline',i,(ptr,)),(p,'pango_layout_iter_next_line',i,(ptr,)),(p,'pango_layout_iter_free',None,(ptr,)),
        (p,'pango_layout_line_get_extents',None,(ptr,C.POINTER(Rect),C.POINTER(Rect))),
        (pc,'pango_cairo_show_layout_line',None,(ptr,ptr)),(g,'g_object_unref',None,(ptr,)),
        (p,'pango_version_string',s,())]:
        api[name]=bind(lib,name,result,*args)
    return api,Rect,Line,libs

def _private_font(data,alias,path):
    # Private unique family names prevent fontconfig from confusing two
    # different uploaded faces with identical public family/style names.
    from fontTools.ttLib import TTFont
    with TTFont(io.BytesIO(data),recalcTimestamp=False) as font:
        require('name' in font,'Rich typography requires a named OpenType font')
        for row in font['name'].names:
            replacement={1:alias,2:'Regular',4:alias,6:alias,16:alias,17:'Regular',21:alias,22:'Regular'}.get(row.nameID)
            if replacement is not None:
                row.string=replacement.encode(row.getEncoding(),errors='strict')
        font.save(path,reorderTables=False)

def render(layer,resource,canvas):
    import ctypes as C
    import tempfile,os
    from pathlib import Path
    from xml.sax.saxutils import escape,quoteattr
    import cairocffi as cairo
    from PIL import Image
    from .contracts import rect
    rich,used=validate(layer);x,y,w,h=rect(layer['bounds'],*canvas)
    cols=rich.get('columns',1);gap=rich.get('gutter',16) if cols>1 else 0;cw=(w-gap*(cols-1))//cols
    require(cw>=8 and rich.get('indent',0)<cw,'Rich columns have no usable measure')
    require(layer.get('align','left') in ('left','center','right'),'Invalid rich alignment')
    require(layer.get('valign','top')=='top','Rich editorial flow begins at top')
    api,Rect,Line,libs=_library()
    a=api;config=fontmap=context=layout=iterator=None
    images=[];proof=[]
    font_bytes={k:resource(k,'font') for k in sorted(used)}
    hashes={k:hashlib.sha256(v).hexdigest() for k,v in font_bytes.items()}
    aliases={k:'StudioFace'+str(i) for i,k in enumerate(sorted(used))}
    with tempfile.TemporaryDirectory(prefix='studio-rich-fonts-') as td:
        try:
            config=a['FcConfigCreate']();require(config,'Cannot create private font configuration')
            for k,data in font_bytes.items():
                path=Path(td)/(aliases[k]+'.ttf');_private_font(data,aliases[k],path)
                require(a['FcConfigAppFontAddFile'](config,os.fsencode(path)),'Cannot load declared font')
            require(a['FcConfigBuildFonts'](config),'Private font set could not be built')
            fontmap=a['pango_cairo_font_map_new']();require(fontmap,'Cannot create rich font map')
            a['pango_fc_font_map_set_config'](fontmap,config)
            context=a['pango_font_map_create_context'](fontmap);a['pango_cairo_context_set_resolution'](context,72.0);layout=a['pango_layout_new'](context)
            direction=rich.get('direction','auto')
            a['pango_context_set_base_dir'](context,1 if direction=='rtl' else 0)
            a['pango_layout_set_auto_dir'](layout,int(direction=='auto'))
            a['pango_layout_set_width'](layout,cw*SCALE);a['pango_layout_set_wrap'](layout,{'word':0,'char':1,'word_char':2}[rich.get('wrap','word_char')])
            a['pango_layout_set_alignment'](layout,{'left':0,'center':1,'right':2}[layer.get('align','left')])
            a['pango_layout_set_justify'](layout,int(rich.get('justify',False)));a['pango_layout_set_indent'](layout,rich.get('indent',0)*SCALE)
            a['pango_layout_set_spacing'](layout,rich.get('spacing',0)*SCALE)
            markup=[]
            for r in rich['runs']:
                c=color(r.get('color',layer['color']))
                attrs={'font_family':aliases[r.get('font',layer['font'])],'size':str(r.get('size',layer['font_size'])*SCALE),
                       'foreground':'#'+bytes(c[:3]).hex(),'alpha':str(round(c[3]*65535/255)),'fallback':'false'}
                if r.get('italic'):attrs['style']='italic'
                if r.get('underline'):attrs['underline']='single'
                if r.get('strike'):attrs['strikethrough']='true'
                for k,target in [('rise','rise'),('tracking','letter_spacing')]:
                    if k in r:attrs[target]=str(round(r[k]*SCALE))
                if 'language' in r:attrs['lang']=r['language']
                if 'features' in r:attrs['font_features']=r['features']
                markup.append('<span '+' '.join(k+'='+quoteattr(v) for k,v in attrs.items())+'>'+escape(r['text'])+'</span>')
            payload=''.join(markup).encode('utf-8');a['pango_layout_set_markup'](layout,payload,len(payload))
            require(a['pango_layout_get_text'](layout)==layer['text'].encode('utf-8'),'Shaper changed protected wording')
            require(a['pango_layout_get_unknown_glyphs_count'](layout)==0,'Rich text contains glyphs missing from declared font')
            # Measure actual shaped advances before choosing the authored
            # justification or its explicitly allowed ragged alternative.
            policy=None
            if 'justify_limit' in rich:
                def measures(justified):
                    a['pango_layout_set_justify'](layout,int(justified))
                    it=a['pango_layout_get_iter'](layout);values={}
                    try:
                        while True:
                            line=a['pango_layout_iter_get_line_readonly'](it)
                            info=C.cast(line,C.POINTER(Line)).contents;logical=Rect()
                            a['pango_layout_iter_get_line_extents'](it,None,C.byref(logical))
                            values[(info.start_index,info.length)]=logical.width/SCALE
                            if not a['pango_layout_iter_next_line'](it):break
                    finally:a['pango_layout_iter_free'](it)
                    return values
                natural=measures(False);expanded=measures(True)
                require(set(natural)==set(expanded),'Justification changed shaped line boundaries')
                peak=max((max(0.,expanded[k]-v)/max(v,1.) for k,v in natural.items()),default=0.)
                accepted=peak<=rich['justify_limit']
                a['pango_layout_set_justify'](layout,int(accepted))
                policy={'mode':'justified' if accepted else 'ragged','maximum_measured_expansion':peak,'limit':rich['justify_limit']}
            iterator=a['pango_layout_get_iter'](layout);lines=[];raw=layer['text'].encode()
            while True:
                line=a['pango_layout_iter_get_line_readonly'](iterator);info=C.cast(line,C.POINTER(Line)).contents
                ink,logical,local=Rect(),Rect(),Rect()
                a['pango_layout_iter_get_line_extents'](iterator,C.byref(ink),C.byref(logical))
                a['pango_layout_line_get_extents'](line,C.byref(local),None)
                baseline=a['pango_layout_iter_get_baseline'](iterator)/SCALE
                bounds=[ink.x/SCALE,ink.y/SCALE,(ink.x+ink.width)/SCALE,(ink.y+ink.height)/SCALE]
                top=min(logical.y/SCALE,bounds[1]);bottom=max((logical.y+logical.height)/SCALE,bounds[3])
                lines.append({'line':line,'start':info.start_index,'end':info.start_index+info.length,'origin_x':(ink.x-local.x)/SCALE,
                              'baseline':baseline,'top':top,'bottom':bottom,'ink':bounds})
                require(len(lines)<=1024,'Rich line budget exceeded')
                if not a['pango_layout_iter_next_line'](iterator):break
            # Partition only at actual shaped line boundaries. A paragraph may
            # cross columns only when the configured widow/orphan floors hold.
            import bisect
            newlines=[i for i,c in enumerate(raw) if c==10]
            ids=[bisect.bisect_left(newlines,l['start']) for l in lines]
            from collections import Counter
            totals=Counter(ids);before=Counter();starts=[];ends=[]
            for v in ids:
                starts.append(before[v]);before[v]+=1;ends.append(totals[v]-before[v])
            n=len(lines);dp={(0,0):(0.,0.,[])}
            # Bound the quadratic partition search, including long captions.
            require(cols*n*n<=4_000_000,'Rich editorial partition work budget exceeded')
            for col in range(cols):
                for start in range(n):
                    prev=dp.get((col,start))
                    if prev is None:continue
                    bottom=lines[start]['top']
                    for end in range(start+1,n+1):
                        bottom=max(bottom,lines[end-1]['bottom']);span=bottom-lines[start]['top']
                        if span>h+1e-6:break
                        if end<n and ids[end-1]==ids[end]:
                            left=starts[end-1]+1-(starts[start] if ids[start]==ids[end] else 0)
                            right=ends[end-1]
                            if left<rich.get('orphan',2) or right<rich.get('widow',2):continue
                        cost=(max(prev[0],span),prev[1]+span*span,prev[2]+[(start,end)])
                        key=(col+1,end)
                        if key not in dp or cost[:2]<dp[key][:2]:dp[key]=cost
            candidates=[dp[k] for k in dp if k[1]==n and k[0]<=cols]
            require(candidates,'Rich text overflows columns or widow/orphan constraints')
            groups=min(candidates,key=lambda v:v[:2])[2]
            surface=cairo.ImageSurface(cairo.FORMAT_ARGB32,w,h);cr=cairo.Context(surface)
            address=int(cairo.ffi.cast('uintptr_t',cr._pointer))
            for col,(start,end) in enumerate(groups):
                offset=-lines[start]['top'];ox=(col if rich.get('column_order','ltr')=='ltr' else cols-1-col)*(cw+gap)
                for l in lines[start:end]:
                    u,v,r,b=l['ink'];bounds=[ox+u,v+offset,ox+r,b+offset]
                    require(bounds[0]>=ox-1e-5 and bounds[2]<=ox+cw+1e-5 and bounds[1]>=-1e-5 and bounds[3]<=h+1e-5,'Rich ink escapes its column')
                    cr.move_to(ox+l['origin_x'],l['baseline']+offset)
                    a['pango_cairo_show_layout_line'](address,l['line'])
                    proof.append({'start_byte':l['start'],'end_byte':l['end'],'column':col,'ink_bounds':[round(q+(x if i%2==0 else y),3) for i,q in enumerate(bounds)]})
            out=io.BytesIO();surface.write_to_png(out);out.seek(0)
            with Image.open(out) as im:tile=im.convert('RGBA')
            require(tile.getchannel('A').getbbox() is not None,'Rich text has no visible ink')
            return tile,(x,y),{'text':layer['text'],'font':layer['font'],'font_sha256':hashes[layer['font']],
                   'font_resources':hashes,'rich_runs':rich['runs'],'ink_bounds':[r['ink_bounds'] for r in proof if r['ink_bounds'][2]>r['ink_bounds'][0] and r['ink_bounds'][3]>r['ink_bounds'][1]],
                   'rich_layout':{'columns':len(groups),'lines':proof,'pango':a['pango_version_string']().decode(),**({'spacing_policy':policy} if policy else {}),**({'column_order':rich['column_order']} if 'column_order' in rich else {})}}
        finally:
            if iterator:a['pango_layout_iter_free'](iterator)
            for obj in (layout,context,fontmap):
                if obj:a['g_object_unref'](obj)
            if config:a['FcConfigDestroy'](config)
