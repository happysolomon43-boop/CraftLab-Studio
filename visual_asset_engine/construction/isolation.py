"""Layer 3 of the P05 builder sandbox: OS isolation for the process that runs custom Python.

Layers 1 and 2 (sandbox.py) live inside the interpreter and cannot see Blender's C
code. This layer confines the whole worker with the kernel: a private network
namespace, a Landlock filesystem allow-list, and resource limits. The restrictions
are inherited across exec and by every child, and cannot be lifted from inside.

Run as a script it is the launcher:  isolation.py --policy <json> -- <argv...>
It applies the policy to itself and then execs argv. Any failure exits 126 before
argv runs, so a worker is never started half-confined.

Known limits: pathname unix sockets are not covered by either mechanism, and GPU
device nodes stay reachable so Cycles/EEVEE can render.
"""
import argparse
import ctypes
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

LAUNCH_FAILURE = 126
MIN_LANDLOCK_ABI = 3  # ABI 3 is the first that also controls truncate()

_NR_CREATE_RULESET, _NR_ADD_RULE, _NR_RESTRICT_SELF = 444, 445, 446  # same on x86_64 and arm64
_PR_SET_NO_NEW_PRIVS = 38
_RULE_PATH_BENEATH = 1

_EXECUTE, _WRITE_FILE, _READ_FILE, _READ_DIR = 1 << 0, 1 << 1, 1 << 2, 1 << 3
_REMOVE_DIR, _REMOVE_FILE, _MAKE_CHAR, _MAKE_DIR = 1 << 4, 1 << 5, 1 << 6, 1 << 7
_MAKE_REG, _MAKE_SOCK, _MAKE_FIFO, _MAKE_BLOCK = 1 << 8, 1 << 9, 1 << 10, 1 << 11
_MAKE_SYM, _REFER, _TRUNCATE, _IOCTL_DEV = 1 << 12, 1 << 13, 1 << 14, 1 << 15

_READ = _EXECUTE | _READ_FILE | _READ_DIR
_WRITE = (_WRITE_FILE | _READ_FILE | _READ_DIR | _REMOVE_DIR | _REMOVE_FILE | _MAKE_DIR | _MAKE_REG
          | _MAKE_SOCK | _MAKE_FIFO | _MAKE_SYM | _REFER | _TRUNCATE)
_DEVICE = _READ_FILE | _WRITE_FILE | _READ_DIR | _IOCTL_DEV
_FILE_ONLY = _EXECUTE | _WRITE_FILE | _READ_FILE | _TRUNCATE | _IOCTL_DEV

_SYSTEM_READ = (
    '/usr', '/lib', '/lib64', '/lib32', '/bin', '/sbin', '/proc', '/sys',
    '/etc/ld.so.cache', '/etc/ld.so.conf', '/etc/ld.so.conf.d', '/etc/fonts', '/etc/localtime',
    '/etc/passwd', '/etc/group', '/etc/nsswitch.conf', '/etc/mime.types', '/etc/alternatives',
    '/etc/glvnd', '/etc/vulkan', '/etc/OpenCL', '/var/cache/fontconfig', '/dev/urandom', '/dev/random',
)
_DEVICES = ('/dev/null', '/dev/zero', '/dev/shm', '/dev/dri', '/dev/kfd', '/dev/nvidia0', '/dev/nvidiactl',
            '/dev/nvidia-modeset', '/dev/nvidia-uvm', '/dev/nvidia-uvm-tools')
# Never readable through the studio root: credentials, other projects, history.
_PRIVATE_STUDIO_DIRS = frozenset({'.git', 'projects', 'wheelhouse'})


def _libc():
    return ctypes.CDLL(None, use_errno=True)


def landlock_abi():
    """Kernel Landlock ABI version, or 0 when unavailable."""
    if not sys.platform.startswith('linux'):
        return 0
    try:
        version = _libc().syscall(_NR_CREATE_RULESET, None, ctypes.c_size_t(0), ctypes.c_uint32(1))
    except (OSError, AttributeError):
        return 0
    return max(0, int(version))


