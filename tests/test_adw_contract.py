"""The controller uses GTK 4 + libadwaita; installer must require them."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class AdwShell(unittest.TestCase):
    def test_controller_uses_adw(self):
        source = (ROOT / "src/rerdp/gui.py").read_text()
        self.assertIn("Adw.Application", source)
        self.assertIn("Adw.PreferencesPage", source)
        self.assertIn("Adw.ToolbarView", source)
        self.assertNotIn("PySide6", source)

    def test_installer_requires_adw(self):
        source = (ROOT / "installer/tui.py").read_text()
        self.assertIn("libadwaita", source)
        self.assertNotIn("python3-pyside6", source)
