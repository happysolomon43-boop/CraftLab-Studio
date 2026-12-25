"""Native host resource scheduling is independent of production approval."""
import concurrent.futures
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from blender_runtime import run_native


class NativeCapacityTests(unittest.TestCase):
    def test_headless_commands_share_one_slot(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'STUDIO_NATIVE_WORKERS':'1','STUDIO_NATIVE_WAIT_SECONDS':'10'}), patch('tempfile.gettempdir',return_value=tmp):
            log=Path(tmp)/'timeline.txt'
            code='import sys,time; p=sys.argv[1]; label=sys.argv[2]; open(p,"a").write(label+" start\\n"); time.sleep(.15); open(p,"a").write(label+" end\\n")'
            def launch(label):return run_native([sys.executable,'-c',code,str(log),label],check=True,timeout=5)
            with concurrent.futures.ThreadPoolExecutor(2) as workers:
                list(workers.map(launch,['a','b']))
            lines=log.read_text().splitlines()
            self.assertEqual(len(lines),4)
            self.assertEqual(lines[0].split()[0],lines[1].split()[0]);self.assertEqual(lines[2].split()[0],lines[3].split()[0]);self.assertNotEqual(lines[0].split()[0],lines[2].split()[0])
            self.assertEqual([x.split()[1] for x in lines],['start','end','start','end'])

    def test_worker_released_after_failed_command(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'STUDIO_NATIVE_WORKERS':'1','STUDIO_NATIVE_WAIT_SECONDS':'10'}), patch('tempfile.gettempdir',return_value=tmp):
            with self.assertRaises(subprocess.CalledProcessError):run_native([sys.executable,'-c','raise SystemExit(9)'],check=True,timeout=5)
            self.assertEqual(run_native([sys.executable,'-c','pass'],check=True,timeout=5).returncode,0)

    def test_invalid_worker_limit_rejected(self):
        with patch.dict(os.environ,{'STUDIO_NATIVE_WORKERS':'0'}):
            with self.assertRaisesRegex(ValueError,'Native worker limit'):run_native([sys.executable,'-c','pass'])
