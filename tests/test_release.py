"""Release archive smoke tests; build/extract only under a temporary directory."""
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from rerdp import installer


class ReleaseArchive(unittest.TestCase):
    def test_release_is_installable_by_filename_and_updater(self):
        with tempfile.TemporaryDirectory(prefix="rerdp-release-test-") as out:
            subprocess.run(["bash", str(ROOT / "tools" / "make-release.sh"), out],
                           cwd=ROOT, check=True, capture_output=True, text=True)
            version = (ROOT / "VERSION").read_text().strip()
            code = (ROOT / "src" / "rerdp" / "__init__.py").read_text()
            release_name = re.search(r'__release_name__ = "(.*)"', code).group(1).replace(" ", "-")
            name = f"ReRDP-{release_name}-{version}"
            archive = pathlib.Path(out) / f"{name}.tar.gz"
            self.assertTrue(archive.is_file())

            with tarfile.open(archive, "r:gz") as tf:
                members = {m.name: m for m in tf.getmembers()}
                top = name
                for relpath in ("install.sh", "tools/make-release.sh", "tools/test-distros-podman.sh", "tools/rerdp-dev"):
                    member = members[f"{top}/{relpath}"]
                    self.assertTrue(member.isfile(), relpath)
                    self.assertTrue(member.mode & 0o111, f"{relpath} must be executable in the release")
                self.assertFalse(any("/.git/" in name or name.endswith("/.git") for name in members))
                self.assertIn(f"{top}/src/rerdp/data/CHANGELOG.txt", members)
                self.assertFalse(any(name.endswith("/settings.json") or "/__pycache__/" in name
                                     or name.endswith(".pyc") or name.endswith(".pyo")
                                     or name.endswith(".md")
                                     or "/.tmp-adw-verification" in name
                                     for name in members))

            subprocess.run(["bash", "-n", str(ROOT / "tools" / "test-distros-podman.sh")], check=True,
                           capture_output=True, text=True)

            staged = None
            try:
                staged_version, staged = installer.read_archive(str(archive))
                self.assertEqual(staged_version, version)
                self.assertTrue(pathlib.Path(staged, "src/rerdp/helper.py").is_file())
            finally:
                if staged:
                    shutil.rmtree(staged, ignore_errors=True)


    def test_install_copy_ignores_bytecode(self):
        with tempfile.TemporaryDirectory() as src, tempfile.TemporaryDirectory() as out:
            source = pathlib.Path(src)
            (source / "__pycache__").mkdir()
            (source / "__pycache__" / "x.cpython-315.pyc").write_bytes(b"\x00")
            (source / "mod.py").write_text("x = 1\n")
            (source / "mod.pyc").write_bytes(b"\x00")
            dest = pathlib.Path(out) / "rerdp"
            shutil.copytree(source, dest, ignore=installer._COPY_IGNORE)
            names = {p.name for p in dest.rglob("*")}
        self.assertIn("mod.py", names)
        self.assertNotIn("mod.pyc", names)
        self.assertNotIn("__pycache__", names)


if __name__ == "__main__":
    unittest.main()
