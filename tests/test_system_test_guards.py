"""Verify destructive system tests are opt-in before they inspect or change host state."""
import os
import pathlib
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SYSTEM_TESTS = ("integration.py", "installer_test.py", "gui_smoke.py")


class SystemTestGuards(unittest.TestCase):
    def test_system_tests_refuse_to_run_without_explicit_opt_in(self):
        env = dict(os.environ)
        env.pop("RERDP_ALLOW_DESTRUCTIVE_TESTS", None)
        for name in SYSTEM_TESTS:
            with self.subTest(name=name):
                result = subprocess.run([sys.executable, str(ROOT / "tests" / name)],
                                        cwd=ROOT, env=env, capture_output=True, text=True, timeout=10)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("RERDP_ALLOW_DESTRUCTIVE_TESTS=1", result.stderr)


if __name__ == "__main__":
    unittest.main()
