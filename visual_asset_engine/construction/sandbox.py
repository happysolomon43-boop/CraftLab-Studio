"""Layers 1 and 2 of the P05 custom-builder sandbox (static AST check + restricted runtime).

This is defence in depth, NOT a security boundary: CPython cannot confine hostile
code in-process, and Blender C code bypasses Python audit hooks. Layer 3 (OS
isolation) is still required before the trusted-script authorization can be dropped.
"""
import ast
import builtins
import os
import sys
import sysconfig
import threading
import types
import weakref
from pathlib import Path, PurePath

MAX_BYTES = 1_048_576
MAX_NODES = 25_000

ALLOWED_IMPORTS = frozenset({
    'bpy', 'bmesh', 'mathutils', 'math', 'itertools', 'functools', 'collections',
    'dataclasses', 'typing', 'json', 'copy', 'numpy',
    'visual_asset_engine.modeling.construction_modelkit',
    'visual_asset_engine.modeling.construction_hostkit',
})
ALLOWED_SUBMODULES = frozenset({
    'numpy.linalg', 'numpy.random', 'numpy.fft', 'bpy.types', 'bpy.props',
    'collections.abc', 'mathutils.bvhtree', 'mathutils.kdtree', 'mathutils.noise',
    'mathutils.geometry', 'bmesh.ops', 'bmesh.types', 'bmesh.utils',
})
# An allowlist: namespaces such as text, console, image or extensions can run code,
# write files or reach the network.
ALLOWED_OPS = frozenset({
    'action', 'anim', 'armature', 'collection', 'constraint', 'curve', 'curves', 'geometry',
    'material', 'mesh', 'nla', 'node', 'object', 'pose', 'rigidbody', 'sculpt', 'surface',
    'transform', 'uv',
})
FORBIDDEN_OPERATOR_WORDS = ('bake', 'save', 'open', 'export', 'import')
DENIED_NAMES = frozenset({
    'os', 'sys', 'subprocess', 'socket', 'urllib', 'http', 'requests', 'shutil',
    'pathlib', 'ctypes', 'importlib', 'runpy', 'pickle', 'marshal', 'tempfile',
    'eval', 'exec', 'compile', '__import__', 'open', 'input', 'breakpoint',
    'globals', 'locals', 'vars',
})
DENIED_ATTRS = frozenset({
    # module traversal
    'os', 'sys', 'subprocess', 'socket', 'shutil', 'ctypes', 'ctypeslib', 'importlib',
    'runpy', 'pickle', 'marshal', 'tempfile', 'builtins', 'modules', 'f2py', 'window_managers',
    # Blender surfaces that run code, persist handlers or touch arbitrary paths
    'app', 'utils', 'texts', 'as_module', 'libraries', 'msgbus', 'driver_add',
    'expression', 'window_manager', 'filepath_raw', 'save', 'save_render', 'render_final',
    # file I/O that may not raise a Python audit event
    'load', 'loadtxt', 'genfromtxt', 'fromfile', 'tofile', 'memmap', 'open_memmap',
    'savez', 'savez_compressed', 'savetxt', 'write_text', 'write_bytes', 'unlink', 'rmdir',
    # frame / code introspection and string evaluation
    'f_back', 'f_globals', 'f_locals', 'f_builtins', 'gi_frame', 'gi_code', 'cr_frame',
    'cr_code', 'ag_frame', 'tb_frame', 'tb_next', 'mro', 'get_type_hints', 'ForwardRef',
    'make_dataclass', 'format_map',
})
ALLOWED_DUNDERS = frozenset({'__init__', '__name__', '__doc__'})


class SandboxViolation(ValueError):
    pass


def _fail(node, message):
    raise SandboxViolation(f'line {getattr(node, "lineno", "?")}: {message}')


def _check_attr(node, name):
    if name.startswith('__') and name not in ALLOWED_DUNDERS:
        _fail(node, f'dunder attribute {name!r} is blocked')
    if name in DENIED_ATTRS:
        _fail(node, f'attribute {name!r} is blocked')


def _operator_blocked(name):
    return name.startswith('_') or any(word in name for word in FORBIDDEN_OPERATOR_WORDS)


