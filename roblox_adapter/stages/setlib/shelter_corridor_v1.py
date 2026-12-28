# Generated declarative set; edit the companion JSON to adjust geometry.
import json
from pathlib import Path
import sets as S
import proplib

def build(rng, lk):
    recipe=json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))
    for i,o in enumerate(recipe["reference_geometry"]):
        name="refset_"+str(i)
        k=o["kind"]
        if k=="box":
            material=S.mat(o.get("material_name",name),o["color"],o.get("roughness",.65))
            ob=S.box(name,tuple(o["pos"]),tuple(o["size"]),material,o.get("yaw",0),bevel=o.get("bevel",.04))
            if "cutaway" in o: S.cutaway([ob],tuple(o["cutaway"]["point"]),tuple(o["cutaway"]["normal"]))
        elif k=="plane":
            S.plane(name,*o["bounds"],o.get("z",0),S.mat(o.get("material_name",name),o["color"],o.get("roughness",.8)))
        elif k=="point":
            S.point(tuple(o["pos"]),o["color"],o.get("energy",300),o.get("radius",.5))
        else:
            import math
            root=proplib.build(o["prop"]);root.location=tuple(o["pos"]);root.scale=(o.get("scale",1),)*3;root.rotation_euler=(0,0,math.radians(o.get("yaw",0)))
