"""Tests for log aliases, contact form validation, Sober FPS check and Revo discovery."""
import datetime
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from rerdp import diagnose, log_alias, report, settings, webhook  # noqa: E402
from rerdp import cordial_compat  # noqa: E402


class LogAlias(unittest.TestCase):
    def test_candidates_are_stable_and_machine_specific(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = Path(tmp) / "machine-a"
            b = Path(tmp) / "machine-b"
            a.write_text("aaaa-1111\n")
            b.write_text("bbbb-2222\n")
            with patch.object(log_alias, "MACHINE_ID_PATHS", (str(a),)), \
                    patch.object(log_alias, "UUID_PATH", str(Path(tmp) / "missing")):
                first = log_alias.candidates(5)
                self.assertEqual(first, log_alias.candidates(5))
                self.assertTrue(all(log_alias.valid(name) for name in first))
            with patch.object(log_alias, "MACHINE_ID_PATHS", (str(b),)), \
                    patch.object(log_alias, "UUID_PATH", str(Path(tmp) / "missing")):
                self.assertNotEqual(first, log_alias.candidates(5))

    def test_remembers_alias_and_labels_sessions(self):
        with tempfile.TemporaryDirectory() as home, \
                patch.object(settings, "PATH", home + "/settings.json"):
            name = log_alias.candidates(1)[0]
            self.assertTrue(log_alias.remember(name))
            self.assertEqual(log_alias.current(), name)
            self.assertEqual(log_alias.session_label("rerdp2"), "Session 2")
            self.assertEqual(log_alias.session_label("other"), "Session")
            with open(settings.PATH, encoding="utf-8") as stream:
                self.assertEqual(json.load(stream)["log_alias"], name)


class ContactAndLogs(unittest.TestCase):
    def test_send_carries_alias_session_and_scrubs_error_detail(self):
        with patch.object(report, "ENDPOINT", "https://worker.test/report"), \
                patch.object(webhook, "logs_attachment", return_value=("x.tar.gz", b"d")), \
                patch.object(report, "install_id", return_value="abcd1234efgh"), \
                patch.object(log_alias, "current", return_value="FurnaceCowSeptember"), \
                patch.object(log_alias, "fingerprint", return_value="a" * 32), \
                patch.object(log_alias, "candidates", return_value=["FurnaceCowSeptember"]), \
                patch.object(report, "_form", return_value=webhook.Delivery("ok")) as form:
            report.send("rerdp1", kind="error", detail="contact test@example.com")
        self.assertEqual(form.call_args.kwargs["alias"], "FurnaceCowSeptember")
        self.assertEqual(form.call_args.kwargs["session"], "Session 1")
        self.assertEqual(form.call_args.kwargs["fingerprint"], "a" * 32)
        self.assertIn("[email]", form.call_args.kwargs["detail"])

    def test_contact_validation_and_anonymous(self):
        with patch.object(report, "ENDPOINT", "https://worker.test/report"), \
                patch.object(report, "install_id", return_value="abcd1234efgh"), \
                patch.object(log_alias, "current", return_value="FurnaceCowSeptember"), \
                patch.object(log_alias, "fingerprint", return_value="a" * 32), \
                patch.object(log_alias, "candidates", return_value=["FurnaceCowSeptember"]), \
                patch.object(report, "_form", return_value=webhook.Delivery("ok")) as form:
            with self.assertRaises(ValueError):
                report.send_contact("bug", "Subject", "Details", discord="", anonymous=False)
            with self.assertRaises(ValueError):
                report.send_contact("bug", "Subject", "Details", discord="user", anonymous=False,
                                    files=[("virus.exe", b"x")])
            with self.assertRaises(ValueError):
                report.send_contact("wrong", "Subject", "Details", discord="user", anonymous=False)
            result = report.send_contact("bug", "Subject", "Details", discord="secret",
                                         anonymous=True, include_alias=False,
                                         files=[("proof.png", b"123")])
            self.assertEqual(result.status, "ok")
            kwargs = form.call_args.kwargs
            self.assertEqual(kwargs["kind"], "contact")
            self.assertEqual(kwargs["extra_fields"]["discord"], "")
            self.assertEqual(kwargs["alias"], "")
            self.assertEqual(kwargs["fingerprint"], "")
            self.assertEqual([name for name, _blob in kwargs["files"]], ["proof.png"])
            self.assertEqual(kwargs["files"][0][1], b"123")

    def test_unsafe_attachment_names_rejected(self):
        for name in ("run.exe", "script.sh", "page.html", "a.svg", ""):
            with self.subTest(name=name), self.assertRaises(ValueError):
                report.contact_attachment(name or "", b"x")
        self.assertEqual(report.contact_attachment("proof.txt", b"hello")[0], "proof.txt")

    def test_contact_surfaces_server_rejection_message(self):
        import urllib.error
        error = urllib.error.HTTPError(
            "https://worker.test/report", 503, "unavailable", {}, None)
        error.read = lambda _n=-1: b'{"ok":false,"error":"Database daily read limit reached"}'
        with patch.object(report, "ENDPOINT", "https://worker.test/report"), \
                patch.object(report, "install_id", return_value="abcd1234efgh"), \
                patch.object(log_alias, "current", return_value="FurnaceCowSeptember"), \
                patch.object(log_alias, "fingerprint", return_value="a" * 32), \
                patch.object(log_alias, "candidates", return_value=["FurnaceCowSeptember"]), \
                patch.object(report.webhook.urllib.request, "build_opener",
                             return_value=types.SimpleNamespace(open=lambda *_a, **_k: (_ for _ in ()).throw(error))):
            with self.assertRaises(report.UploadError) as caught:
                report.send_contact("bug", "Subject", "Details", discord="user", anonymous=False)
        self.assertEqual(caught.exception.status, 503)
        self.assertIn("daily read limit", str(caught.exception))

    def test_network_errors_say_what_went_wrong(self):
        import socket
        import ssl
        from urllib.error import URLError
        for error, text in ((URLError(TimeoutError("write timed out")), "timed out"),
                            (URLError(ssl.SSLCertVerificationError("expired")), "date and time"),
                            (URLError(socket.gaierror(-2, "unknown")), "internet connection"),
                            (ConnectionResetError("reset by peer"), "reset by peer")):
            with self.subTest(text=text), \
                    patch.object(report, "ENDPOINT", "https://worker.test/report"), \
                    patch.object(report, "install_id", return_value="abcd1234efgh"), \
                    patch.object(report, "_form", side_effect=error), \
                    self.assertRaisesRegex(report.UploadError, text) as caught:
                report.send_contact("bug", "Subject", "Details", anonymous=True, include_alias=False)
            self.assertEqual("internet" in str(caught.exception), text == "internet connection")

    def test_large_uploads_get_a_longer_timeout(self):
        seen = []

        def opened(_request, timeout):
            seen.append(timeout)
            raise TimeoutError

        with patch.object(report.webhook.urllib.request, "build_opener",
                          return_value=types.SimpleNamespace(open=opened)):
            for size in (10, 6_000_000):
                with self.assertRaises(TimeoutError):
                    report._form("https://worker.test/report", "", ("logs.tar.gz", b"x" * size))
        self.assertEqual(seen, [20, 140])


@unittest.skipUnless(importlib.util.find_spec("gi"), "needs GTK bindings")
class DiscordNotice(unittest.TestCase):
    def test_shown_once_until_the_last_day(self):
        from rerdp import gui
        for day, seen, expected in ((datetime.date(2026, 12, 31), False, 1), (datetime.date(2027, 1, 5), False, 1),
                                    (datetime.date(2027, 1, 6), False, 0), (datetime.date(2026, 12, 31), True, 0)):
            with self.subTest(day=day, seen=seen), tempfile.TemporaryDirectory() as home, \
                    patch.object(settings, "PATH", home + "/settings.json"), \
                    patch.object(gui.datetime, "date", Mock(today=lambda day=day: day)), \
                    patch.object(gui.Adw.AlertDialog, "new") as new, patch.object(gui.Gtk, "show_uri") as opened:
                settings.save(dict(settings.load(), discord_notice_seen=seen))
                app = types.SimpleNamespace(_discord_notice_shown=False, win=None)
                gui.App._show_discord_notice(app)
                gui.App._show_discord_notice(app)
                self.assertEqual(new.call_count, expected)
                if expected:
                    self.assertFalse(settings.load()["discord_notice_seen"])
                    new.return_value.connect.call_args.args[1](None, "close")
                    self.assertTrue(settings.load()["discord_notice_seen"])
                    opened.assert_not_called()
                    new.return_value.connect.call_args.args[1](None, "open")
                    self.assertEqual(opened.call_args.args[1], "https://discord.gg/sMASSyDzZJ")


class Checks(unittest.TestCase):
    def test_software_sober_gets_low_fps_warning(self):
        issues = diagnose.analyze({
            "client": "sober", "sober_installed": True, "graphics": "software",
            "logs": diagnose.log_flags("MESA-EGL: warning: egl: failed to create dri2 screen"),
            "running": True,
        })
        self.assertTrue(any("FPS" in issue["title"] for issue in issues))
        issue = next(i for i in issues if "FPS" in i["title"])
        self.assertEqual(issue["severity"], "warning")
        self.assertIn("Games use", issue["fix"])

    def test_future_revo_flatpak_id_is_discovered(self):
        responses = [
            types.SimpleNamespace(returncode=1, stdout=""),
            types.SimpleNamespace(returncode=0,
                                  stdout="org.example.RevolutionMacroNext\norg.example.Other\n"),
        ]
        with patch.object(cordial_compat.subprocess, "run", side_effect=responses):
            ids = cordial_compat.installed_revo_ids()
        self.assertEqual(ids, ["org.example.RevolutionMacroNext"])
        self.assertTrue(cordial_compat.matches_revo("org.example.RevolutionMacroNext"))
        self.assertFalse(cordial_compat.matches_revo("org.example.Other"))

    def test_fps_writer_rejects_out_of_range(self):
        from rerdp import cordial_profiles
        self.assertTrue(cordial_profiles.valid_fps("137"))
        self.assertFalse(cordial_profiles.valid_fps("0"))
        self.assertFalse(cordial_profiles.valid_fps("1001"))


if __name__ == "__main__":
    unittest.main()


class NewFixes(unittest.TestCase):
    def test_logging_is_enabled_by_either_save_logs_or_diagnostics(self):
        self.assertTrue(settings.logging_enabled({"save_logs": True, "webhook": {"logs_enabled": False}}))
        self.assertTrue(settings.logging_enabled({"save_logs": False, "webhook": {"logs_enabled": True}}))
        self.assertFalse(settings.logging_enabled({"save_logs": False, "webhook": {"logs_enabled": False}}))

    def test_log_alias_requires_four_letters(self):
        self.assertTrue(log_alias.valid("FurnaceCowSeptember"))
        self.assertFalse(log_alias.valid("abc"))
        self.assertFalse(log_alias.valid("abc123"))

    def test_game_gpu_choices_have_no_duplicate_recommended_path(self):
        from rerdp import client
        nodes = [("/dev/dri/renderD128", "renderD128 (amdgpu)"),
                 ("/dev/dri/renderD129", "renderD129 (nvidia)")]
        with patch.object(client, "recommended_gpu", return_value="/dev/dri/renderD129"):
            modes, labels = client.game_gpu_choices(nodes)
        self.assertEqual(modes, ["auto", "/dev/dri/renderD129", "/dev/dri/renderD128"])
        self.assertEqual(len(modes), len(set(modes)))
        self.assertEqual(len(modes), len(labels))

    def test_log_bundle_inventory_and_rotated_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "rt1"
            folder.mkdir()
            (folder / "session.log").write_text("session line\n")
            (folder / "session.log.1").write_text("old line\n")
            (folder / "revo.log").write_text("revo line\n")
            with patch.object(webhook, "LOG_DIR", tmp):
                name, blob = webhook.logs_attachment("rt1")
            self.assertEqual(name, "rerdp-logs.tar.gz")
            import io, tarfile
            with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
                members = {m.name: tar.extractfile(m).read().decode() for m in tar.getmembers()}
            self.assertIn("session.log", members)
            self.assertIn("session.log.1", members)
            info = members["info.txt"]
            self.assertIn("included_logs:", info)
            self.assertIn("session.log.1", info)
            self.assertIn("viewer.log", info)

    def test_rename_alias_validates_and_remembers(self):
        sent = {}

        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *_): return False
            def read(self, _n=-1):
                return b'{"ok":true,"alias":"NewNameHere"}'

        def fake_open(req, timeout=0):
            sent["url"] = req.full_url
            sent["body"] = json.loads(req.data.decode())
            return Response()

        opener = types.SimpleNamespace(open=fake_open)
        with patch.object(report, "RENAME_ENDPOINT", "https://worker.test/alias/rename"), \
                patch.object(log_alias, "fingerprint", return_value="a" * 32), \
                patch.object(log_alias, "remember") as remember, \
                patch.object(webhook.urllib.request, "build_opener", return_value=opener):
            self.assertEqual(report.rename_alias("NewNameHere"), "NewNameHere")
            self.assertEqual(sent["url"], "https://worker.test/alias/rename")
            self.assertEqual(sent["body"], {"fingerprint": "a" * 32, "alias": "NewNameHere"})
            remember.assert_called_once_with("NewNameHere")
            with self.assertRaises(ValueError):
                report.rename_alias("ab")
            with self.assertRaises(ValueError):
                report.rename_alias("bad123")
