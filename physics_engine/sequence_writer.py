"""Transactional publication for generated native simulation mesh sequences."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
from reference_engine.common import write
from .mesh_cache import validate_frame,MAX_BYTES
from .metric import fps_value


def publish(doc, output, generator, solver, limits):
    out=Path(output).resolve();out.parent.mkdir(parents=True,exist_ok=True)
    if out.exists():raise ValueError('Choose unused simulation output directory')
    from production_engine.workspace import reservation
    with reservation(out.parent/('.'+out.name+'.lock')):
        if out.exists():raise ValueError('Choose unused simulation output directory')
        stage=Path(tempfile.mkdtemp(prefix='.simulation-',dir=out.parent));records=[];total=0
        try:
            for i,(frame,stats) in enumerate(generator(doc),1):
                if i>3600:raise ValueError('Simulation frame budget exceeded')
                validate_frame(frame);data=json.dumps(frame,separators=(',',':'),allow_nan=False).encode();total+=len(data)
                if total>MAX_BYTES:raise ValueError('Simulation exceeds cache budget')
                name=f'{i:06d}.json';(stage/name).write_bytes(data);records.append({'file':name,'sha256':hashlib.sha256(data).hexdigest()})
            if not records or len(records)!=doc.get('frames',60):raise ValueError('Simulation frame sequence incomplete')
            evidence={'solver':solver,'recipe_sha256':hashlib.sha256(json.dumps(doc,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest(),**stats,'requires_review':True,'limits':limits}
            result={'schema':'evaluated-mesh-sequence/v1','fps':fps_value(doc.get('fps',30)),'frames':records,'source_evidence':evidence};write(stage/'sequence.json',result);os.rename(stage,out)
        finally:
            if stage.exists():shutil.rmtree(stage)
    return result
