"""Named physical control regions and measured contact-to-response obligations.

Canonical responses are authored, then checked against actual evaluated contact
samples. No input is inferred from an actor's root or an attachment label.
"""
import math
from .contracts import *

def validate(spec,mappings=None):
    raw=spec.get('interaction')
    if raw is None:return None
    fields(raw,('controls','events'),label='functional interaction')
    controls=raw['controls'];events=raw['events']
    require(isinstance(controls,dict) and 1<=len(controls)<=64,'Invalid control count')
    for name,c in controls.items():
        identifier(name);fields(c,('mapping','region','tolerance'),label='surface control')
        require(isinstance(c['mapping'],str) and len(c['mapping'])<=128 and ':' in c['mapping'],'Control requires named component/surface mapping')
        u,v,w,h=vector(c['region'],4,0,1,'control UV region')
        require(w>0 and h>0 and u+w<=1 and v+h<=1,'Control UV region outside surface')
        number(c['tolerance'],.000001,1,'contact tolerance in world studs')
        if mappings is not None:
            require(c['mapping'] in mappings,'Control mapping missing from published geometry')
            require(mappings[c['mapping']]['surface'] in spec['surfaces'],'Unknown control surface')
    require(isinstance(events,list) and 1<=len(events)<=256,'Invalid interaction event count')
    ids=set();used=set()
    for e in events:
        fields(e,('id','control','actor','contact','frame','response_surface','response_event','delay'),label='contact response')
        key=identifier(e['id']);require(key not in ids,'Duplicate interaction event');ids.add(key)
        for k in ('actor','contact','response_surface','response_event'):identifier(e[k])
        require(e['control'] in controls,'Unknown event control')
        surface=e['response_surface'];require(surface in spec.get('programs',{}),'Response requires a canonical functional program')
        p=spec['programs'][surface];f=integer(e['frame'],0,p['frames']-1,'contact frame');delay=integer(e['delay'],0,p['frames']-1-f,'response delay')
        k=(surface,f+delay,e['response_event']);require(k not in used,'Multiple contacts claim the same functional event');used.add(k)
        require(sum(r['frame']==f+delay and r['event']==e['response_event'] for r in p['events'])==1,'Response event does not occur at the authored contact-relative frame')
    return raw

def closest(point,triangle):
    """Closest point on a nondegenerate triangle and barycentric coordinates."""
    p=vector(list(point),3,-1e6,1e6,'contact position')
    a,b,c=[vector(list(v),3,-1e6,1e6,'triangle vertex') for v in triangle]
    sub=lambda a,b:[x-y for x,y in zip(a,b)]
    dot=lambda a,b:sum(x*y for x,y in zip(a,b))
    ab,ac,ap=sub(b,a),sub(c,a),sub(p,a)
    aa,bb,cc=dot(ab,ab),dot(ab,ac),dot(ac,ac);den=aa*cc-bb*bb
    require(den>1e-20,'Degenerate control triangle')
    s=(cc*dot(ab,ap)-bb*dot(ac,ap))/den;t=(aa*dot(ac,ap)-bb*dot(ab,ap))/den
    candidates=[]
    if s>=0 and t>=0 and s+t<=1:candidates.append([1-s-t,s,t])
    for i,j in ((0,1),(1,2),(2,0)):
        v=[a,b,c];d=sub(v[j],v[i]);q=max(0.,min(1.,dot(sub(p,v[i]),d)/dot(d,d)));weights=[0.,0.,0.];weights[i]=1-q;weights[j]=q;candidates.append(weights)
    def position(weights):return [sum(w*v[k] for w,v in zip(weights,[a,b,c])) for k in range(3)]
    weights=min(candidates,key=lambda w:math.dist(position(w),p));pos=position(weights)
    return pos,weights,math.dist(pos,p)

def project(point,triangle,uv):
    pos,weights,error=closest(point,triangle)
    q=[sum(w*v[k] for w,v in zip(weights,uv)) for k in range(2)]
    return {'position':pos,'uv':q,'distance':error}

def local_uv(e,mesh,face,surface):
    x,y,w,h=e['tiles'][surface];aw,ah=e['atlas_size']
    return [[(mesh['uvs'][i][0]*aw-x-.5)/max(1,w-1),(mesh['uvs'][i][1]*ah-y-.5)/max(1,h-1)] for i in mesh['faces'][face]]