def validate_script_ast(source, max_nodes=MAX_NODES, max_bytes=MAX_BYTES):
    """Return the parsed module, or raise SandboxViolation."""
    if not isinstance(source, str):
        raise SandboxViolation('source must be UTF-8 text')
    try:
        size = len(source.encode('utf-8'))
    except UnicodeError as exc:
        raise SandboxViolation('source must be UTF-8 text') from exc
    if size > max_bytes:
        raise SandboxViolation(f'source exceeds {max_bytes} bytes')
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
        raise SandboxViolation(f'syntax error: {exc}') from exc

    parents = {}
    count = 0
    for node in ast.walk(tree):
        count += 1
        if count > max_nodes:
            raise SandboxViolation(f'source exceeds {max_nodes} AST nodes')
        for child in ast.iter_child_nodes(node):
            parents[child] = node

    # `bmesh.ops` and `bmesh.utils` are geometry modules, unlike their bpy namesakes.
    bmesh_names = {alias.asname or 'bmesh' for node in ast.walk(tree) if isinstance(node, ast.Import)
                   for alias in node.names if alias.name == 'bmesh'}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name not in ALLOWED_IMPORTS | ALLOWED_SUBMODULES:
                    _fail(node, f'import {alias.name!r} is not allowed')
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                _fail(node, 'relative imports are not allowed')
            module = node.module or ''
            for alias in node.names:
                full = f'{module}.{alias.name}'
                if alias.name == '*':
                    _fail(node, 'star imports are not allowed')
                if full not in ALLOWED_SUBMODULES:
                    _check_attr(node, alias.name)
                if module not in ALLOWED_IMPORTS | ALLOWED_SUBMODULES and full not in ALLOWED_IMPORTS:
                    _fail(node, f'import from {module!r} is not allowed')
                if module == 'bpy' and alias.name == 'ops':
                    _fail(node, 'access bpy.ops as bpy.ops.<namespace>.<operator>')
        elif isinstance(node, ast.Name):
            if node.id in DENIED_NAMES:
                _fail(node, f'name {node.id!r} is blocked')
            if node.id.startswith('__') and node.id not in ALLOWED_DUNDERS:
                _fail(node, f'dunder name {node.id!r} is blocked')
        elif isinstance(node, ast.Attribute):
            on_bmesh = isinstance(node.value, ast.Name) and node.value.id in bmesh_names
            if not (on_bmesh and node.attr in ('ops', 'utils')):
                _check_attr(node, node.attr)
            if node.attr.startswith('_') and not node.attr.startswith('__'):
                if not (isinstance(node.value, ast.Name) and node.value.id == 'self'):
                    _fail(node, f'private attribute {node.attr!r} is blocked')
            if node.attr == 'format' and not (
                isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
                and '._' not in node.value.value and '__' not in node.value.value
            ):
                _fail(node, 'str.format is only allowed on a constant template')
            if node.attr == 'ops' and not on_bmesh:
                namespace = parents.get(node)
                operator = parents.get(namespace)
                if not (isinstance(namespace, ast.Attribute) and isinstance(operator, ast.Attribute)):
                    _fail(node, 'bpy.ops cannot be aliased; call bpy.ops.<namespace>.<operator>')
                if namespace.attr not in ALLOWED_OPS:
                    _fail(node, f'bpy.ops.{namespace.attr} is blocked')
                if _operator_blocked(operator.attr):
                    _fail(node, f'bpy.ops.{namespace.attr}.{operator.attr} is blocked')
        elif isinstance(node, ast.MatchClass):
            for name in node.kwd_attrs:
                _check_attr(node, name)
                if name.startswith('_'):
                    _fail(node, 'private attribute pattern is blocked')
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in ('getattr', 'setattr', 'hasattr', 'delattr'):
                key = node.args[1] if len(node.args) > 1 else None
                if not (isinstance(key, ast.Constant) and isinstance(key.value, str)):
                    _fail(node, f'{node.func.id} needs a constant attribute name')
                _check_runtime_name(key.value)
    return tree


def _check_runtime_name(name):
    if not isinstance(name, str) or name in DENIED_ATTRS or name == 'ops' or (
        name.startswith('_') and name not in ALLOWED_DUNDERS
    ):
        raise SandboxViolation(f'attribute {name!r} is blocked')


# ---------------------------------------------------------------- runtime

# Held outside the proxies so a script cannot reach the wrapped objects through them.
_PROXIED = weakref.WeakKeyDictionary()


