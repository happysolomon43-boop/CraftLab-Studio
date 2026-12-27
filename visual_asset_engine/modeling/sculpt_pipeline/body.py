"""Sculpt the actual native R6 body mesh before wardrobe construction.

This preserves the six rigid part pivots and interpolates vertex UVs. It does not replace
Starter rig geometry, generate continuous skinned anatomy or auto-fit costumes.
Coordinates are native part-local X right, Y up, Z depth (not Blender Z up).
"""
import copy
import numpy as np
from visual_asset_engine.modeling.sculpt_pipeline.foundation import evaluate, normals, need, fields, subdivide
from studio_core.types import token
from character_engine.geometry import PARTS


def apply(data, spec):
    fields(spec,('base_sha256','parts'))
    need(isinstance(spec['parts'],dict) and bool(spec['parts']) and set(spec['parts'])<=set(PARTS)-{'Head'},'Body sculpt supports native torso and limbs; use HeadFit for the head')
    out=copy.deepcopy(data);receipts={}
    for name,edit in spec['parts'].items():
        fields(edit,('regions','operations'));part=out['parts'][name]
        base={'vertices':part['verts'],'faces':part['faces'],'uvs':part['uvs']}
        result=evaluate({'schema':'studio-foundation-edit/v1','base':base,'attributes':{'regions':edit['regions']},'operations':edit['operations']})
        g=result['geometry']
        # R6 has split UV/normal seams. Coincident original vertices must
        # stay coincident; never permit an edit to tear an existing seam.
        unedited=base
        for op in edit['operations']:
            if op['tool']=='subdivide':unedited,_=subdivide(unedited,{})
        need(g['faces']==unedited['faces'],'Unexpected R6 sculpt topology')
        seams={}
        for i,v in enumerate(unedited['vertices']):seams.setdefault(tuple(round(float(x),8) for x in v),[]).append(i)
        for indices in seams.values():
            q=np.asarray([g['vertices'][i] for i in indices]);need(np.max(np.linalg.norm(q-q[0],axis=1))<=1e-6,'Body sculpt split a native seam; use consistent selections or topology preparation')
        part.update(verts=g['vertices'],uvs=g['uvs'],normals=normals(np.asarray(g['vertices'],float),g['faces']).tolist())
        receipts[name]=result['evidence']
    out['root_height']=-min(p['center'][1]+min(v[1] for v in p['verts']) for p in out['parts'].values())
    out['body_sculpt_evidence']={'schema':'studio-r6-body-sculpt/v1','base_sha256':spec['base_sha256'],'recipe_sha256':token(spec),'parts':receipts,'pose_and_costume_review_required':True}
    return out
