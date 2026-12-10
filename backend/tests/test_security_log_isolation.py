"""Automated runs must not append to the operator's real diagnostics/security.log."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest

from backend.security import SECURITY_LOG

ROOT = Path(__file__).resolve().parents[2]


class SecurityLogIsolationTests(unittest.TestCase):
    def test_test_process_does_not_write_to_real_log(self):
        paths = {Path(h.baseFilename).resolve() for h in SECURITY_LOG.handlers if hasattr(h, 'baseFilename')}
        self.assertTrue(paths)
        self.assertNotIn((ROOT / 'diagnostics' / 'security.log').resolve(), paths)

    def test_env_override_is_honoured_and_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'sec.log'
            env = dict(os.environ, GF_SECURITY_LOG=str(target))
            code = ("from backend.security import SECURITY_LOG\n"
                    "print(SECURITY_LOG.handlers[0].baseFilename)\n")
            out = subprocess.run([sys.executable, '-c', code], cwd=ROOT, env=env,
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual(out.stdout.strip(), str(target), out.stderr)
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)


if __name__ == '__main__':
    unittest.main()