class _ModuleProxy:
    """Expose a module without letting a script walk into other modules."""
    __slots__ = ('__weakref__',)

    def __init__(self, module, name):
        _PROXIED[self] = (module, name)

    def __getattribute__(self, attr):
        if attr == '__class__':
            return type(self)
        module, name = _PROXIED[self]
        full = f'{name}.{attr}'
        if (attr.startswith('_') and attr not in ALLOWED_DUNDERS) or (
            attr in DENIED_ATTRS and full not in ALLOWED_SUBMODULES
        ):
            raise SandboxViolation(f'{full} is blocked')
        if full == 'bpy.ops':
            return _OpsProxy(module.ops, full)
        value = getattr(module, attr)
        if isinstance(value, types.ModuleType):
            if full not in ALLOWED_SUBMODULES and full not in ALLOWED_IMPORTS:
                raise SandboxViolation(f'module {full} is not allowed')
            return _ModuleProxy(value, full)
        return value

    def __setattr__(self, attr, value):
        raise SandboxViolation(f'{_PROXIED[self][1]} is read-only')


class _OpsProxy(_ModuleProxy):
    """`bpy.ops` and its namespaces, restricted to scene-editing operators."""
    __slots__ = ()

    def __getattribute__(self, attr):
        if attr == '__class__':
            return type(self)
        target, name = _PROXIED[self]
        if name == 'bpy.ops':
            if attr not in ALLOWED_OPS:
                raise SandboxViolation(f'bpy.ops.{attr} is blocked')
            return _OpsProxy(getattr(target, attr), f'{name}.{attr}')
        if _operator_blocked(attr):
            raise SandboxViolation(f'{name}.{attr} is blocked')
        return getattr(target, attr)


def _load_allowed(name):
    if name not in ALLOWED_IMPORTS and name not in ALLOWED_SUBMODULES:
        raise SandboxViolation(f'import {name!r} is not allowed')
    __import__(name)
    return _ModuleProxy(sys.modules[name], name)


def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level:
        raise SandboxViolation('relative imports are not allowed')
    if fromlist:
        if name in ALLOWED_IMPORTS or name in ALLOWED_SUBMODULES:
            return _load_allowed(name)
        return types.SimpleNamespace(**{item: _load_allowed(f'{name}.{item}') for item in fromlist})
    module = _load_allowed(name)
    if '.' not in name:
        return module
    # `import a.b.c` binds `a`: hand back a synthetic tree holding only the allowed leaf.
    parts = name.split('.')
    for part in reversed(parts[1:]):
        module = types.SimpleNamespace(**{part: module})
    return module


def _safe_getattr(obj, name, *default):
    _check_runtime_name(name)
    value = getattr(obj, name, *default)
    if isinstance(value, types.ModuleType):
        raise SandboxViolation(f'module access through getattr({name!r}) is blocked')
    return value


def _safe_setattr(obj, name, value):
    _check_runtime_name(name)
    setattr(obj, name, value)


def _safe_delattr(obj, name):
    _check_runtime_name(name)
    delattr(obj, name)


def _safe_hasattr(obj, name):
    _check_runtime_name(name)
    return hasattr(obj, name)


_SAFE_BUILTIN_NAMES = (
    'abs all any ascii bin bool bytearray bytes callable chr classmethod complex dict dir '
    'divmod enumerate filter float format frozenset hash hex id int isinstance issubclass iter '
    'len list map max min next object oct ord pow print property range repr reversed round set '
    'slice sorted staticmethod str sum super tuple type zip __build_class__ '
    'ArithmeticError AssertionError AttributeError BaseException Exception FloatingPointError '
    'ImportError IndexError KeyError LookupError MemoryError NameError NotImplementedError '
    'OverflowError RecursionError RuntimeError StopIteration TypeError ValueError '
    'ZeroDivisionError True False None NotImplemented Ellipsis'
).split()


def _safe_builtins():
    table = {n: getattr(builtins, n) for n in _SAFE_BUILTIN_NAMES if hasattr(builtins, n)}
    table.pop('dir', None)
    table.pop('format', None)
    table.update(__import__=_safe_import, getattr=_safe_getattr, setattr=_safe_setattr,
                 hasattr=_safe_hasattr, delattr=_safe_delattr)
    return table


# ---------------------------------------------------------------- audit hook