def check_hit(control,point,tri,uv):
    hit=project(point,tri,uv);u,v,w,h=control['region'];x,y=hit['uv']
    require(hit['distance']<=control['tolerance']+1e-7,'Evaluated contact misses physical control surface')
    require(u-1e-6<=x<=u+w+1e-6 and v-1e-6<=y<=v+h+1e-6,'Evaluated contact lands outside graphical control')
    return hit

def rows(bake,requested):
    from physics_engine import assets
    from reference_engine.common import read,digest
    result=[]
    for p in bake.get('props',[]):
        if 'display_timeline' not in p:continue
        d,m=assets.get(p['asset'])
        if 'fabrication_evidence.json' not in m['files']:continue
        e=read(d/'fabrication_evidence.json');raw=e.get('interaction_contract')
        if not raw:continue
        mesh=read(d/'mesh.json');first=p['display_timeline']['first_frame']
        for event in raw['events']:
            local=event['frame']-first
            if local in requested:
                result.append((p,event,raw['controls'][event['control']],e,mesh,local,digest(d/'manifest.json')))
    return result

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class ContactProvider(Protocol):
    """Generic world-space contact sampler protocol (decoupled from any rig backend)."""

    def sample_world_contact(self, event: dict[str, Any], local_frame: int) -> list[float]: ...


class AnchorContactProvider:
    """Resolve contact positions from world-space contact_anchors entries."""

    def __init__(self, anchors: list[dict[str, Any]]):
        self._anchors = list(anchors or ())

    def sample_world_contact(self, event: dict[str, Any], local_frame: int) -> list[float]:
        target_id = event.get('contact')
        matches = [
            a for a in self._anchors
            if isinstance(a, dict)
            and a.get('anchor_id') == target_id
            and a.get('frame') == local_frame
        ]
        require(len(matches) == 1, 'Missing or ambiguous world-space contact anchor')
        mat = matches[0].get('matrix_4x4')
        require(
            isinstance(mat, list) and len(mat) == 4 and all(isinstance(r, list) and len(r) == 4 for r in mat),
            'Contact anchor requires a 4x4 matrix_4x4',
        )
        return [number(mat[0][3], -1e6, 1e6, 'anchor x'), number(mat[1][3], -1e6, 1e6, 'anchor y'), number(mat[2][3], -1e6, 1e6, 'anchor z')]


class ReportContactProvider:
    """Resolve contact positions from a generic actor->contacts report dictionary."""

    def __init__(self, report: dict[str, Any]):
        self._report = report if isinstance(report, dict) else {}

    def sample_world_contact(self, event: dict[str, Any], local_frame: int) -> list[float]:
        return sample_contact(self._report, event, local_frame)


def _adapter_contact_key() -> str | None:
    try:
        from production_engine.inventory import ADAPTER_REGISTRY
        return ADAPTER_REGISTRY.get_hook('contact_payload_key')
    except Exception:
        return None


def _adapter_contact_validator():
    try:
        from production_engine.inventory import ADAPTER_REGISTRY
        return ADAPTER_REGISTRY.get_hook('validate_contact_report')
    except Exception:
        return None


def validate_contact_anchors(anchors: Any) -> list[dict[str, Any]]:
    require(isinstance(anchors, list), 'contact_anchors must be a list')
    validated = []
    for row in anchors:
        fields(row, ('anchor_id', 'matrix_4x4', 'frame', 'provider'), label='contact anchor')
        identifier(row['anchor_id'])
        text(row['provider'], 'contact anchor provider', 128)
        integer(row['frame'], 0, 1_000_000, 'contact anchor frame')
        mat = row['matrix_4x4']
        require(
            isinstance(mat, list) and len(mat) == 4 and all(isinstance(r, list) and len(r) == 4 for r in mat),
            'Contact anchor matrix_4x4 must be 4x4',
        )
        for r in mat:
            for v in r:
                number(v, -1e6, 1e6, 'matrix_4x4 entry')
        validated.append(row)
    return validated


def sample_contact(report, event, frame):
    if isinstance(report, ContactProvider):
        return report.sample_world_contact(event, frame)
    if isinstance(report, list):
        return AnchorContactProvider(report).sample_world_contact(event, frame)
    if isinstance(report, dict) and 'contact_anchors' in report:
        return AnchorContactProvider(report['contact_anchors']).sample_world_contact(event, frame)
    contacts = report.get(event['actor'], {}).get('contacts', [])
    matches = [x for x in contacts if x['id'] == event['contact']]
    require(len(matches) == 1, 'Missing measured actor contact for surface control')
    samples = [x for x in matches[0]['samples'] if x['frame'] == frame]
    require(len(samples) == 1 and abs(samples[0]['weight'] - 1) < 1e-6, 'Surface control requires a full-weight evaluated contact at its canonical frame')
    return samples[0]['position']


