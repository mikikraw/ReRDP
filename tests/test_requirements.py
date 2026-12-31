"""The updater manifest: which dependencies an in-app update cannot install."""
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from rerdp import helper, installer, requirements  # noqa: E402


class Manifest(unittest.TestCase):
    def test_the_shipped_manifest_declares_the_viewer_libraries(self):
        names = [name for _kind, name in requirements.declared()]
        for lib in ("libXft.so.2", "libXinerama.so.1", "libXrandr.so.2", "libfontconfig.so.1"):
            self.assertIn(lib, names)

    def test_manifest_declares_cordial_mask_requirements(self):
        declared = requirements.declared()
        for command in ("flatpak", "flatpak-spawn", "xdotool", "xprop", "xdg-open"):
            self.assertIn(("cmd", command), declared)
        self.assertIn(("lib", "libXRes.so.1"), declared)

    def test_missing_reports_only_what_cannot_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "req.txt"
            path.write_text("# comment\nlib:libc.so.6\nlib:libnope.so.99\ncmd:sh\ncmd:definitely-not-a-program\n")
            with patch.object(requirements, "PATH", str(path)):
                self.assertEqual(requirements.missing(),
                                 ["libnope.so.99", "definitely-not-a-program"])

    def test_a_missing_manifest_means_nothing_to_check(self):
        with patch.object(requirements, "PATH", "/nonexistent/req.txt"):
            self.assertEqual(requirements.declared(), [])
            self.assertEqual(requirements.missing(), [])

    def test_update_result_carries_the_missing_list(self):
        a = type("A", (), {"archive": "/tmp/x.tar.gz"})()
        with patch.object(helper.os.path, "isabs", return_value=True), \
                patch.object(helper.os.path, "isfile", return_value=True), \
                patch.object(installer, "update_from_archive", return_value={"version": "9.9.9"}), \
                patch.object(requirements, "missing", return_value=["libnope.so.99"]):
            res = helper.cmd_update(a)
        self.assertEqual(res["missing"], ["libnope.so.99"])
        self.assertEqual(res["version"], "9.9.9")

    def test_the_gui_tells_the_user_to_run_the_terminal_installer(self):
        source = (ROOT / "src" / "rerdp" / "gui.py").read_text()
        self.assertIn('res.get("missing")', source)
        self.assertIn("Run the terminal installer", source)


if __name__ == "__main__":
    unittest.main()
