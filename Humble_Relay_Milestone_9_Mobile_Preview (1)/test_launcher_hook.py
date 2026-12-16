"""Tests the launcher's "Open Internet Rooms" button on the real Friends page.

A temporary copy of launcher.py is imported next to a STUB companion script, so nothing
real is launched. Runs headless.

Run: py -m unittest -v test_launcher_hook.py
"""
import importlib.util
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

HERE = Path(__file__).resolve().parent
STUB = 'import os, time\nopen(os.environ["HUMBLE_STUB_MARKER"], "w").write("launched")\ntime.sleep(2)\n'


def load_launcher(folder: Path, appdata: Path):
    os.environ["APPDATA"] = str(appdata)
    spec = importlib.util.spec_from_file_location("launcher_under_test", folder / "launcher.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["launcher_under_test"] = mod
    spec.loader.exec_module(mod)
    return mod


class LauncherHook(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        shutil.copy(HERE / "launcher.py", self.tmp / "launcher.py")
        self.marker = self.tmp / "marker.txt"
        os.environ["HUMBLE_STUB_MARKER"] = str(self.marker)

    def tearDown(self):
        sys.modules.pop("launcher_under_test", None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_missing_companion_gives_clear_message(self):
        mod = load_launcher(self.tmp, self.tmp / "appdata")
        path, kind = mod.find_relay_companion()
        self.assertIsNone(path)
        proc, msg = mod.launch_relay_companion()
        self.assertIsNone(proc)
        self.assertIn("same folder", msg)

    def test_button_on_friends_page_launches_companion_once(self):
        (self.tmp / "HumbleRelayCompanion.py").write_text(STUB)
        mod = load_launcher(self.tmp, self.tmp / "appdata")
        from PyQt6.QtWidgets import QApplication, QLabel
        app = QApplication.instance() or QApplication([])

        class FakeWindow:
            games = []
            status = QLabel()

        page = mod.FriendsPage(FakeWindow())
        self.assertEqual(page.inet_btn.text(), "Open Internet Rooms")
        page.inet_btn.click()
        deadline = time.time() + 10
        while not self.marker.exists() and time.time() < deadline:
            app.processEvents()
            time.sleep(0.05)
        self.assertTrue(self.marker.exists(), "the companion process never started")
        self.assertIn("Opened", FakeWindow.status.text())
        page.inet_btn.click()                       # still running -> no second window
        self.assertIn("already open", FakeWindow.status.text())
        page._relay_proc.wait(timeout=10)


if __name__ == "__main__":
    unittest.main(verbosity=2)
