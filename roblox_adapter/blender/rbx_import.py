"""Blender side: build a posable R6 avatar from assets/avatars/<name>/avatar.json.

Roblox space (x right, y up, -z forward, studs) -> Blender (x, -z, y). 1 stud = 1 unit.
The avatar faces Blender +Y.

Returned rig: dict with 'root' (empty at the feet) and 'joints' {part name: empty}.
Rotate a joint empty to pose that limb (R6 parts are rigid, exactly like in Roblox).
"""
import json
import os

import bpy
from mathutils import Vector


def conv(p):
    return Vector((p[0], -p[2], p[1]))


def lin(c):
    """sRGB 0..1 -> linear, for colours typed in as hex."""
    return tuple(((v + 0.055) / 1.055) ** 2.4 if v > 0.04045 else v / 12.92 for v in c[:3])


def _image(path):
    img = bpy.data.images.load(path, check_existing=True)
    return img


def _principled(name, roughness=0.6):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Roughness"].default_value = roughness
    return mat, nt, bsdf


def _tex_node(nt, path, interpolation="Linear"):
    node = nt.nodes.new("ShaderNodeTexImage")
    node.image = _image(path)
    node.interpolation = interpolation
    node.extension = "EXTEND"
    return node


def body_material(name, tex_path, pbr=None):
    mat, nt, bsdf = _principled(name, 0.62)
    tex = _tex_node(nt, tex_path)
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    if pbr:
        def linear_image(path):
            node=nt.nodes.new('ShaderNodeTexImage');node.image=bpy.data.images.load(path,check_existing=False);node.image.colorspace_settings.name='Non-Color';node.extension='EXTEND';return node
        nt.links.new(linear_image(pbr['roughness']).outputs['Color'],bsdf.inputs['Roughness'])
        n=nt.nodes.new('ShaderNodeNormalMap');n.inputs['Strength'].default_value=pbr['strength'];nt.links.new(linear_image(pbr['normal']).outputs['Color'],n.inputs['Color']);nt.links.new(n.outputs['Normal'],bsdf.inputs['Normal'])
    return mat


def head_material(name, face_path, color, layered=False):
    """Skin colour with the face decal alpha-blended on top (how Roblox draws faces)."""
    mat, nt, bsdf = _principled(name, 0.62)
    color = lin(color)
    tex = _tex_node(nt, face_path, "Cubic")
    tex.extension = "CLIP"
    mix = nt.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    # Mix node (RGBA mode): inputs 0=Factor, 6=A colour, 7=B colour; outputs 2=colour result
    mix.inputs[6].default_value = (color[0], color[1], color[2], 1)
    nt.links.new(tex.outputs["Alpha"], mix.inputs[0])
    nt.links.new(tex.outputs["Color"], mix.inputs[7])
    if layered:
        tex.name='P2_Eyes';mouth=_tex_node(nt,face_path,'Cubic');mouth.name='P2_Mouth';mouth.extension='CLIP'
        mix2=nt.nodes.new('ShaderNodeMix');mix2.data_type='RGBA';nt.links.new(mix.outputs[2],mix2.inputs[6]);nt.links.new(mouth.outputs['Alpha'],mix2.inputs[0]);nt.links.new(mouth.outputs['Color'],mix2.inputs[7]);nt.links.new(mix2.outputs[2],bsdf.inputs['Base Color'])
    else:
        nt.links.new(mix.outputs[2], bsdf.inputs["Base Color"])
    return mat


def accessory_material(name, tex_path, tint):
    mat, nt, bsdf = _principled(name, 0.7)
    tint = lin(tint)
    if tex_path:
        tex = _tex_node(nt, tex_path)
        if tuple(round(t, 3) for t in tint) != (1, 1, 1):
            mul = nt.nodes.new("ShaderNodeMix")
            mul.data_type = "RGBA"
            mul.blend_type = "MULTIPLY"
            mul.inputs[0].default_value = 1
            mul.inputs[7].default_value = (tint[0], tint[1], tint[2], 1)
            nt.links.new(tex.outputs["Color"], mul.inputs[6])
            nt.links.new(mul.outputs[2], bsdf.inputs["Base Color"])
        else:
            nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    else:
        bsdf.inputs["Base Color"].default_value = (tint[0], tint[1], tint[2], 1)
    return mat


def make_mesh(name, g, material, collection):
    me = bpy.data.meshes.new(name)
    me.from_pydata([conv(v) for v in g["verts"]], [], g["faces"])
    uv = me.uv_layers.new(name="UVMap")
    uvs = g["uvs"]
    for loop in me.loops:
        u, v = uvs[loop.vertex_index]
        uv.data[loop.index].uv = (u, 1.0 - v)
    for p in me.polygons:
        p.use_smooth = True
    me.validate()
    me.update()
    if len(me.vertices) == len(g["normals"]):
        try:
            me.normals_split_custom_set_from_vertices([conv(n).normalized() for n in g["normals"]])
        except Exception as e:  # keep going with auto normals
            print("custom normals skipped for", name, e)
    me.materials.append(material)
    ob = bpy.data.objects.new(name, me)
    collection.objects.link(ob)
    return ob


