"""Detection for the Cordial software-rendering option."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from rerdp import client  # noqa: E402


class AmdDetect(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def card(self, name, vendor, vram):
        device = self.root / name / "device"
        device.mkdir(parents=True)
        (device / "vendor").write_text(vendor + "\n")
        (device / "mem_info_vram_total").write_text(f"{vram}\n")

    def test_only_a_discrete_amd_gpu_enables_the_option(self):
        self.assertFalse(client.discrete_amd(self.root))
        self.card("card0", "0x10de", 8 << 30)
        self.assertFalse(client.discrete_amd(self.root))
        self.card("card1", "0x1002", 512 << 20)
        self.assertFalse(client.discrete_amd(self.root), "integrated AMD must not enable it")
        self.card("card2", "0x1002", 8 << 30)
        self.assertTrue(client.discrete_amd(self.root))

    def test_missing_files_are_ignored(self):
        (self.root / "card0" / "device").mkdir(parents=True)
        self.assertFalse(client.discrete_amd(self.root))


if __name__ == "__main__":
    unittest.main()