_STATE = threading.local()
_HOOK_LOCK = threading.Lock()
_HOOK_INSTALLED = False
_BLOCKED_EVENTS = ('socket.', 'subprocess.', 'ctypes.', 'os.system', 'os.popen', 'os.spawn',
                   'os.posix_spawn', 'os.exec', 'os.fork', 'os.forkpty', 'os.kill', 'os.killpg',
                   'os.putenv', 'os.unsetenv', 'shutil.', 'webbrowser.')
# event -> indexes of the path arguments that are written
_WRITE_EVENTS = {'os.remove': (0,), 'os.rmdir': (0,), 'os.mkdir': (0,), 'os.rename': (0, 1),
                 'os.link': (0, 1), 'os.symlink': (0, 1), 'os.truncate': (0,), 'os.chmod': (0,),
                 'os.chown': (0,), 'os.utime': (0,)}


def _inside(path, roots):
    return any(path == root or path.startswith(root + os.sep) for root in roots)


def _resolved(value):
    return os.path.realpath(os.fsdecode(value))


def _audit_guard(event, args):
    ctx = getattr(_STATE, 'ctx', None)
    if ctx is None:
        return
    if event.startswith(_BLOCKED_EVENTS):
        raise SandboxViolation(f'blocked operation: {event}')
    if event == 'open':
        path, mode, flags = args[0], args[1], args[2]
        if isinstance(path, int):
            return
        path = _resolved(path)
        writing = bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)) \
            or bool(mode and set(mode) & set('wax+'))
        if writing:
            if not _inside(path, ctx['write']):
                raise SandboxViolation(f'write outside scratch_dir: {path}')
        elif not _inside(path, ctx['read']) and not (
            path.endswith(('.py', '.pyc', '.so', '.pyd')) and _inside(path, ctx['code'])
        ):
            raise SandboxViolation(f'read outside inputs_dir: {path}')
    elif event in _WRITE_EVENTS:
        for index in _WRITE_EVENTS[event]:
            if not _inside(_resolved(args[index]), ctx['write']):
                raise SandboxViolation(f'{event} outside scratch_dir')


def _install_hook():
    global _HOOK_INSTALLED
    with _HOOK_LOCK:
        if not _HOOK_INSTALLED:
            sys.addaudithook(_audit_guard)
            _HOOK_INSTALLED = True


class _Studio(types.SimpleNamespace):
    def __setattr__(self, name, value):
        raise SandboxViolation('studio context is read-only')


def _preload():
    """Import allowed modules before the hook is armed: first imports have side effects."""
    for name in sorted(ALLOWED_IMPORTS | ALLOWED_SUBMODULES):
        try:
            __import__(name)
        except ImportError:
            pass  # Blender-only modules are absent in pure-Python tests


def execute_sandboxed(source, studio_ctx, extra_globals=None, filename='<studio-builder>'):
    """Validate and run a custom builder. Returns its globals.

    studio_ctx needs inputs_dir and scratch_dir; stage, objects, materials,
    collection, params and log are optional.
    """
    tree = validate_script_ast(source)
    inputs = _resolved(studio_ctx['inputs_dir'])
    scratch = _resolved(studio_ctx['scratch_dir'])
    studio = _Studio(
        stage=studio_ctx.get('stage'), objects=studio_ctx.get('objects', {}),
        materials=studio_ctx.get('materials', {}), collection=studio_ctx.get('collection'),
        inputs_dir=PurePath(inputs), scratch_dir=PurePath(scratch),
        params=types.MappingProxyType(dict(studio_ctx.get('params', {}))),
        log=studio_ctx.get('log') or (lambda *a: print(*a)),
    )
    env = {'__builtins__': _safe_builtins(), '__name__': '__studio_script__', 'studio': studio}
    env.update(extra_globals or {})
    code = compile(tree, filename, 'exec')
    paths = sysconfig.get_paths()
    roots = {paths.get('stdlib'), paths.get('platstdlib'), paths.get('purelib'), paths.get('platlib'),
             sys.prefix, sys.base_prefix, str(Path(__file__).resolve().parents[2])}
    roots.update(p for p in sys.path if p and ('site-packages' in p or 'scripts' in p))
    ctx = {'read': (inputs, scratch), 'write': (scratch,),
           'code': tuple(_resolved(p) for p in roots if p)}
    _preload()
    _install_hook()
    previous = getattr(_STATE, 'ctx', None)
    bytecode = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    _STATE.ctx = ctx
    try:
        exec(code, env)
    finally:
        _STATE.ctx = previous
        sys.dont_write_bytecode = bytecode
    return env

