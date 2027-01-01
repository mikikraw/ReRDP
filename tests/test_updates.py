"""GitHub release check: version comparison and a stubbed API response."""
import io
import json
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from rerdp import updates  # noqa: E402


class Version(unittest.TestCase):
    def test_tags_compare_numerically(self):
        self.assertTrue(updates.newer("1.0.70", "1.0.69"))
        self.assertTrue(updates.newer("v1.1", "1.0.69"))
        self.assertFalse(updates.newer("v1.0.69", "1.0.69"))
        self.assertFalse(updates.newer("1.0.9", "1.0.69"))
        self.assertFalse(updates.newer("", "1.0.69"))


class Latest(unittest.TestCase):
    def reply(self, payload):
        response = io.BytesIO(json.dumps(payload).encode())
        response.__enter__ = lambda *_: response
        response.__exit__ = lambda *_: None
        return mock.patch.object(updates.urllib.request, "urlopen", return_value=response)

    def test_reads_tag_and_page(self):
        with self.reply({"tag_name": "v1.0.70", "html_url": "https://github.com/o/r/releases/tag/v1.0.70"}):
            self.assertEqual(updates.latest("o/r"),
                             ("1.0.70", "https://github.com/o/r/releases/tag/v1.0.70"))

    def test_the_project_repository_is_the_default(self):
        self.assertEqual(updates.REPO, "mikikraw/ReRDP")
        with mock.patch.object(updates.urllib.request, "urlopen", side_effect=OSError) as opened:
            updates.latest()
        self.assertIn("mikikraw/ReRDP", opened.call_args.args[0].full_url)

    def test_offline_or_bad_reply_is_silent(self):
        with mock.patch.object(updates.urllib.request, "urlopen", side_effect=OSError):
            self.assertEqual(updates.latest("o/r"), (None, None))
        with self.reply({"message": "Not Found"}):
            self.assertEqual(updates.latest("o/r"), (None, None))


if __name__ == "__main__":
    unittest.main()
