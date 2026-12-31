"""Recovery policy tests; no helpers, desktop sessions or network requests."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from rerdp import recovery, settings, webhook


def session(running, user="rerdp1"):
    return {"username": user, "name": "Test", "running": running}


class RecoveryTests(unittest.TestCase):
    def test_only_observed_unexpected_exit_triggers_recovery(self):
        policy = recovery.Policy()
        self.assertEqual(policy.update([session(False)], True, 0), [])
        policy.update([session(True)], True, 1)
        self.assertEqual(policy.update([session(False)], True, 2), [("rerdp1", True)])
        self.assertEqual(policy.update([session(False)], True, 3), [])

    def test_disabled_and_intentional_stop_do_not_restart(self):
        policy = recovery.Policy()
        policy.update([session(True)], True, 0)
        policy.suppress("rerdp1")
        self.assertEqual(policy.update([session(False)], True, 1), [])
        policy.update([session(True)], True, 2)
        self.assertEqual(policy.update([session(False)], False, 3), [])

    def test_busy_operations_and_deleted_accounts_do_not_restart(self):
        policy = recovery.Policy()
        policy.update([session(True)], True, 0)
        self.assertEqual(policy.update([session(False)], True, 1, {"rerdp1"}), [])
        policy.update([session(True)], True, 2)
        self.assertEqual(policy.update([], True, 3), [])

    def test_stale_running_sample_after_stop_cannot_rearm_recovery(self):
        policy = recovery.Policy()
        policy.update([session(True)], True, 0)
        policy.suppress("rerdp1")
        policy.update([session(True)], True, 1, {"rerdp1"})
        self.assertEqual(policy.update([session(False)], True, 2), [])
        policy.arm("rerdp1")
        policy.update([session(True)], True, 3)
        self.assertEqual(policy.update([session(False)], True, 4), [("rerdp1", True)])

    def test_three_restarts_per_ten_minutes_then_one_limit_notice(self):
        policy = recovery.Policy()
        for n in range(4):
            policy.update([session(True)], True, n * 2)
            self.assertEqual(policy.update([session(False)], True, n * 2 + 1),
                             [("rerdp1", n < 3)])
        self.assertEqual(policy.update([session(False)], True, 9), [])
        policy.update([session(True)], True, 610)
        self.assertEqual(policy.update([session(False)], True, 611), [("rerdp1", True)])

    def test_default_off_strict_boolean_and_persistence(self):
        with tempfile.TemporaryDirectory() as home, patch.object(settings, "PATH", home + "/settings.json"):
            self.assertFalse(settings.load()["auto_restart"])
            self.assertFalse(settings.load()["revo_f1_after_restart"])
            Path(settings.PATH).write_text(json.dumps({"auto_restart": "yes", "revo_f1_after_restart": "yes"}))
            self.assertFalse(settings.load()["auto_restart"])
            self.assertFalse(settings.load()["revo_f1_after_restart"])
            state = settings.load()
            state["auto_restart"] = True
            state["revo_f1_after_restart"] = True
            settings.save(state)
            self.assertTrue(settings.load()["auto_restart"])
            self.assertTrue(settings.load()["revo_f1_after_restart"])

    def test_auto_restart_f1_flag_only_when_enabled(self):
        from rerdp import client
        with tempfile.TemporaryDirectory() as home, patch.object(settings, "PATH", home + "/settings.json"):
            state = settings.load()
            state["revo_f1_after_restart"] = True
            settings.save(state)
            with patch.object(client, "push_autostart"), \
                    patch.object(client, "gpu_mode", return_value="auto"), \
                    patch.object(client, "game_gpu", return_value="auto"), \
                    patch.object(client, "call", return_value={"ok": True}) as call, \
                    patch("rerdp.webhook.ensure_monitor"):
                client.start("rerdp1", auto_restarted=True)
                self.assertIn("--revo-f1", call.call_args.args)
                call.reset_mock()
                client.start("rerdp1")
                self.assertNotIn("--revo-f1", call.call_args.args)
                self.assertNotIn("--nvidia-fast-present", call.call_args.args)
                settings.save(dict(settings.load(), nvidia_fast_present=True))
                client.start("rt1")
                self.assertIn("--nvidia-fast-present", call.call_args.args)

    def test_recovery_notice_requires_master_webhook_switch(self):
        for enabled in (False, True):
            with patch.object(settings, "load", return_value={"webhook": {"enabled": enabled}}), \
                    patch.object(webhook, "queue_event") as queue, \
                    patch.object(webhook, "ensure_monitor"):
                webhook.notify_recovery("rerdp1", "Restarted Test")
                self.assertEqual(queue.call_count, int(enabled))


if __name__ == "__main__":
    unittest.main()