def _empty(name, collection, size=0.3):
    e = bpy.data.objects.new(name, None)
    e.empty_display_size = size
    collection.objects.link(e)
    return e


def import_avatar(avatar_dir, name=None):
    with open(os.path.join(avatar_dir, "avatar.json"),encoding="utf-8") as f:
        data = json.load(f)
    name = name or data["name"]
    col = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(col)

    root = _empty(name + "_root", col, 1.0)          # at the feet
    parts, joints = {}, {}
    body_mats = {}
    pbr=data.get('body_pbr');pbr={**pbr,**{k:os.path.join(avatar_dir,pbr[k]) for k in ('normal','roughness')}} if pbr else None

    def body_mat_for(tex):
        if tex not in body_mats:          # R6: one atlas (body.png); R15: one texture per limb (limb_*.png)
            body_mats[tex] = body_material("%s_%s" % (name, tex[:-4]), os.path.join(avatar_dir, tex), pbr if tex=="body.png" else None)
        return body_mats[tex]

    # Torso first, then everything hanging off it
    order = sorted(data["parts"], key=lambda k: data["parts"][k]["parent"] is not None)
    for pname in order:
        p = data["parts"][pname]
        if p["texture"] == "body.png" or p["texture"].startswith("limb_"):
            mat = body_mat_for(p["texture"])
        else:
            mat = head_material(name + "_head", os.path.join(avatar_dir, p["texture"]), p["color"], layered=("face_design" in data))
        joint = _empty("%s_%s_joint" % (name, pname), col)
        ob = make_mesh("%s_%s" % (name, pname), p, mat, col)
        if p["parent"] is None:
            joint.parent = root
            joint.location = conv(p["center"]) + Vector((0, 0, data.get("root_height",3.0)))   # torso centre is 3 studs above the feet
            ob.parent = joint
        else:
            joint.parent = parts[p["parent"]]
            joint.location = conv(p["pivot"])
            ob.parent = joint
            ob.location = conv(p["center"]) - conv(p["pivot"])
        parts[pname], joints[pname] = ob, joint

    components = {}
    for a in data["accessories"]:
        tex = os.path.join(avatar_dir, a["texture"]) if a["texture"] else None
        mat = accessory_material("%s_acc_%s" % (name, a["id"]), tex, a["tint"])
        ob = make_mesh("%s_%s" % (name, a["name"]), a, mat, col)
        ob.parent = parts[a["part"]]
        components[str(a["id"])] = ob
        if a.get('category')=='clothing':
            bs=next(n for n in mat.node_tree.nodes if n.type=='BSDF_PRINCIPLED');bs.inputs['Roughness'].default_value=.76
            if bs.inputs.get('Sheen Weight'):bs.inputs['Sheen Weight'].default_value=.18
        if a.get('category')=='hair':
            bs=next(n for n in mat.node_tree.nodes if n.type=='BSDF_PRINCIPLED');bs.inputs['Roughness'].default_value=.48

    rig = dict(avatar_dir=avatar_dir, root=root, joints=joints, parts=parts, collection=col, height=data.get("height", 1.0),
                type=data.get("rig", "R6"), root_part=data.get("root_part", "Torso"), data=data, components=components)
    if 'face_design' in data:
        set_expression(rig,{'emotion':'neutral','strength':4,'gaze':0,'blink':0,'viseme':'rest'})
    return rig


def set_expression(rig,state):
    from character_engine.faces import paths
    nt=rig['parts']['Head'].material_slots[0].material.node_tree
    for node,rel in zip(('P2_Eyes','P2_Mouth'),paths(state,(rig['data'].get('atelier') or {}).get('portrait'))):
        p=os.path.join(rig['avatar_dir'],rel)
        if not os.path.isfile(p):raise RuntimeError('Missing managed facial asset: '+p)
        nt.nodes[node].image=_image(p)



def set_composed_expression(rig,image):
    """Apply a complete, independently composed facial texture to the native head."""
    nt=rig['parts']['Head'].material_slots[0].material.node_tree
    eye=nt.nodes.get('P2_Eyes')
    if eye is not None:
        # The composed image already includes the mouth; disable the old second decal.
        mouth=nt.nodes['P2_Mouth']
        for link in list(mouth.outputs['Alpha'].links):
            target=link.to_socket;nt.links.remove(link);target.default_value=0.0
        eye.image=image
    else:
        nodes=[n for n in nt.nodes if n.type=='TEX_IMAGE']
        if len(nodes)!=1:raise RuntimeError('Native face requires an unambiguous decal node')
        nodes[0].image=image
