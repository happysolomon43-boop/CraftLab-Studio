"""P05.1 Layer 3: OS isolation for custom builder workers."""
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

from visual_asset_engine.construction import isolation, service

ROOT = Path(__file__).resolve().parents[2]
HOST = isolation.probe()

ENFORCED = {'filesystem': 'landlock', 'landlock_abi': 7, 'sandbox_net_isolation': 'netns',
            'enforced': True, 'reason': None}
UNENFORCED = {'filesystem': 'none', 'landlock_abi': 0, 'sandbox_net_isolation': 'audit_hook_fallback',
              'enforced': False, 'reason': 'no Landlock'}
CUSTOM = {'components': [{'kind': 'custom'}]}


class PolicyTest(unittest.TestCase):
    def test_studio_reads_exclude_secrets_history_and_projects(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ('.git', 'projects', 'wheelhouse', 'visual_asset_engine'):
                (root / name).mkdir()
            for name in ('keys.env', 'settings.json', 'settings.py'):
                (root / name).write_text('x')
            names = {Path(p).name for p in isolation.studio_read_paths(root)}
        self.assertEqual(names, {'visual_asset_engine', 'settings.py'})

    def test_minimal_env_drops_credentials_and_moves_home(self):
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'k', 'HOME': '/somewhere'}):
            env = isolation.minimal_env('/scratch')
        self.assertNotIn('OPENAI_API_KEY', env)
        self.assertEqual((env['HOME'], env['TMPDIR']), ('/scratch', '/scratch'))

    def test_wrap_needs_an_absolute_executable(self):
        with self.assertRaises(ValueError):
            isolation.wrap(['blender'], read=[], write=[], limits={})

    def test_probe_shape(self):
        self.assertIn(HOST['sandbox_net_isolation'], ('netns', 'audit_hook_fallback'))
        self.assertEqual(HOST['enforced'], HOST['reason'] is None)


class AuthorizationTest(unittest.TestCase):
    def test_no_custom_builder_needs_nothing(self):
        with patch.object(isolation, 'probe', side_effect=AssertionError('not needed')):
            self.assertIsNone(service.custom_authorization({'components': [{'kind': 'box'}]}, False))

    def test_sandboxed_host_runs_without_the_flag(self):
        with patch.object(isolation, 'probe', return_value=ENFORCED):
            record = service.custom_authorization(CUSTOM, False)
        self.assertTrue(record['enforced'])
        self.assertFalse(record['authorized_without_isolation'])

    def test_unsandboxed_host_fails_closed(self):
        with patch.object(isolation, 'probe', return_value=UNENFORCED):
            with self.assertRaisesRegex(ValueError, 'allow-trusted-scripts'):
                service.custom_authorization(CUSTOM, False)
            record = service.custom_authorization(CUSTOM, True)
        self.assertTrue(record['authorized_without_isolation'])
        self.assertEqual(record['sandbox_net_isolation'], 'audit_hook_fallback')


@unittest.skipUnless(HOST['enforced'], f"host cannot enforce isolation: {HOST['reason']}")
class ConfinementTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.inputs, self.scratch, self.private = base / 'inputs', base / 'scratch', base / 'private'
        for folder in (self.inputs, self.scratch, self.private):
            folder.mkdir()
        (self.inputs / 'data').write_text('in')
        (self.private / 'secret').write_text('s')

    def run_confined(self, code, **limits):
        prelude = f'from pathlib import Path\ni=Path({str(self.inputs)!r});s=Path({str(self.scratch)!r});p=Path({str(self.private)!r})\n'
        argv = isolation.wrap(
            [sys.executable, '-I', '-c', prelude + textwrap.dedent(code)],
            read=isolation.runtime_read_paths(sys.executable, ROOT) + [self.inputs],
            write=[self.scratch], limits={**isolation.default_limits(60), **limits})
        return subprocess.run(argv, env=isolation.minimal_env(self.scratch), capture_output=True,
                              text=True, timeout=120)

    def test_allowed_access_works(self):
        result = self.run_confined("(s/'out').write_text((i/'data').read_text())")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.scratch / 'out').read_text(), 'in')

    def test_everything_else_is_denied_by_the_kernel(self):
        attempts = {
            'write_input': "(i/'data').write_text('x')",
            'truncate_input': "import os; os.truncate(i/'data', 0)",
            'delete_input': "(i/'data').unlink()",
            'read_private': "(p/'secret').read_text()",
            'write_private': "(p/'new').write_text('x')",
            'child_process': "import subprocess; subprocess.run(['/bin/cat', str(p/'secret')], check=True)",
            'network': "import socket; socket.create_connection(('1.1.1.1', 53), timeout=2)",
        }
        for name, code in attempts.items():
            with self.subTest(name):
                self.assertNotEqual(self.run_confined(code).returncode, 0)
        self.assertEqual((self.inputs / 'data').read_text(), 'in')
        self.assertFalse((self.private / 'new').exists())

    def test_file_size_limit_applies(self):
        result = self.run_confined("(s/'big').write_bytes(b'0' * 4096)", fsize_bytes=1024)
        self.assertNotEqual(result.returncode, 0)

    def test_bad_policy_never_runs_the_command(self):
        marker = self.scratch / 'ran'
        argv = isolation.wrap([sys.executable, '-c', f'open({str(marker)!r},"w")'], read=[],
                              write=[self.scratch / 'missing'], limits={})
        result = subprocess.run(argv, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, isolation.LAUNCH_FAILURE, result.stderr)
        self.assertFalse(marker.exists())


if __name__ == '__main__':
    unittest.main()
