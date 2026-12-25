"""Derive a new immutable carrier revision without changing a published asset."""
import copy,tempfile
from pathlib import Path
from .contracts import require,integer
from reference_engine.common import read,digest

def stream_revision(asset,revision):
    from physics_engine import assets
    from .publication import inspect,_recipe,_unpack,_build,ATTACHMENTS
    from .displays import attachment,state_at
    d,m=assets.get(asset);before=digest(d/'manifest.json')
    old=inspect(asset,True)['evidence'];source=read(d/'fabrication_recipe.json')
    spec=copy.deepcopy(source);rev=integer(revision,source['revision']+1,999999,'derived revision')
    spec['revision']=rev;spec['asset']=source['logical_id']+'_v'+str(rev)
    spec['derivation']={'asset':asset,'revision_sha256':before,'recipe_sha256':old['recipe_sha256'],'operation':'stream_equivalent'}
    require(not (assets.LIB/spec['asset']).exists(),'Derived asset already exists')
    changed={k for k,v in source.get('programs',{}).items() if v.get('delivery','atlas')=='atlas'}
    require(changed,'No prepared functional programs to migrate; manual displays remain authored states')
    for k in changed:spec['programs'][k]['delivery']='stream'
    _recipe(spec,True)
    blobs=_unpack(d/'fabrication_inputs.zip',old['resource_hashes'])
    with tempfile.TemporaryDirectory(prefix='studio-carrier-derivative-') as t:
        stage=Path(t);new=_build(spec,blobs,stage)
        for key in ('mesh_sha256','source_sha256','atlas_size','atlas_pixel_sha256','surfaces','tiles','mappings','face_surfaces','resource_hashes','resource_archive_sha256','assembly_contract','interaction_contract','mechanisms','mechanism_system','photographs'):
            require(old.get(key)==new.get(key),'Migration changed protected physical or resource field: '+key)
        comparisons={}
        for k,row in old['functional_tracks'].items():
            nxt=new['functional_tracks'][k]
            require((row['frames'],row['fps'])==(nxt['frames'],nxt['fps']),'Migration changed canonical clock')
            if k not in changed:
                require(row==nxt and old.get('streams',{}).get(k)==new.get('streams',{}).get(k),'Unchanged program differs')
                continue
            samples=[]
            for f in range(row['frames']):
                prev=old['displays'][k]['states'][state_at(row['keys'],f)]
                current=new['streams'][k]['states'][state_at(nxt['keys'],f)]
                require(prev['pixel_sha256']==current['pixel_sha256'],'Migration changed visual pixels at '+k+'/'+str(f))
                prior=old['artworks'][prev['artwork']]
                require([l for l in prior['layers'] if l['kind'] in ('text','image')]==current['layers'],'Migration changed protected content at '+k+'/'+str(f))
                samples.append(prev['pixel_sha256'])
            comparisons[k]={'frames':row['frames'],'fps':row['fps'],'pixel_sha256':samples}
        require(digest(d/'manifest.json')==before,'Original revision changed during migration')
        manifest=assets.register(stage/'fabrication_source.obj',spec['asset'],spec['license'],spec['source'],spec['author'],spec['category'],texture=stage/'texture.png',extras=[stage/n for n in ATTACHMENTS]+sorted(stage.glob('fabrication_display_*.png')),behavior=attachment(spec))
    after=inspect(spec['asset'],True)
    require(digest(d/'manifest.json')==before,'Original asset changed')
    return {'source_asset':asset,'source_revision':before,'asset':spec['asset'],'revision':after['revision'],'comparisons':comparisons,'manifest':manifest,'production_accepted':False,'scope':'Immutable carrier derivative; exact artwork equivalence, not native cinematic approval'}
