import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
from rerdp import changelog, settings


class ReleaseNotes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = pathlib.Path(self.tmp.name)
        self.enterContext(patch.object(settings, "PATH", str(root / "settings.json")))
        self.notes = root / "CHANGELOG.txt"
        self.notes.write_text("Test release\n- Literal <text>\n")
        self.enterContext(patch.object(changelog, "PATH", self.notes))

    def test_once_per_version_and_preserve_settings(self):
        state = settings.load()
        state["theme"] = "slate"
        settings.save(state)
        self.assertIn("Literal <text>", changelog.pending())
        changelog.acknowledge()
        self.assertEqual(changelog.pending(), "")
        self.assertEqual(settings.load()["theme"], "slate")
        with patch.object(changelog, "__version__", "999.0.0"):
            self.assertTrue(changelog.pending())

    def test_edits_loaded_before_acknowledgment(self):
        self.notes.write_text("Updated notes")
        self.assertEqual(changelog.pending(), "Updated notes")

    def test_missing_notes_do_not_mark_seen(self):
        self.notes.unlink()
        self.assertEqual(changelog.pending(), "")
        self.assertEqual(settings.load()["changelog_seen"], "")

    def test_invalid_seen_state_is_normalized(self):
        pathlib.Path(settings.PATH).write_text('{"changelog_seen": []}')
        self.assertEqual(settings.load()["changelog_seen"], "")

    def test_launcher_uses_configurable_resolution_with_1366_default(self):
        path = pathlib.Path(__file__).resolve().parents[1] / "src/rerdp/data/session-launcher.sh"
        text = path.read_text()
        self.assertIn('GEOMETRY="${RERDP_GEOMETRY:-1366x768}"', text)
        self.assertIn('-geometry "$GEOMETRY"', text)
