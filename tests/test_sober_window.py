"""Sober and Cordial titlebar policy: WM_CLASS matching, launcher lifetime, helper staging."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]


def load_policy():
    spec = importlib.util.spec_from_file_location("sober_window", ROOT / "src/rerdp/data/sober-window.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read(relpath):
    return (ROOT / relpath).read_text(encoding="utf-8")


class TitlebarWindow(unittest.TestCase):
    def test_exact_wm_class_match_for_sober_and_cordial(self):
        policy = load_policy()
        for value in (b"sober\0Sober\0", b"org.vinegarhq.Sober\0org.vinegarhq.Sober\0",
                      b"Cordial\0Cordial\0", b"cordial\0cordial\0",
                      b"io.github.luohoa97.Cordial\0io.github.luohoa97.Cordial\0"):
            self.assertTrue(policy.hides_titlebar(value), value)
        for value in (b"", b"terminal\0XTerm\0", b"sober-notes\0Editor\0",
                      b"cordial-notes\0Editor\0", b"ReRDP\0ReRDP\0",
                      b"SoBeR \0SoBeR \0", b"Cordial \0Cordial \0"):
            self.assertFalse(policy.hides_titlebar(value), value)

    def test_existing_windows_are_only_undecorated_for_managed_apps(self):
        policy = load_policy()
        x11 = Mock()
        x11.clients.return_value = [10, 20, 30]
        classes = {10: b"sober\0Sober\0", 20: b"terminal\0XTerm\0",
                   30: b"Cordial\0Cordial\0"}
        x11.window_class.side_effect = lambda wid: classes.get(wid, b"")
        watcher = policy.Watcher(x11)
        watcher.refresh()
        self.assertEqual({call.args[0] for call in x11.undecorate.call_args_list}, {10, 30})
        self.assertEqual(x11.undecorate.call_count, 2)
        x11.watch.assert_has_calls([unittest.mock.call(10), unittest.mock.call(20),
                                    unittest.mock.call(30)], any_order=True)

    def test_new_existing_late_class_and_reopened_windows(self):
        policy = load_policy()
        x11 = Mock()
        x11.clients.return_value = [10, 20, 30]
        classes = {10: b"sober\0Sober\0", 20: b"terminal\0XTerm\0",
                   30: b"Cordial\0Cordial\0"}
        x11.window_class.side_effect = lambda wid: classes.get(wid, b"")
        watcher = policy.Watcher(x11)

        watcher.refresh()
        self.assertEqual({call.args[0] for call in x11.undecorate.call_args_list}, {10, 30})
        self.assertEqual(x11.undecorate.call_count, 2)

        watcher.refresh()
        self.assertEqual(x11.undecorate.call_count, 2)

        classes[20] = b"org.vinegarhq.Sober\0org.vinegarhq.Sober\0"
        watcher.refresh()
        self.assertEqual(x11.undecorate.call_args_list[-1].args, (20,))

        x11.clients.return_value = []
        watcher.refresh()
        x11.clients.return_value = [10]
        watcher.refresh()
        self.assertEqual(sorted(call.args[0] for call in x11.undecorate.call_args_list),
                         [10, 10, 20, 30])

    def test_no_duplicate_titlebar_hint_for_a_still_window(self):
        policy = load_policy()
        for wm_class in (b"sober\0Sober\0", b"Cordial\0Cordial\0"):
            x11 = Mock()
            x11.clients.return_value = [10]
            x11.window_class.return_value = wm_class
            watcher = policy.Watcher(x11)
            for _ in range(10):
                watcher.refresh()
            self.assertEqual(x11.undecorate.call_count, 1)

    def test_launcher_stages_starts_and_cleans_up_policy(self):
        helper = read("src/rerdp/helper.py")
        launcher = read("src/rerdp/data/session-launcher.sh")
        self.assertIn("shutil.copyfile(SOBER_WINDOW_SRC, sober_window)", helper)
        self.assertIn('"RERDP_SOBER_WINDOW": sober_window', helper)
        self.assertIn('DISPLAY=$RERDP_DISPLAY XAUTHORITY=$XA python3 -I "$SOBER_WINDOW"', launcher)
        self.assertIn('if [ -f "$SOBER_WINDOW" ]; then', launcher)
        self.assertIn("trap cleanup_helpers EXIT", launcher)
        self.assertIn('kill "$SOBER_WINDOW_PID"', launcher)
        self.assertIn('wait "$SOBER_WINDOW_PID"', launcher)
        self.assertLess(launcher.index('python3 -I "$SOBER_WINDOW"'),
                        launcher.index('"${SESSION[@]}"; rc=$?'))

    def test_cleanup_trap_keeps_the_session_exit_status(self):
        launcher = read("src/rerdp/data/session-launcher.sh")
        cleanup = launcher[launcher.index("cleanup_helpers() {"):
                           launcher.index("trap cleanup_helpers EXIT")]
        self.assertNotIn("rc=", cleanup)
        self.assertNotIn("exit ", cleanup)
        self.assertNotIn("kill $KEEPALIVE", cleanup)
        self.assertNotIn("$XVNC", cleanup)

    def test_helper_tidy_removes_the_staged_policy(self):
        helper = read("src/rerdp/helper.py")
        tidy = helper[helper.index("def _tidy("):helper.index("def cmd_delete(")]
        self.assertIn('os.path.join(RUN_DIR, "sober-window.py")', tidy)

    def test_policy_does_not_guess_a_pixel_offset(self):
        policy = read("src/rerdp/data/sober-window.py")
        self.assertIn("_MOTIF_WM_HINTS", policy)
        self.assertIn('"WM_CLASS"', policy)
        for guess in ("TITLEBAR_HEIGHT", "frame_extents", "NET_FRAME_EXTENTS"):
            self.assertNotIn(guess, policy)


if __name__ == "__main__":
    unittest.main()
