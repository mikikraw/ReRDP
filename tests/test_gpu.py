"""Per-session game GPU selection: env mapping, persistence and start plumbing."""
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import mock_open, patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from rerdp import client, helper, settings  # noqa: E402


def sysfs(vendor, device, driver):
    table = {
        "/sys/class/drm/renderD129/device/vendor": vendor + "\n",
        "/sys/class/drm/renderD129/device/device": device + "\n",
    }

    def fake_open(path, *a, **k):
        if path in table:
            return mock_open(read_data=table[path])(path, *a, **k)
        raise FileNotFoundError(path)

    return patch("builtins.open", fake_open), \
        patch("os.readlink", return_value=f"/sys/bus/pci/drivers/{driver}")


class GameGpu(unittest.TestCase):
    def test_auto_sets_nothing(self):
        self.assertEqual(helper.game_gpu_env("auto"), {})

    def test_nvidia_sets_only_the_vulkan_device(self):
        opened, linked = sysfs("0x10de", "0x2786", "nvidia")
        with opened, linked:
            env = helper.game_gpu_env("/dev/dri/renderD129")
        self.assertEqual(env, {"MESA_VK_DEVICE_SELECT": "10de:2786"})

    def test_a_non_nvidia_gpu_also_only_pins_vulkan(self):
        opened, linked = sysfs("0x1002", "0x164e", "amdgpu")
        with opened, linked:
            env = helper.game_gpu_env("/dev/dri/renderD129")
        self.assertEqual(env, {"MESA_VK_DEVICE_SELECT": "1002:164e"})

    def test_a_missing_node_is_ignored(self):
        with patch("builtins.open", side_effect=FileNotFoundError):
            self.assertEqual(helper.game_gpu_env("/dev/dri/renderD999"), {})

    def test_choice_is_persisted_per_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(settings, "PATH", str(pathlib.Path(tmp) / "settings.json")):
                self.assertEqual(client.game_gpu("rerdp1"), "auto")
                client.set_game_gpu("rerdp1", "/dev/dri/renderD129")
                self.assertEqual(client.game_gpu("rerdp1"), "/dev/dri/renderD129")
                self.assertEqual(client.game_gpu("rerdp2"), "auto")

    def test_the_server_never_follows_the_game_gpu(self):
        source = (ROOT / "src" / "rerdp" / "helper.py").read_text()
        self.assertNotIn('env["RERDP_RENDERNODE"] = game_gpu', source)

    def test_nvidia_is_offered_and_routed_to_game_gpu_not_xvnc(self):
        source = (ROOT / "src" / "rerdp" / "gui.py").read_text()
        self.assertIn("server_nodes = list(self.nodes)", source)
        self.assertIn("server_nodes = list(nodes)", source)
        with patch("os.readlink", return_value="/sys/bus/pci/drivers/nvidia"):
            self.assertEqual(helper.session_gpu_plan("/dev/dri/renderD129", "auto"),
                             ("auto", "/dev/dri/renderD129"))
        with patch("os.readlink", return_value="/sys/bus/pci/drivers/amdgpu"):
            self.assertEqual(helper.session_gpu_plan("/dev/dri/renderD128", "auto"),
                             ("/dev/dri/renderD128", "auto"))

    def test_mixed_gpus_use_one_gpu_for_xvnc_and_games(self):
        amd, nv = "/dev/dri/renderD128", "/dev/dri/renderD129"
        def link(path):
            return "/drivers/" + ("nvidia" if "renderD129" in path else "amdgpu")
        with patch("os.readlink", side_effect=link):
            with patch("glob.glob", return_value=[amd, nv]):
                self.assertEqual(helper.session_gpu_plan("auto", "auto"), (nv, nv))
                self.assertEqual(helper.session_gpu_plan(amd, nv), (nv, nv))
                self.assertEqual(helper.session_gpu_plan(nv, "auto"), (nv, nv))
                self.assertEqual(helper.session_gpu_plan("auto", amd), (amd, amd))
                self.assertEqual(helper.session_gpu_plan("off", nv), ("off", nv))
            for only in (amd, nv):
                with patch("glob.glob", return_value=[only]):
                    self.assertEqual(helper.session_gpu_plan("auto", "auto"), ("auto", "auto"))

    def test_session_user_is_added_to_gpu_groups(self):
        import types
        with patch("glob.glob", return_value=["/dev/dri/renderD128", "/dev/dri/card1"]), \
                patch.object(helper, "_group_exists", return_value=True), \
                patch("os.getgrouplist", return_value=[1001]), \
                patch("grp.getgrgid", return_value=types.SimpleNamespace(gr_name="rerdp1")), \
                patch.object(helper, "run") as run:
            helper._ensure_gpu_groups("rerdp1", 1001)
        cmds = [call.args[0] for call in run.call_args_list]
        self.assertIn(["usermod", "-aG", "video", "rerdp1"], cmds)
        self.assertIn(["usermod", "-aG", "render", "rerdp1"], cmds)

    def test_session_account_gets_no_mount_group(self):
        import types
        with patch.object(helper, "_group_exists", return_value=True), \
                patch("pwd.getpwnam", return_value=types.SimpleNamespace(pw_gid=1001)), \
                patch("os.getgrouplist", return_value=[1001]), \
                patch("grp.getgrgid", return_value=types.SimpleNamespace(gr_name="rerdp1")), \
                patch.object(helper, "run") as run:
            helper._ensure_session_group("rerdp1")
        cmds = [call.args[0] for call in run.call_args_list]
        self.assertIn(["usermod", "-aG", "rerdp-sessions", "rerdp1"], cmds)
        rule = (ROOT / "data" / "50-rerdp-sessions.rules").read_text()
        self.assertIn("org.freedesktop.udisks2.", rule)
        self.assertIn("rerdp-sessions", rule)

    def test_start_passes_the_choice_to_the_helper(self):
        with patch.object(client, "call", return_value={}) as call, \
                patch.object(client, "push_autostart"), \
                patch("rerdp.webhook.ensure_monitor"), \
                patch.object(client, "gpu_mode", return_value="auto"), \
                patch.object(client, "game_gpu", return_value="/dev/dri/renderD129"):
            client.start("rerdp1")
        args = call.call_args[0]
        self.assertIn("--game-gpu", args)
        self.assertEqual(args[args.index("--game-gpu") + 1], "/dev/dri/renderD129")


if __name__ == "__main__":
    unittest.main()
