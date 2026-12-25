"""Shared Blender runtime contract and pinned in-tree application source."""
import hashlib
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MINIMUM = (5, 2, 0)
PINNED = (5, 2, 5)
SOURCE = ROOT / 'vendor/blender_source/blender-5.2.5.zip'
SOURCE_SHA256 = '0205bcafc6e53a3c5df0ef245f8241bd577c4d74e85186a7aa74dbda76295d65'


def require_version(version):
    v = tuple(version)
    if v < MINIMUM:
        raise ValueError(f'Blender {v} is unsupported; minimum is 5.2.0')
    return v


def executable_identity(executable):
    p = Path(executable).resolve(strict=True)
    proc = subprocess.run([str(p), '--version'], capture_output=True, text=True, timeout=30, check=True)
    match = re.search(r'^Blender\s+(\d+)\.(\d+)\.(\d+)', proc.stdout, re.M)
    if not match:
        raise ValueError('Could not identify Blender executable: '+str(p))
    return {'executable': str(p), 'version': list(require_version(map(int, match.groups())))}


def application_candidates():
    base = ROOT / 'vendor/blender_runtime'
    return [str(base / x) for x in ('blender','blender.exe','Blender.app/Contents/MacOS/Blender','bin/blender','bin/blender.exe')]


def source_info():
    with SOURCE.open('rb') as f:
        actual = hashlib.file_digest(f, 'sha256').hexdigest()
    if actual != SOURCE_SHA256:
        raise ValueError('Pinned Blender source archive changed')
    with zipfile.ZipFile(SOURCE) as z:
        header = z.read('blender-5.2.5/source/blender/blenkernel/BKE_blender_version.h').decode()
        if not re.search(r'^#define BLENDER_VERSION 502$', header, re.M) or not re.search(r'^#define BLENDER_VERSION_PATCH 5$', header, re.M):
            raise ValueError('Unexpected Blender source version')
        return {'source': str(SOURCE.relative_to(ROOT)), 'sha256': actual, 'version': list(PINNED), 'entries': len(z.infolist()), 'runtime_compiled': False}


def extract_source(destination):
    source_info()
    dest = Path(destination).resolve()
    if dest.exists():
        raise ValueError('Source extraction destination must not exist')
    import tempfile, os
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        stage = Path(temp) / 'source'; stage.mkdir()
        with zipfile.ZipFile(SOURCE) as z:
            for member in z.infolist():
                if not (stage / member.filename).resolve().is_relative_to(stage):
                    raise ValueError('Unsafe source archive path')
            z.extractall(stage)
        os.rename(stage, dest)
    return str(dest / 'blender-5.2.5')


def build_plan(workspace, destination=None):
    """Return a source build plan; no compiler or executable is run here.
    Host must provision Blender's platform build dependencies using upstream instructions.
    """
    source_info()
    w=Path(workspace).resolve();dest=Path(destination).resolve() if destination else ROOT/'vendor/blender_runtime'
    src=w/'source'/'blender-5.2.5';build=w/'build'
    if dest==w or dest.is_relative_to(w/'source') or dest.is_relative_to(build):raise ValueError('Build/install paths must be separate')
    return {'source_version':list(PINNED),'source_sha256':SOURCE_SHA256,'extract_to':str(w/'source'),'build_directory':str(build),'install_directory':str(dest),'commands':[['cmake','-S',str(src),'-B',str(build),'-DCMAKE_BUILD_TYPE=Release','-DWITH_INSTALL_PORTABLE=ON','-DWITH_PYTHON_INSTALL=ON','-DCMAKE_INSTALL_PREFIX='+str(dest)],['cmake','--build',str(build),'--config','Release'],['cmake','--install',str(build),'--config','Release','--prefix',str(dest)]],'prerequisites':'Provision platform compiler, CMake, and Blender 5.2.5 dependency libraries first. Upstream build dependencies are not bundled. Commands are a host build plan, not a verified build.'}