def renderer(bpy, scene, bake, loaded, contact_report, requested, *, contact_provider=None):
    """Read actual evaluated world geometry after the native contact solver."""
    provider = contact_provider if contact_provider is not None else contact_report
    result = []
    for p, event, control, e, mesh, local, revision in rows(bake, requested):
        require(p['name'] in loaded, 'Interactive carrier not loaded')
        root = loaded[p['name']][1]
        obs = [o for o in [root, *root.children_recursive] if o.type == 'MESH' and o.get('studio_fabrication_content_sha256') == e['content_sha256']]
        require(len(obs) == 1, 'Interactive carrier mesh missing or ambiguous')
        scene.frame_set(local + 1); bpy.context.view_layer.update()
        point = sample_contact(provider, event, local); ob = obs[0]
        require(not ob.hide_render and not root.hide_render, 'Interactive carrier hidden at contact')
        dg = bpy.context.evaluated_depsgraph_get(); ev = ob.evaluated_get(dg); me = ev.to_mesh()
        try:
            mapping = e['mappings'][control['mapping']]; faces = mapping['triangles']; surface = mapping['surface']
            require(len(me.polygons) == len(mesh['faces']), 'Interactive evaluated topology differs')
            hits = []
            for face in faces:
                poly = me.polygons[face]; require(list(poly.vertices) == mesh['faces'][face], 'Interactive triangle identity changed')
                tri = [list(ev.matrix_world @ me.vertices[i].co) for i in poly.vertices]
                uv = local_uv(e, mesh, face, surface); hit = project(point, tri, uv)
                hits.append((hit['distance'], face, tri, uv))
            _, face, tri, uv = min(hits, key=lambda r: (r[0], r[1]))
            hit = check_hit(control, point, tri, uv)
            result.append({'instance': p['name'], 'revision': revision, 'event': event['id'], 'frame': event['frame'], 'local_frame': local, 'face': face, 'triangle': tri, 'contact': point, 'hit': hit, 'response_frame': event['frame'] + event['delay'], 'response_event': event['response_event']})
        finally:
            ev.to_mesh_clear()
    return result


def verify_render(bake, report, *, contact_provider=None, contact_verifier=None):
    length = len(bake['frames']); requested = report.get('still_frames')
    if requested is None:
        requested = range(*report.get('rendered_frame_range', [0, length]))
    expected = rows(bake, set(requested)); actual = report.get('fabricated_interactions', [])
    require(len(expected) == len(actual), 'Missing or unexpected native surface interaction evidence')
    provider = contact_provider
    if expected:
        if provider is None:
            if 'contact_anchors' in report:
                anchors = validate_contact_anchors(report['contact_anchors'])
                provider = AnchorContactProvider(anchors)
            elif 'contact_anchors' in bake:
                anchors = validate_contact_anchors(bake['contact_anchors'])
                provider = AnchorContactProvider(anchors)
            elif 'contact_samples' in report:
                provider = ReportContactProvider(report['contact_samples'])
            else:
                adapter_key = _adapter_contact_key()
                require(bool(adapter_key and bake.get(adapter_key)), 'Interactive carrier requires world-space contact_anchors or an injected ContactProvider')
                verifier = contact_verifier or _adapter_contact_validator()
                if callable(verifier):
                    verifier(bake, report)
                provider = ReportContactProvider(report.get(adapter_key, {}))
        elif callable(contact_verifier):
            contact_verifier(bake, report)
    for args, r in zip(expected, actual):
        p, event, control, e, mesh, local, revision = args
        require(all(r.get(k) == v for k, v in {'instance': p['name'], 'revision': revision, 'event': event['id'], 'frame': event['frame'], 'local_frame': local, 'response_frame': event['frame'] + event['delay'], 'response_event': event['response_event']}.items()), 'Surface interaction identity or timing changed')
        point = sample_contact(provider, event, local); require(r['contact'] == point, 'Contact receipt differs from evaluated actor anchor')
        mapping = e['mappings'][control['mapping']]; face = r['face']
        require(type(face) is int and face in mapping['triangles'], 'Contact not on declared component')
        hit = check_hit(control, point, r['triangle'], local_uv(e, mesh, face, mapping['surface']))
        require(r['hit'] == hit, 'Contact geometry receipt differs')
