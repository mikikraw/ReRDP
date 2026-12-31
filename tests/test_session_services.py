"""Exercise portal session setup with fake commands; never open a display or browser."""
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import unittest

LAUNCHER = Path(__file__).resolve().parents[1] / "src/rerdp/data/session-launcher.sh"


class SessionServices(unittest.TestCase):
    def run_launcher(self, *, shared_bus=True, active=False, activation_status=0,
                     service_status=0, desktop_status=0):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bindir = root / "bin"
            bindir.mkdir()
            runtime = root / "runtime"
            runtime.mkdir()
            config = root / ".config/rerdp"
            config.mkdir(parents=True)
            (config / ".xfce-compositor-restored").touch()
            commands = {
                "Xvnc": 'if [ "$1" = "-help" ]; then exit 0; fi\nexec sleep 30\n',
                "xauth": "exit 0\n",
                "mcookie": "echo deadbeef\n",
                "xdpyinfo": "exit 0\n",
                "python3": "exit 0\n",
                "xfce4-session": (
                    'printf "desktop %s %s %s %s\\n" "$DISPLAY" "$XAUTHORITY" '
                    '"$XDG_CURRENT_DESKTOP" "${WAYLAND_DISPLAY-unset}" >> "$EVENTS"\n'
                    'exit "$DESKTOP_STATUS"\n'),
                "dbus-run-session": 'shift\nexec "$@"\n',
                "dbus-update-activation-environment": (
                    'printf "activation %s\\n" "$*" >> "$EVENTS"\n'
                    'exit "$ACTIVATION_STATUS"\n'),
                "systemctl": (
                    'printf "systemctl %s\\n" "$*" >> "$EVENTS"\n'
                    'case "$*" in *is-active*) exit "$TARGET_STATUS";; esac\n'),
                "systemd-run": (
                    'printf "systemd-run %s\\n" "$*" >> "$EVENTS"\n'
                    'exit "$SERVICE_STATUS"\n'),
            }
            for name, body in commands.items():
                path = bindir / name
                path.write_text("#!/bin/sh\n" + body)
                path.chmod(0o755)
            events = root / "events"
            events.touch()
            env = {
                "PATH": str(bindir) + os.pathsep + os.environ["PATH"],
                "HOME": str(root), "XDG_RUNTIME_DIR": str(runtime),
                "WAYLAND_DISPLAY": "unrelated-host-wayland",
                "RERDP_DISPLAY": ":199", "RERDP_SOCK": str(root / "vnc.sock"),
                "RERDP_DESKTOP": "xfce", "EVENTS": str(events),
                "TARGET_STATUS": "0" if active else "3",
                "ACTIVATION_STATUS": str(activation_status),
                "SERVICE_STATUS": str(service_status),
                "DESKTOP_STATUS": str(desktop_status),
            }
            with socket.socket(socket.AF_UNIX) as bus:
                if shared_bus:
                    bus.bind(str(runtime / "bus"))
                result = subprocess.run(["bash", str(LAUNCHER)], env=env,
                                        capture_output=True, text=True, timeout=15)
            return result, events.read_text().splitlines()

    def test_imports_display_before_starting_graphical_session_and_desktop(self):
        result, events = self.run_launcher()
        self.assertEqual(result.returncode, 0, result.stderr)
        activation = next(line for line in events if line.startswith("activation "))
        self.assertEqual(activation, "activation --systemd DISPLAY XAUTHORITY "
                         "XDG_CURRENT_DESKTOP XDG_SESSION_TYPE WAYLAND_DISPLAY=")
        start = next(line for line in events if line.startswith("systemd-run "))
        self.assertIn("--user", start)
        self.assertIn("--property=BindsTo=graphical-session.target", start)
        self.assertIn("--property=Before=graphical-session.target", start)
        self.assertIn("--property=Type=oneshot", start)
        self.assertIn("--remain-after-exit", start)
        desktop = next(line for line in events if line.startswith("desktop "))
        self.assertTrue(desktop.startswith("desktop :199 "))
        self.assertTrue(desktop.endswith(" XFCE unset"))
        self.assertLess(events.index(activation), events.index(start))
        self.assertLess(events.index(start), events.index(desktop))
        self.assertIn("systemctl --user stop rerdp-graphical-session.service", events)

    def test_existing_graphical_session_is_not_owned_or_stopped(self):
        result, events = self.run_launcher(active=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(any(line.startswith("activation ") for line in events))
        self.assertFalse(any(line.startswith("systemd-run ") for line in events))
        self.assertFalse(any(" stop " in line for line in events))

    def test_failed_activation_does_not_start_services_or_block_desktop(self):
        result, events = self.run_launcher(activation_status=1)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(any(line.startswith("desktop ") for line in events))
        self.assertFalse(any(line.startswith("systemd-run ") for line in events))
        self.assertIn("activation environment", result.stderr)

    def test_service_failure_does_not_block_desktop(self):
        result, events = self.run_launcher(service_status=1)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(any(line.startswith("desktop ") for line in events))
        self.assertIn("graphical session services", result.stderr)

    def test_cleanup_keeps_desktop_exit_status(self):
        result, events = self.run_launcher(desktop_status=7)
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertIn("systemctl --user stop rerdp-graphical-session.service", events)

    def test_private_bus_does_not_change_the_user_manager(self):
        result, events = self.run_launcher(shared_bus=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(any(line.startswith("desktop ") for line in events))
        self.assertFalse(any(line.startswith(("systemctl ", "systemd-run ", "activation "))
                             for line in events))


if __name__ == "__main__":
    unittest.main()
