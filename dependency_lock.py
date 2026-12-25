"""Record or verify the resolved dependency environment; ranges remain flexible.

Use a clean virtual environment. Locks include installed transitive packages and
Python/platform information. They do not claim to lock system binaries or wheels.
"""
import argparse
import importlib.metadata as metadata
import json
import platform
import re
import subprocess
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parent


def snapshot():
    found={}
    for d in metadata.distributions():
        name=d.metadata.get('Name')
        if not name:continue
        key=re.sub(r'[-_.]+','-',name).lower()
        if key in ('pip','setuptools','wheel'):continue
        if key in found and found[key]!=d.version:raise ValueError('Multiple installed versions: '+key)
        found[key]=d.version
    return {'python':platform.python_version(),'implementation':platform.python_implementation(),'system':platform.system(),'machine':platform.machine(),'packages':dict(sorted(found.items()))}


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('action',choices=('record','verify','install'));ap.add_argument('path');a=ap.parse_args();p=Path(a.path).resolve()
    if a.action=='record':
        subprocess.run([sys.executable,'-m','pip','check'],check=True)
        if p.exists() or p.with_suffix('.txt').exists():raise ValueError('Choose a new lock filename ending in .json')
        if p.suffix!='.json':raise ValueError('Lock filename must end in .json')
        doc=snapshot();p.write_text(json.dumps(doc,indent=2)+'\n',encoding='utf8');p.with_suffix('.txt').write_text(''.join(f'{k}=={v}\n' for k,v in doc['packages'].items()),encoding='utf8');print(p)
    else:
        doc=json.loads(p.read_text(encoding='utf8'));actual=snapshot()
        if any(doc[k]!=actual[k] for k in ('python','implementation','system','machine')):raise ValueError('Lock belongs to another Python/platform environment; resolve fresh compatible ranges')
        if a.action=='install':
            expected=''.join(f'{k}=={v}\n' for k,v in sorted(doc['packages'].items()))
            if p.with_suffix('.txt').read_text(encoding='utf8')!=expected:raise ValueError('Lock text does not match manifest')
            if any(not re.fullmatch(r'[a-z0-9][a-z0-9-]*',k) or not re.fullmatch(r'[A-Za-z0-9.!+_-]+',v) for k,v in doc['packages'].items()):raise ValueError('Invalid locked package')
            subprocess.run([sys.executable,'-m','pip','install','-r',str(ROOT/'requirements.txt'),'-c',str(p.with_suffix('.txt')),'-r',str(p.with_suffix('.txt'))],check=True)
        subprocess.run([sys.executable,'-m','pip','check'],check=True)
        if snapshot()!=doc:raise ValueError('Environment does not match lock; use a clean virtual environment')
        print('Resolved environment matches lock')

if __name__=='__main__':main()
