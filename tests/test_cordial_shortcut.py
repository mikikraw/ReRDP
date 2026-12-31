import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "src/rerdp/data/cordial-shortcut.py"


class Shortcut(unittest.TestCase):
    def test_installs_both_entries_without_touching_links(self):
        with tempfile.TemporaryDirectory() as home:
            result = subprocess.run([sys.executable, str(SCRIPT)], env={"HOME": home, "PATH": os.environ["PATH"]},
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            for name in ("rerdp-cordial.desktop", "rerdp-revo.desktop"):
                for directory in (Path(home) / ".local/share/applications", Path(home) / "Desktop"):
                    entry = directory / name
                    self.assertTrue(entry.is_file(), entry)
                    self.assertIn("Exec=/usr/bin/rerdp", entry.read_text())
                    self.assertEqual(entry.stat().st_mode & 0o777, 0o755)
            for name in ("org.vinegarhq.Sober.desktop", "io.github.luohoa97.Cordial.desktop",
                         "com.revolutionmacro.RevolutionMacro.desktop"):
                hidden = Path(home) / ".local/share/applications" / name
                self.assertIn("NoDisplay=true", hidden.read_text(), name)
                self.assertFalse((Path(home) / "Desktop" / name).exists(), name)
            outside = Path(home) / "outside"
            outside.write_text("unchanged")
            link = Path(home) / "Desktop/rerdp-cordial.desktop"
            link.unlink()
            link.symlink_to(outside)
            subprocess.run([sys.executable, str(SCRIPT)], env={"HOME": home, "PATH": os.environ["PATH"]},
                           check=True)
            self.assertEqual(outside.read_text(), "unchanged")


if __name__ == "__main__":
    unittest.main()
