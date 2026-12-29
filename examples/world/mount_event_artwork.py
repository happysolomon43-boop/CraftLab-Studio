"""Prepare a venue recipe with a published, outward-facing event graphic.
Run from the Studio root with the actual immutable asset name and a fresh output path.
This is a brick-grid venue, so it needs STUDIO_ADAPTERS="roblox_adapter"
"""
import argparse
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from reference_engine.common import read,write,digest,identifier
from physics_engine.assets import get
from production_engine import world_library


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('asset');p.add_argument('name');p.add_argument('output');a=p.parse_args();output=Path(a.output)
    if output.exists():raise ValueError('Choose a fresh recipe output path')
    d,m=get(a.asset);spec=read(Path(__file__).with_name('event_venue.json'));spec['name']=identifier(a.name)
    spec['assets']=[{'id':'event_identity','prop':a.asset,'revision':digest(d/'manifest.json'),'scale':1,'wall_mount':{'wall':'back','side':'right','center':20,'bottom':4,'surface':'print'},'required_capabilities':['mapped_graphic_surface','authored_typography']}]
    world_library.require_legacy_library('This stud-unit venue').recipes.recipe(spec);write(output,spec)


if __name__=='__main__':main()
