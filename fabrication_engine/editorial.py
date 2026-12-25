"""Measured paragraph composition with balanced columns and explicit overflow."""
import re
from .contracts import *

def render(layer,draw,font,source,bounds,kwargs,ink,stroke,stroke_fill,line_height):
    row=fields(layer['flow'],('columns',),('gutter','paragraph_spacing','first_line_indent','justify','widow_lines','orphan_lines'),'editorial flow')
    x,y,w,h=bounds;cols=integer(row['columns'],1,12,'column count')
    gap=integer(row.get('gutter',16 if cols>1 else 0),0,512,'column gutter')
    width=(w-gap*(cols-1))//cols;require(width>=8,'Columns have no usable measure')
    indent=integer(row.get('first_line_indent',0),0,width-1,'paragraph indent')
    spacing=integer(row.get('paragraph_spacing',0),0,512,'paragraph spacing')
    justify=row.get('justify',False);require(type(justify) is bool,'Justification must be boolean')
    # Preserve shaping for right-to-left and contextual scripts; the simple
    # word-gap justification method is deliberately limited to Latin text.
    require(not justify or (not kwargs and source.isascii()),'Gap justification supports simple Latin text; use shaped left/right alignment for other scripts')
    widow=integer(row.get('widow_lines',2),1,8,'widow lines');orphan=integer(row.get('orphan_lines',2),1,8,'orphan lines')
    require(layer.get('valign','top')=='top','Editorial columns begin at the top')
    def bbox(t):return font.getbbox(t,anchor='ls',stroke_width=stroke,**kwargs)
    paragraphs=[]
    for paragraph in source.split('\n'):
        if not paragraph.strip():paragraphs.append(['']);continue
        tokens=re.findall(r'\S+|[^\S\n]+',paragraph)
        lines=[];current=''
        for word in tokens:
            candidate=current+word;bb=bbox(candidate)
            measure=width-(indent if not lines else 0)
            if bb[2]-bb[0]>measure and current.strip() and word.strip():
                lines.append(current.rstrip());current=word
            else:current=candidate
        lines.append(current.rstrip())
        for i,t in enumerate(lines):
            bb=bbox(t);require(bb[2]-bb[0]<=width-(indent if i==0 else 0),'Editorial word exceeds column measure')
        paragraphs.append(lines)
    require(sum(map(len,paragraphs))<=512,'Editorial line budget exceeded')
    ascent,descent=font.getmetrics()
    # Conservative typographic line boxes, including the authored outline.
    step=max(line_height,ascent+descent+2*stroke)
    def arrange(limit):
        result=[[]];cursor=0
        for pi,lines in enumerate(paragraphs):
            idx=0
            if result[-1]:cursor+=spacing
            while idx<len(lines):
                fit=max(0,(limit-cursor)//step);remaining=len(lines)-idx
                take=min(remaining,fit)
                if take<remaining and (take<(orphan if idx==0 else widow) or remaining-take<widow):
                    take=min(take,remaining-widow)
                    if take<(orphan if idx==0 else widow):take=0
                if take<=0:
                    if not result[-1]:return None
                    result.append([]);cursor=0
                    if len(result)>cols:return None
                    continue
                for i in range(idx,idx+take):
                    result[-1].append((pi,i,len(lines),lines[i],cursor));cursor+=step
                idx+=take
                if idx<len(lines):
                    result.append([]);cursor=0
                    if len(result)>cols:return None
        return result
    require(arrange(h) is not None,'Editorial text overflows columns or violates widow/orphan constraints')
    # Choose the shortest feasible integer height; feasibility can be nonmonotonic
    # under widow/orphan constraints, so use discrete candidate line-box heights.
    limits={h}
    for n in range(1,min(512,h//step)+1):
        for k in range(min(len(paragraphs),h//max(1,spacing))+1 if spacing else 1):
            t=n*step+k*spacing
            if t<=h:limits.add(t)
    require(len(limits)<=16384,'Editorial column balancing budget exceeded')
    arranged=next(r for limit in sorted(limits) if (r:=arrange(limit)) is not None)
    boxes=[];layout=[]
    for col,lines in enumerate(arranged):
        for pi,i,n,t,dy in lines:
            if not t.strip():continue
            ox=x+col*(width+gap)+(indent if i==0 else 0);measure=width-(indent if i==0 else 0)
            a,b,c,d=bbox(t);baseline=y+dy+ascent+stroke
            if justify and i<n-1 and len(t.split())>1:
                words=t.split();metrics=[bbox(word) for word in words]
                advances=[font.getlength(word) for word in words]
                # Measure actual ink at the first and final word, not just advances.
                span=sum(advances[:-1])+metrics[-1][2]-metrics[0][0]
                extra=(measure-span)/(len(words)-1)
                require(extra>=0,'Justified line exceeds its column')
                pen=ox-metrics[0][0];line_boxes=[]
                for word,bb,advance in zip(words,metrics,advances):
                    draw.text((pen,baseline),word,font=font,anchor='ls',fill=ink,stroke_width=stroke,stroke_fill=stroke_fill)
                    line_boxes.append([pen+bb[0],baseline+bb[1],pen+bb[2],baseline+bb[3]]);pen+=advance+extra
                box=[min(v[0] for v in line_boxes),min(v[1] for v in line_boxes),max(v[2] for v in line_boxes),max(v[3] for v in line_boxes)]
            else:
                left=ox-a+{'left':0,'center':(measure-(c-a))/2,'right':measure-(c-a)}[layer.get('align','left')]
                draw.text((left,baseline),t,font=font,anchor='ls',fill=ink,stroke_width=stroke,stroke_fill=stroke_fill,**kwargs)
                box=[left+a,baseline+b,left+c,baseline+d]
            require(box[0]>=ox-1e-6 and box[2]<=ox+measure+1e-6 and box[1]>=y-1e-6 and box[3]<=y+h+1e-6,'Editorial ink escapes column')
            boxes.append([round(v,3) for v in box]);layout.append({'paragraph':pi,'line':i,'column':col,'ink_bounds':boxes[-1]})
    require(boxes,'Editorial text has no visible ink')
    return boxes,{'columns':cols,'used_columns':len(arranged),'lines':layout}
