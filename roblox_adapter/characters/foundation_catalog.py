"""Discover installed, calibrated Starter foundations without choosing a style."""
from roblox_adapter.characters import starter_library as L
from reference_engine.common import digest


def catalog(library=None):
    from roblox_adapter.rigging import anatomy,starter_profile as P
    result=[]
    for rig in L.RIGS:
        row={'foundation':rig,'available':False,'reviewed_calibration':False,'private_only':True}
        try:
            source,meta=L.asset('rigs',rig,library);row.update(available=True,source_sha256=meta['sha256'],collection=meta['collection'])
            profile,hashes=P.get(rig,library);review,files=anatomy.get(rig,library)
            row.update(reviewed_calibration=True,bone_count=len(profile['probe']['bones']),visible_meshes=[n for n in profile['probe']['visible_meshes'] if n not in review.get('omit_meshes',[])],bounds=profile['probe']['bounds'],calibration_files=files,body_targets=review['body_targets'],attachments=review['attachments'],probe_runtime=profile['probe']['blender'])
        except (ValueError,FileNotFoundError,KeyError) as e:row['unavailable_reason']=str(e)
        result.append(row)
    return {'schema':'studio-foundation-catalog/v1','foundations':result,'selection':'Inspect actual geometry and compare source-appropriate foundations. No universal default.','native_edit_requires_exact_source_and_mesh_hash':True}
