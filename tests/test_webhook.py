"""Webhook tests: no Discord requests, background daemons or live sessions."""
from datetime import datetime
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from rerdp import settings
from rerdp import report as R
from rerdp import webhook as W

URL = "https://discord.com/api/webhooks/123456789012345678/" + "a" * 60
USER = "123456789012345679"


class WebhookConfig(unittest.TestCase):
    def test_strict_discord_url(self):
        self.assertEqual(W.validate_url(URL), URL)
        for value in ("http:" + URL[6:], URL.replace("discord.com", "discord.com.evil.test"),
                      URL.replace("discord.com", "discordapp.com"),
                      URL.replace("discord.com", "localhost"), URL + "?x=y",
                      URL.replace("discord.com", "user@discord.com"), URL + "#fragment"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                W.validate_url(value)

    def test_config_defaults_and_validation(self):
        self.assertFalse(W.config({})["enabled"])
        self.assertFalse(W.config({})["logs_enabled"])
        self.assertFalse(W.config({"enabled": "yes"})["enabled"])
        self.assertEqual(W.config({"interval_minutes": -5})["interval_minutes"], 15)
        for user in ("everyone", "123", USER + "\n"):
            with self.assertRaises(ValueError):
                W.validate_user_id(user)
        self.assertEqual(W.validate_user_id(""), "")
        self.assertEqual(W.validate_user_id(USER), USER)

    def test_settings_are_private_and_preserve_unrelated_values(self):
        with tempfile.TemporaryDirectory() as home, patch.object(settings, "PATH", home + "/settings.json"):
            state = settings.load()
            state["theme"] = "white"
            state["webhook"] = {**W.config({}), "url": URL}
            settings.save(state)
            self.assertEqual(settings.load()["webhook"]["url"], URL)
            self.assertEqual(settings.load()["theme"], "white")
            self.assertEqual(os.stat(settings.PATH).st_mode & 0o777, 0o600)

    def test_mentions_only_on_errors_when_explicitly_enabled(self):
        cfg = W.config({"user_id": USER, "ping_errors": True})
        usage = W.payload("Usage", "hello @everyone", cfg)
        error = W.payload("Error", "failed", cfg, error=True)
        self.assertEqual(usage["allowed_mentions"], {"parse": []})
        self.assertNotIn("content", usage)
        self.assertEqual(error["allowed_mentions"], {"parse": [], "users": [USER]})
        self.assertEqual(error["content"], f"<@{USER}>")
        self.assertNotIn("content", W.payload("Error", "failed", {**cfg, "ping_errors": False}, error=True))

    def test_secret_and_urls_are_redacted(self):
        message = W.safe_detail("failed at " + URL + " and https://private.test/path")
        self.assertNotIn(URL, message)
        self.assertNotIn("private.test", message)


class WebhookSchedule(unittest.TestCase):
    def test_clock_alignment(self):
        now = datetime(2026, 12, 6, 15, 7).timestamp()
        self.assertEqual(datetime.fromtimestamp(W.next_boundary(now, 15)).strftime("%H:%M"), "15:15")
        self.assertEqual(datetime.fromtimestamp(W.next_boundary(now, 30)).strftime("%H:%M"), "15:30")
        self.assertEqual(datetime.fromtimestamp(W.next_boundary(now, 60)).strftime("%H:%M"), "16:00")
        now = datetime(2026, 12, 6, 23, 55).timestamp()
        self.assertEqual(datetime.fromtimestamp(W.next_boundary(now, 15)).day, 7)

    def test_elapsed_uses_monotonic_time_and_no_catchup_flood(self):
        schedule = W.Schedule(15, False, wall=100, mono=10)
        self.assertFalse(schedule.ready(wall=999999, mono=909))
        self.assertTrue(schedule.ready(wall=101, mono=910))
        schedule.advance(wall=1000, mono=5000)
        self.assertFalse(schedule.ready(wall=1000, mono=5001))
        self.assertTrue(schedule.ready(wall=1900, mono=5900))

    def test_aligned_schedule_waits_for_next_boundary(self):
        now = datetime(2026, 12, 6, 15, 7).timestamp()
        schedule = W.Schedule(15, True, wall=now, mono=1)
        self.assertFalse(schedule.ready(wall=now + 479, mono=10000))
        self.assertTrue(schedule.ready(wall=now + 480, mono=2))


class WebhookDelivery(unittest.TestCase):
    def test_timeout_and_no_redirects(self):
        response = Mock()
        response.status = 204
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        opener = Mock()
        opener.open.return_value = response
        with patch.object(W.urllib.request, "build_opener", return_value=opener) as build:
            result = W.deliver(URL, {"content": "test"})
        self.assertEqual(result.status, "ok")
        self.assertEqual(opener.open.call_args.kwargs["timeout"], 8)
        self.assertIsNone(build.call_args.args[0].redirect_request(None, None, 302, "", {}, URL))

    def test_rate_limit_has_bounded_cooldown_without_leaking_error(self):
        from io import BytesIO
        from urllib.error import HTTPError
        error = HTTPError(URL, 429, URL, {}, BytesIO(b'{"retry_after": 25}'))
        with patch.object(W.urllib.request, "build_opener") as build:
            build.return_value.open.side_effect = error
            result = W.deliver(URL, {})
        self.assertEqual(result.status, "retry")
        self.assertEqual(result.retry_after, 25)
        self.assertNotIn(URL, repr(result))

    def test_error_queue_is_private_bounded_and_acknowledged(self):
        with tempfile.TemporaryDirectory() as home, patch.object(settings, "PATH", home + "/settings.json"):
            for _ in range(110):
                W.queue_event("error", "rt1", URL)
            events = W.events()
            self.assertEqual(len(events), 100)
            self.assertNotIn(URL, json.dumps(events))
            self.assertEqual(os.stat(W.event_path()).st_mode & 0o777, 0o600)
            W.acknowledge([e["id"] for e in events])
            self.assertEqual(W.events(), [])


class WebhookLogs(unittest.TestCase):
    def test_scrub_removes_user_paths_secrets_hashes_and_ids(self):
        text = ("user rerdp1 home /home/rerdp1/x cookie=ABC123 authorization: Bearer xyz "
                "hwid=d458a51c5ffd09f4681c31333ea7e6aedcfa3513e85f2f66ec3666f875eec3f8 "
                "ip 192.168.0.158 id 1207932564241653784 session ce267426-690d-4ebb-b121-37471b45fba3 "
                "mail a@b.co")
        clean = W.scrub(text, "rerdp1")
        for needle in ("rerdp1", "/home/rerdp1", "ABC123", "d458a51c", "192.168.0.158", "1207932564241653784",
                       "ce267426-690d-4ebb-b121", "a@b.co"):
            self.assertNotIn(needle, clean)
        self.assertIn("session", clean)
        self.assertIn("[removed]", clean)

    def test_attachment_is_scrubbed_and_bounded(self):
        import io as fileio
        import tarfile
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / "rt1"
            folder.mkdir()
            (folder / "session.log").write_text("vncext: rt1 started\n" * 2000)
            (folder / "cordial.log").write_text("warn rt1 on /home/rt1\n" * 40000)
            (folder / "revo.log").write_text("")
            (folder / "viewer.log").write_text("CConn: rerdp1 connected\n" * 100)
            with patch.object(W, "LOG_DIR", root):
                name, blob = W.logs_attachment("rt1")
        self.assertEqual(name, "rerdp-logs.tar.gz")
        self.assertLessEqual(len(blob), W.MAX_ATTACHMENT)
        with tarfile.open(fileobj=fileio.BytesIO(blob)) as tar:
            self.assertEqual(sorted(tar.getnames()), ["cordial.log", "info.txt", "session.log", "viewer.log"])
            body = tar.extractfile("session.log").read().decode()
        self.assertNotIn("rt1", body)

    def test_attachment_includes_usage_snapshot(self):
        import io as fileio
        import tarfile
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / "rt1"
            folder.mkdir()
            (folder / "session.log").write_text("session line\n")
            with patch.object(W, "LOG_DIR", root), \
                    patch.object(W, "usage_info", return_value="GPU: 42%\nSession CPU: 3.0%"):
                name, blob = W.logs_attachment("rt1")
        self.assertEqual(name, "rerdp-logs.tar.gz")
        with tarfile.open(fileobj=fileio.BytesIO(blob)) as tar:
            info = tar.extractfile("info.txt").read().decode()
        self.assertIn("usage:\nGPU: 42%\nSession CPU: 3.0%", info)

    def test_missing_logs_and_bad_names_attach_nothing(self):
        with tempfile.TemporaryDirectory() as root, patch.object(W, "LOG_DIR", root):
            self.assertIsNone(W.logs_attachment("rt1"))
            self.assertIsNone(W.logs_attachment("../etc"))

    def test_attachment_travels_as_multipart_with_the_payload(self):
        response = Mock()
        response.status = 204
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        opener = Mock()
        opener.open.return_value = response
        with patch.object(W.urllib.request, "build_opener", return_value=opener):
            result = W.deliver(URL, {"content": "x"}, ("rerdp-logs.tar.gz", b"\x1f\x8bdata"))
        self.assertEqual(result.status, "ok")
        request = opener.open.call_args.args[0]
        self.assertTrue(request.headers["Content-type"].startswith("multipart/form-data; boundary="))
        self.assertIn(b'name="payload_json"', request.data)
        self.assertIn(b'filename="rerdp-logs.tar.gz"', request.data)
        self.assertIn(b"\x1f\x8bdata", request.data)



    def test_idle_healthy_session_is_not_frozen(self):
        tracker = W.Health()
        session = {"username": "rt1", "name": "Test", "running": True}
        for _ in range(10):
            self.assertEqual(tracker.update([session], {"rt1": True}), [])

    def test_repeated_failures_alert_once_until_recovery(self):
        tracker = W.Health()
        session = {"username": "rt1", "name": "Test", "running": True}
        self.assertEqual(tracker.update([session], {"rt1": False}), [])
        self.assertEqual(tracker.update([session], {"rt1": False}), [])
        self.assertEqual(len(tracker.update([session], {"rt1": False})), 1)
        self.assertEqual(tracker.update([session], {"rt1": False}), [])
        tracker.update([session], {"rt1": True})
        for _ in range(2):
            tracker.update([session], {"rt1": False})
        self.assertEqual(len(tracker.update([session], {"rt1": False})), 1)

    def test_intentional_stop_is_silent_and_unexpected_stop_is_reported(self):
        tracker = W.Health()
        session = {"username": "rt1", "name": "Test", "running": True}
        tracker.update([session], {"rt1": True})
        self.assertEqual(tracker.update([], {}, expected={"rt1"}), [])
        tracker.update([session], {"rt1": True})
        self.assertEqual(len(tracker.update([], {})), 1)


class AnonymousReports(unittest.TestCase):
    def test_nothing_is_sent_without_an_endpoint(self):
        with patch.object(R, "ENDPOINT", ""):
            self.assertFalse(R.configured())
            self.assertIsNone(R.send("rt1"))

    def test_token_comes_from_an_untracked_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "ingest-token")
            self.assertEqual(R._ingest_token(path), "")
            with open(path, "w", encoding="utf-8") as stream:
                stream.write("example\n")
            self.assertEqual(R._ingest_token(path), "example")

    def test_log_name_is_not_sent_without_a_token(self):
        with patch.object(R, "RENAME_ENDPOINT", ""), \
                patch.object(W.urllib.request, "build_opener") as opener, \
                self.assertRaisesRegex(ValueError, "no upload token"):
            R.rename_alias("NewNameHere")
        opener.assert_not_called()

    def test_bundle_goes_to_the_form_not_discord(self):
        with patch.object(R, "ENDPOINT", "https://usebasin.test/f/abc"), \
                patch.object(W, "logs_attachment", return_value=("x.tar.gz", b"d")), \
                patch.object(R, "_form", return_value=W.Delivery("ok")) as form, \
                patch.object(W, "deliver") as discord:
            result = R.send("rt1")
        self.assertEqual(result.status, "ok")
        self.assertEqual(form.call_args.args[0], "https://usebasin.test/f/abc")
        self.assertEqual(form.call_args.args[2], ("x.tar.gz", b"d"))
        discord.assert_not_called()

    def test_endpoint_must_be_public_https(self):
        for bad in ("http://x/y", "https://localhost/x", "https://127.0.0.1/x", "ftp://x", "https://"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                R.validate(bad)
        self.assertEqual(R.validate("https://usebasin.test/f/abc"), "https://usebasin.test/f/abc")

    def test_form_body_carries_subject_message_and_bundle(self):
        response = Mock()
        response.status = 200
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        opener = Mock()
        opener.open.return_value = response
        with patch.object(W.urllib.request, "build_opener", return_value=opener):
            result = R._form("https://usebasin.test/f/abc", '{"re_rdp": "1.1.0"}',
                             ("rt1.tar.gz", b"\x1f\x8b"))
        self.assertEqual(result.status, "ok")
        request = opener.open.call_args.args[0]
        self.assertIn(b'name="subject"', request.data)
        self.assertIn(b'name="message"', request.data)
        self.assertIn(b'name="kind"', request.data)
        self.assertIn(b'name="detail"', request.data)
        self.assertIn(b'name="logs"; filename="rt1.tar.gz"', request.data)
        self.assertIn(b"\x1f\x8b", request.data)

    def test_error_report_sends_without_logs_and_redacts_urls(self):
        with patch.object(R, "ENDPOINT", "https://worker.test/report"), \
                patch.object(W, "logs_attachment", return_value=None), \
                patch.object(R, "_form", return_value=W.Delivery("ok")) as form:
            result = R.send("rt1", kind="error", detail="failed at https://private.test/x")
        self.assertEqual(result.status, "ok")
        self.assertEqual(form.call_args.kwargs["kind"], "error")
        self.assertNotIn("private.test", form.call_args.kwargs["detail"])

    def test_install_id_is_stable_and_random(self):
        with tempfile.TemporaryDirectory() as home, \
                patch.object(settings, "PATH", home + "/settings.json"):
            first = R.install_id()
            second = R.install_id()
            self.assertEqual(first, second)
            self.assertRegex(first, r"^[A-Za-z0-9_-]{8,64}$")
            self.assertNotIn("mikkraw", first)

    def test_install_id_survives_lost_settings_and_keeps_an_existing_id(self):
        with tempfile.TemporaryDirectory() as home, patch.object(settings, "PATH", home + "/settings.json"):
            first = R.install_id()
            os.unlink(settings.PATH)
            self.assertEqual(R.install_id(), first)
            with patch.object(settings, "save", side_effect=OSError("read-only")):
                os.unlink(settings.PATH)
                self.assertEqual(R.install_id(), first)
            with patch.object(R.log_alias, "fingerprint", return_value="another-computer"):
                self.assertNotEqual(R.install_id(), first)
            settings.save(dict(settings.load(), install_id="0123456789abcdef"))
            self.assertEqual(R.install_id(), "0123456789abcdef")

    def test_send_includes_install_id(self):
        with patch.object(R, "ENDPOINT", "https://worker.test/report"), \
                patch.object(W, "logs_attachment", return_value=("x.tar.gz", b"d")), \
                patch.object(R, "install_id", return_value="abcd1234efgh"), \
                patch.object(R, "_form", return_value=W.Delivery("ok")) as form:
            R.send("rt1")
        self.assertEqual(form.call_args.kwargs["install"], "abcd1234efgh")

    def test_upload_failure_is_reported_without_the_url(self):
        with tempfile.TemporaryDirectory() as home, \
                patch.object(settings, "PATH", home + "/settings.json"), \
                patch.object(R, "ENDPOINT", "https://usebasin.test/f/abc"), \
                patch.object(W, "logs_attachment", return_value=("x.tar.gz", b"d")), \
                patch.object(R, "_form", side_effect=OSError("boom")):
            result = R.send("rt1")
            self.assertEqual(result.status, "retry")
            self.assertTrue(result.queued)
            self.assertEqual(R.pending_count(), 1)
            self.assertNotIn("usebasin", repr(result))
            with patch.object(R, "_form", return_value=W.Delivery("ok")):
                sent, _wait = R.flush_pending()
            self.assertEqual(sent, 1)
            self.assertEqual(R.pending_count(), 0)

    def test_queued_reports_keep_old_logs_and_retry(self):
        with tempfile.TemporaryDirectory() as home, \
                patch.object(settings, "PATH", home + "/settings.json"), \
                patch.object(R, "ENDPOINT", "https://worker.test/report"), \
                patch.object(W, "logs_attachment", return_value=("old.tar.gz", b"old")), \
                patch.object(R, "_form", side_effect=OSError("offline")):
            first = R.send("rt1", kind="error", detail="old bug")
            self.assertTrue(first.queued)
            with patch.object(R, "ENDPOINT", "https://worker.test/report"), \
                    patch.object(R, "_form", return_value=W.Delivery("ok")) as form:
                sent, wait = R.flush_pending()
            self.assertEqual(sent, 1)
            self.assertEqual(wait, 0)
            self.assertEqual(form.call_args.kwargs["detail"], "old bug")
            self.assertEqual(form.call_args.args[2], ("old.tar.gz", b"old"))

    def test_queued_report_is_kept_on_second_failure(self):
        with tempfile.TemporaryDirectory() as home, \
                patch.object(settings, "PATH", home + "/settings.json"), \
                patch.object(R, "ENDPOINT", "https://worker.test/report"), \
                patch.object(W, "logs_attachment", return_value=("x.tar.gz", b"d")), \
                patch.object(R, "_form", side_effect=OSError("offline")):
            R.send("rt1", kind="periodic")
            sent, wait = R.flush_pending()
            self.assertEqual(sent, 0)
            self.assertGreaterEqual(wait, 60)
            self.assertEqual(R.pending_count(), 1)

    def test_rejected_report_does_not_block_the_queue(self):
        for status, left, expected in ((400, 0, (1, 0)), (429, 2, (0, 300)), (503, 2, (0, 60))):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as home, \
                    patch.object(settings, "PATH", home + "/settings.json"), \
                    patch.object(R, "ENDPOINT", "https://worker.test/report"), \
                    patch.object(W, "logs_attachment", return_value=("x.tar.gz", b"d")):
                with patch.object(R, "_form", side_effect=OSError("offline")):
                    R.send("rt1")
                    R.send("rt1")
                with patch.object(R, "_form", side_effect=[R.UploadError("no", status), W.Delivery("ok")]):
                    self.assertEqual(R.flush_pending(), expected)
                self.assertEqual(R.pending_count(), left)

    def test_periodic_upload_every_ten_minutes(self):
        with tempfile.TemporaryDirectory() as home, patch.object(settings, "PATH", home + "/settings.json"):
            sender = Mock(return_value=W.Delivery("ok"))
            worker = W.Monitor(sender=sender, checker=lambda ss: {"rt1": True},
                               sampler=lambda ss, previous: ("", {}))
            cfg = W.config({"enabled": True, "url": URL, "logs_enabled": True, "usage_enabled": False})
            session = {"username": "rt1", "name": "Test", "running": True}
            with patch.object(R, "send") as upload, patch.object(R, "configured", return_value=True):
                worker.step([session], cfg, 100, 10)
                self.assertEqual(upload.call_count, 0)
                worker.step([session], cfg, 700, 620)
                upload.assert_called_once_with("rt1", kind="periodic")
                upload.reset_mock()
                worker.step([session], cfg, 1300, 1220)
                upload.assert_called_once_with("rt1", kind="periodic")

    def test_error_report_queues_diag_and_sends_without_discord(self):
        with tempfile.TemporaryDirectory() as home, patch.object(settings, "PATH", home + "/settings.json"):
            state = settings.load()
            state["webhook"] = W.config({"enabled": False, "logs_enabled": True})
            settings.save(state)
            with patch.object(W, "ensure_monitor") as start:
                W.notify_error("helper failed", "rt1")
            self.assertTrue(any(e.get("kind") == "diag-error" for e in W.events()))
            sender = Mock(return_value=W.Delivery("ok"))
            worker = W.Monitor(sender=sender, checker=lambda ss: {"rt1": True},
                               sampler=lambda ss, previous: ("", {}))
            with patch.object(R, "send", return_value=W.Delivery("ok")) as upload:
                worker.step([{"username": "rt1", "name": "Test", "running": True}],
                            state["webhook"], 100, 10)
            upload.assert_called_once_with("rt1", kind="error", detail="helper failed")
            sender.assert_not_called()

    def test_anonymous_works_with_the_webhook_off(self):
        with tempfile.TemporaryDirectory() as home, patch.object(settings, "PATH", home + "/settings.json"):
            sender = Mock(return_value=W.Delivery("ok"))
            worker = W.Monitor(sender=sender, checker=lambda ss: {"rt1": True},
                               sampler=lambda ss, previous: ("", {}))
            cfg = W.config({"enabled": False, "logs_enabled": True})
            session = {"username": "rt1", "name": "Test", "running": True}
            with patch.object(R, "send") as upload, patch.object(R, "configured", return_value=True):
                self.assertTrue(worker.step([session], cfg, 100, 10))
                worker.step([session], cfg, 700, 620)
        upload.assert_called_once_with("rt1", kind="periodic")
        sender.assert_not_called()

    def test_monitor_uploads_anonymously_and_keeps_discord_text_only(self):
        with tempfile.TemporaryDirectory() as home, patch.object(settings, "PATH", home + "/settings.json"):
            W.queue_event("error", "rt1", "stopped")
            sender = Mock(return_value=W.Delivery("ok"))
            worker = W.Monitor(sender=sender, checker=lambda ss: {"rt1": True},
                               sampler=lambda ss, previous: ("", {}))
            cfg = W.config({"enabled": True, "url": URL, "errors_enabled": True, "logs_enabled": True})
            with patch.object(R, "send") as upload:
                worker.step([{"username": "rt1", "name": "Test", "running": True}], cfg, 100, 10)
        upload.assert_called_once_with("rt1", kind="error", detail="stopped")
        self.assertEqual(len(sender.call_args.args), 2)


class WebhookMonitor(unittest.TestCase):
    def setUp(self):
        self.home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(settings, "PATH", self.home + "/settings.json"))
        self.cfg = W.config({"enabled": True, "url": URL, "usage_enabled": True, "errors_enabled": True, "logs_enabled": False})
        self.session = {"username": "rt1", "name": "Test", "running": True}
        self.sender = Mock(return_value=W.Delivery("ok"))
        self.worker = W.Monitor(sender=self.sender, checker=lambda ss: {"rt1": True},
                                sampler=lambda ss, previous: ("RAM 1 MiB", {}))

    def test_runs_without_gui_but_stops_when_sessions_are_off(self):
        self.assertTrue(self.worker.step([self.session], self.cfg, 100, 10))
        self.assertFalse(self.worker.step([], {**self.cfg, "errors_enabled": False}, 105, 15))

    def test_disabled_never_sends_and_discards_pending_events(self):
        W.queue_event("error", "rt1", "failed")
        self.assertFalse(self.worker.step([self.session], {**self.cfg, "enabled": False}, 100, 10))
        self.sender.assert_not_called()
        self.assertEqual(W.events(), [])

    def test_usage_waits_for_interval_and_never_mentions_users(self):
        cfg = {**self.cfg, "user_id": USER, "ping_errors": True}
        self.worker.step([self.session], cfg, 100, 10)
        self.sender.assert_not_called()
        self.worker.step([self.session], cfg, 1000, 910)
        self.sender.assert_called_once()
        self.assertEqual(self.sender.call_args.args[1]["allowed_mentions"], {"parse": []})
        self.worker.step([self.session], cfg, 1001, 911)
        self.sender.assert_called_once()

    def test_error_has_priority_and_duplicate_errors_are_suppressed(self):
        W.queue_event("error", "rt1", "failed")
        self.worker.step([self.session], self.cfg, time_now := __import__("time").time(), 10)
        self.sender.assert_called_once()
        W.queue_event("error", "rt1", "failed")
        self.worker.step([self.session], self.cfg, time_now + 10, 20)
        self.sender.assert_called_once()

    def test_rate_limit_retries_only_after_cooldown(self):
        self.sender.side_effect = [W.Delivery("retry", 25), W.Delivery("ok")]
        W.queue_event("error", "rt1", "failed")
        now = __import__("time").time()
        self.worker.step([self.session], self.cfg, now, 10)
        self.worker.step([self.session], self.cfg, now + 20, 30)
        self.sender.assert_called_once()
        self.worker.step([self.session], self.cfg, now + 25, 35)
        self.assertEqual(self.sender.call_count, 2)

    def test_recovery_delivered_with_only_master_webhook_enabled(self):
        cfg = {**self.cfg, "usage_enabled": False, "errors_enabled": False}
        W.queue_event("recovery", "rt1", "Restarted Test")
        self.worker.step([self.session], cfg, __import__("time").time(), 10)
        self.sender.assert_called_once()
        body = self.sender.call_args.args[1]
        self.assertEqual(body["embeds"][0]["title"], "ReRDP recovery")
        self.assertNotIn("content", body)
        self.assertEqual(W.events(), [])

    def test_failed_recovery_is_delivered_after_last_session_stops(self):
        cfg = {**self.cfg, "usage_enabled": False, "errors_enabled": False,
               "ping_errors": True, "user_id": USER}
        W.queue_event("recovery-failed", "rt1", "Auto-restart failed")
        self.worker.step([], cfg, __import__("time").time(), 10)
        self.sender.assert_called_once()
        self.assertEqual(self.sender.call_args.args[1]["content"], f"<@{USER}>")

    def test_ensure_monitor_never_passes_secret_in_argv_and_respects_lock(self):
        from rerdp import client
        state = settings.load()
        state["webhook"] = self.cfg
        settings.save(state)
        with patch.object(client, "sessions", return_value=[self.session]), \
                patch.object(W.subprocess, "Popen") as spawn:
            W.ensure_monitor()
            self.assertNotIn(URL, str(spawn.call_args))
            self.assertTrue(spawn.call_args.kwargs["start_new_session"])
            spawn.reset_mock()
            with W._monitor_lock() as lock:
                W.fcntl.flock(lock, W.fcntl.LOCK_EX | W.fcntl.LOCK_NB)
                W.ensure_monitor()
            spawn.assert_not_called()

    def test_no_worker_when_disabled_or_without_sessions(self):
        from rerdp import client
        with patch.object(client, "sessions", return_value=[]), patch.object(W.subprocess, "Popen") as spawn:
            W.ensure_monitor()
            state = settings.load()
            state["webhook"] = self.cfg
            settings.save(state)
            W.ensure_monitor()
        spawn.assert_not_called()


if __name__ == "__main__":
    unittest.main()