def netns_available():
    unshare = shutil.which('unshare')
    if not unshare or not sys.platform.startswith('linux'):
        return False
    try:
        return subprocess.run([unshare, '-r', '-n', '--', 'true'], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def probe():
    """What this host can enforce. `enforced` gates running custom Python unauthorised."""
    abi = landlock_abi()
    netns = netns_available()
    reasons = []
    if abi < MIN_LANDLOCK_ABI:
        reasons.append(f'Landlock ABI {abi} is below {MIN_LANDLOCK_ABI} (needs Linux 6.2+ with Landlock enabled)')
    if not netns:
        reasons.append('unprivileged network namespaces (unshare -rn) are unavailable')
    return {
        'filesystem': 'landlock' if abi >= MIN_LANDLOCK_ABI else 'none',
        'landlock_abi': abi,
        'sandbox_net_isolation': 'netns' if netns else 'audit_hook_fallback',
        'enforced': not reasons,
        'reason': '; '.join(reasons) or None,
    }


def studio_read_paths(root):
    """Studio code and shipped assets, without credentials, settings or projects."""
    out = []
    for child in sorted(Path(root).iterdir()):
        if child.is_symlink():
            continue
        if child.is_dir():
            if child.name not in _PRIVATE_STUDIO_DIRS:
                out.append(str(child))
        elif child.suffix == '.py':
            out.append(str(child))
    return out


def runtime_read_paths(executable, root):
    """Everything Blender and its Python need to start, and nothing personal."""
    paths = list(_SYSTEM_READ)
    paths += [str(Path(executable).resolve().parent), sys.prefix, sys.base_prefix]
    paths += studio_read_paths(root)
    # Operator-controlled escape for unusual installs; scripts cannot set the parent's environment.
    paths += [p for p in os.environ.get('STUDIO_SANDBOX_READ_PATHS', '').split(os.pathsep) if p]
    return list(dict.fromkeys(paths))


def default_limits(timeout_s):
    gib = 1024 ** 3
    cpus = os.cpu_count() or 1
    return {
        'cpu_s': int(timeout_s) * cpus + 60,
        'fsize_bytes': 8 * gib,
        # Address space, not RSS: Blender and its GPU drivers reserve far more than they use.
        'as_bytes': 128 * gib,
        'nproc': 4096,
    }


def minimal_env(scratch):
    """The only environment a confined worker sees. HOME is scratch, so user config never loads."""
    env = {
        'PATH': '/usr/local/bin:/usr/bin:/bin', 'HOME': str(scratch), 'TMPDIR': str(scratch),
        'PYTHONDONTWRITEBYTECODE': '1', 'LANG': 'C.UTF-8',
    }
    for name in ('STUDIO_FABRICATION_PYTHON', 'CUDA_VISIBLE_DEVICES'):
        if os.environ.get(name):
            env[name] = os.environ[name]
    return env


def wrap(argv, *, read, write, limits, listing=(), net_namespace=True):
    """Return argv wrapped so it runs confined. argv[0] must be an absolute path."""
    if not argv or not os.path.isabs(argv[0]):
        raise ValueError('Confined commands need an absolute executable path')
    policy = json.dumps({'read': [str(p) for p in read], 'write': [str(p) for p in write],
                         'list': [str(p) for p in listing], 'limits': limits})
    prefix = [shutil.which('unshare'), '-r', '-n', '--'] if net_namespace else []
    return prefix + [sys.executable, '-I', str(Path(__file__).resolve()), '--policy', policy, '--', *map(str, argv)]


# ---------------------------------------------------------------- applied in the launcher

class _RulesetAttr(ctypes.Structure):
    _fields_ = [('handled_access_fs', ctypes.c_uint64), ('handled_access_net', ctypes.c_uint64),
                ('scoped', ctypes.c_uint64)]


class _PathBeneath(ctypes.Structure):
    _pack_ = 1
    _layout_ = 'ms'
    _fields_ = [('allowed_access', ctypes.c_uint64), ('parent_fd', ctypes.c_int32)]


def _handled_fs(abi):
    handled = (1 << 13) - 1
    if abi >= 2:
        handled |= _REFER
    if abi >= 3:
        handled |= _TRUNCATE
    if abi >= 5:
        handled |= _IOCTL_DEV
    return handled


def _checked(value, what):
    if value < 0:
        err = ctypes.get_errno()
        raise OSError(err, f'{what}: {os.strerror(err)}')
    return value


def _apply_limits(limits):
    import resource
    wanted = {'cpu_s': resource.RLIMIT_CPU, 'fsize_bytes': resource.RLIMIT_FSIZE,
              'as_bytes': resource.RLIMIT_AS, 'nproc': resource.RLIMIT_NPROC}
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    for key, which in wanted.items():
        if limits.get(key) is None:
            continue
        hard = resource.getrlimit(which)[1]
        value = int(limits[key]) if hard == resource.RLIM_INFINITY else min(int(limits[key]), hard)
        resource.setrlimit(which, (value, value))


def apply_policy(policy):
    """Irreversibly confine the calling (single-threaded) process."""
    abi = landlock_abi()
    if abi < MIN_LANDLOCK_ABI:
        raise OSError(f'Landlock ABI {abi} is below {MIN_LANDLOCK_ABI}')
    libc = _libc()
    handled = _handled_fs(abi)
    attr = _RulesetAttr(handled, 3 if abi >= 4 else 0, 3 if abi >= 6 else 0)  # no TCP bind/connect, no outside IPC
    size = 24 if abi >= 6 else 16 if abi >= 4 else 8
    ruleset = _checked(libc.syscall(_NR_CREATE_RULESET, ctypes.byref(attr), ctypes.c_size_t(size),
                                    ctypes.c_uint32(0)), 'landlock_create_ruleset')

    def allow(path, rights, required=False):
        try:
            fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
        except OSError:
            if required:
                raise
            return
        try:
            rights &= handled
            if not os.path.isdir(path):
                rights &= _FILE_ONLY
            rule = _PathBeneath(rights, fd)
            _checked(libc.syscall(_NR_ADD_RULE, ruleset, _RULE_PATH_BENEATH, ctypes.byref(rule),
                                  ctypes.c_uint32(0)), f'landlock_add_rule {path}')
        finally:
            os.close(fd)

    # Listing only: Python's importer must scan the studio root. File contents stay unreadable,
    # but names below a listed directory are visible.
    for path in policy.get('list', ()):
        allow(path, _READ_DIR)
    for path in policy['read']:
        allow(path, _READ)
    for path in _DEVICES:
        allow(path, _DEVICE)
    for path in policy['write']:
        allow(path, _WRITE, required=True)
    _apply_limits(policy.get('limits') or {})
    _checked(libc.prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0), 'prctl')
    _checked(libc.syscall(_NR_RESTRICT_SELF, ruleset, ctypes.c_uint32(0)), 'landlock_restrict_self')
    os.close(ruleset)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Run a command under the studio sandbox policy')
    parser.add_argument('--policy', required=True)
    parser.add_argument('command', nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ['--'] else args.command
    try:
        if not command:
            raise ValueError('no command')
        apply_policy(json.loads(args.policy))
        os.execv(command[0], command)
    except Exception as exc:  # fail closed, whatever went wrong
        print(f'studio sandbox refused to start the worker: {exc}', file=sys.stderr)
        return LAUNCH_FAILURE


if __name__ == '__main__':
    sys.exit(main())