def install_distribution(directory):
    """Install a locally supplied complete Blender 5.2.5 distribution atomically.
    This host-only command executes --version, never downloads a binary.
    """
    import os, shutil, tempfile
    from production_engine.workspace import reservation
    src=Path(directory).resolve(strict=True);dest=ROOT/'vendor/blender_runtime'
    if not src.is_dir() or src==dest or dest.is_relative_to(src):raise ValueError('Supply an unpacked Blender application distribution')
    choices=('blender','blender.exe','Blender.app/Contents/MacOS/Blender','bin/blender','bin/blender.exe')
    found=[x for x in choices if (src/x).is_file()]
    if len(found)!=1:raise ValueError('Distribution must contain one recognized application binary')
    for p in src.rglob('*'):
        if p.is_symlink() and not p.resolve().is_relative_to(src):raise ValueError('Distribution contains external symbolic links')
    if tuple(executable_identity(src/found[0])['version'])!=PINNED:raise ValueError('Distribution must be the pinned 5.2.5 runtime')
    dest.parent.mkdir(parents=True,exist_ok=True)
    with reservation(dest.parent/'.blender_runtime.lock'):
        if dest.exists():raise ValueError('Blender runtime already exists; do not replace it silently')
        with tempfile.TemporaryDirectory(prefix='.blender-runtime-',dir=dest.parent) as t:
            stage=Path(t)/'app';shutil.copytree(src,stage,symlinks=True)
            identity=executable_identity(stage/found[0])
            if tuple(identity['version'])!=PINNED:raise ValueError('Staged distribution version changed')
            with (stage/found[0]).open('rb') as f:binary_sha=hashlib.file_digest(f,'sha256').hexdigest()
            from reference_engine.common import write
            write(stage/'studio_runtime_receipt.json',{'version':list(PINNED),'binary':found[0],'binary_sha256':binary_sha,'source':'local user-supplied distribution; official provenance not independently established'})
            os.rename(stage,dest)
    return {'version':list(PINNED),'executable':str(dest/found[0]),'binary_sha256':binary_sha}


def run_native(command, **kwargs):
    """Bound concurrent headless Blender processes across local Studio workspaces.

    The default is one worker; set STUDIO_NATIVE_WORKERS consistently on a host
    with sufficient memory to permit more. OS locks are released on exit, not
    by deleting reservation directories. The queue budget is separate from the
    individual operation's subprocess timeout.
    """
    import os
    import stat
    import tempfile
    import time
    from contextlib import ExitStack
    workers=int(os.environ.get('STUDIO_NATIVE_WORKERS','1'))
    wait=float(os.environ.get('STUDIO_NATIVE_WAIT_SECONDS','3600'))
    if not 1<=workers<=8 or not 0<wait<=86400:
        raise ValueError('Native worker limit must be 1..8 and queue wait 0..86400 seconds')
    uid=str(os.getuid()) if hasattr(os,'getuid') else hashlib.sha256(str(Path.home()).encode()).hexdigest()[:16]
    base=Path(tempfile.gettempdir())/('studio-native-workers-'+uid)
    base.mkdir(mode=0o700,exist_ok=True)
    if base.is_symlink() or not base.is_dir() or (hasattr(os,'getuid') and base.stat().st_uid!=os.getuid()):
        raise ValueError('Unsafe native worker lock directory')
    def claim(fd):
        if os.name=='nt':
            import msvcrt
            os.lseek(fd,0,os.SEEK_SET)
            try:msvcrt.locking(fd,msvcrt.LK_NBLCK,1)
            except OSError:return False
        else:
            import fcntl
            try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:return False
        return True
    deadline=time.monotonic()+wait
    with ExitStack() as stack:
        slots=[]
        for i in range(workers):
            path=base/f'worker-{i}.lock'
            if path.is_symlink():raise ValueError('Linked native worker lock refused')
            fd=os.open(path,os.O_RDWR|os.O_CREAT|getattr(os,'O_NOFOLLOW',0),0o600)
            stack.callback(os.close,fd)
            info=os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or (hasattr(os,'getuid') and info.st_uid!=os.getuid()):raise ValueError('Unsafe native worker lock file')
            if info.st_size==0:os.write(fd,b'\0')
            slots.append(fd)
        while True:
            for fd in slots:
                if claim(fd):
                    if os.name!='nt':
                        # The child holds the slot even if the Python launcher exits unexpectedly.
                        kwargs['pass_fds']=tuple(set(kwargs.get('pass_fds',()))|{fd})
                    import sys
                    env=dict(kwargs.get('env') or os.environ)
                    env.setdefault('STUDIO_FABRICATION_PYTHON',sys.executable)
                    kwargs['env']=env
                    return subprocess.run([str(x) for x in command],**kwargs)
            if time.monotonic()>=deadline:raise TimeoutError('Native worker queue timeout; no worker slot became available')
            time.sleep(min(.2,max(0,deadline-time.monotonic())))
