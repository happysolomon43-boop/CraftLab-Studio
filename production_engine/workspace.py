"""Independent studio workspaces: no shared mutable files or hard links."""
from pathlib import Path
from contextlib import contextmanager
import os, shutil, tempfile
from reference_engine.common import ROOT, identifier, write, digest, read

@contextmanager
def reservation(path):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    try: path.mkdir()
    except FileExistsError: raise ValueError(f'Resource reserved: {path}; inspect owner before removing a stale reservation')
    try:
        write(path/'owner.json',{'pid':os.getpid()}); yield
    finally: shutil.rmtree(path)


def create(destination, projects=(), root=ROOT):
    """Copy a complete runtime, optionally selected existing projects, without sharing inode data.

    Secrets, generated renders, caches and unrelated projects are excluded. Explicitly selected
    projects are copied in full (including approvals, which must be revalidated).
    """
    root=Path(root).resolve(); dest=Path(destination).expanduser().resolve()
    if dest==root or dest.is_relative_to(root) or root.is_relative_to(dest):
        raise ValueError('Workspace must be outside the source studio tree')
    names=[identifier(n) for n in projects]
    if len(set(names))!=len(names): raise ValueError('Duplicate project')
    if not (root/'production_studio.py').is_file(): raise ValueError('Missing studio runtime')
    for n in names:
        p=root/'bounce/clips'/n
        if not p.is_dir() or (p/'.production_lock').exists(): raise ValueError(f'Project missing or active: {n}')
    for n in names:
        meta=root/'bounce/clips'/n/'production.json'
        if meta.is_file():
            doc=read(meta)
            if doc.get('mode')=='hybrid' and doc.get('visual_project') not in names:raise ValueError('Include hybrid visual project explicitly: '+str(doc.get('visual_project')))
    dest.parent.mkdir(parents=True,exist_ok=True)
    def ignore(folder, entries):
        rel=Path(folder).relative_to(root)
        omit={n for n in entries if n in ('__pycache__','.git','.pytest_cache','keys.env','.production_lock') or n.endswith(('.pyc','.tmp')) or n=='.env' or n.startswith('.env.') and not n.endswith('.example') or n.startswith('.initialize_')}
        if rel==Path('bounce/clips'): omit.update(n for n in entries if n not in names and n!='.keep')
        if rel==Path('bounce'): omit.add('out')
        if rel==Path('.'): omit.update(('visual_work','workspace.json','coordination_artifacts'))
        return omit
    with reservation(dest.parent/('.'+dest.name+'.workspace_lock')):
        if dest.exists(): raise ValueError('Destination exists')
        with tempfile.TemporaryDirectory(prefix='.studio_',dir=dest.parent) as temp:
            stage=Path(temp)/'runtime'
            def scan():
                result={}
                for folder,dirs,files in os.walk(root):
                    omitted=ignore(folder,dirs+files);dirs[:]=[n for n in dirs if n not in omitted]
                    for n in dirs+[n for n in files if n not in omitted]:
                        p=Path(folder)/n
                        if p.is_symlink():raise ValueError('Symlink in workspace input: '+str(p))
                        if p.is_file():result[str(p.relative_to(root))]=digest(p)
                return result
            before=scan()
            # Compare the selected source bytes with the snapshot before publication. No hard links.
            shutil.copytree(root,stage,ignore=ignore,symlinks=False)
            copied={}
            for p in stage.rglob('*'):
                if p.is_file():
                    source=root/p.relative_to(stage)
                    if source.is_symlink() or digest(p)!=digest(source): raise ValueError(f'Source changed during workspace creation: {source}')
                    copied[str(p.relative_to(stage))]=digest(p)
            if before!=copied or before!=scan():raise ValueError('Source tree changed during workspace creation')
            count=len(copied)
            for n in names:
                if (root/'bounce/clips'/n/'.production_lock').exists(): raise ValueError('Project became active during snapshot')
            write(stage/'workspace.json',{'schema':1,'copied_files':count,'projects':names,'secrets_copied':False})
            stage.rename(dest)
    return {'directory':str(dest),'files':count,'projects':names,'command':str(dest/'production_studio.py')}
