"""End-to-end test of the real Companion windows (host + friend) against the real relay.

Runs headless (Qt 'offscreen'). The host shares a synthetic test pattern instead of
a real monitor, so no display is required, but every other code path is the real one:
buttons, confirmation dialog, relay messages, WebRTC, decoding, preview widget.

Run: py -m unittest -v test_companion_e2e.py
"""
import os
import subprocess
import sys
import time
import unittest
import urllib.request

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PyQt6.QtWidgets import QApplication
    import HumbleRelayCompanion as companion
    IMPORT_ERROR = "" if companion.RtcRunner else companion.RTC_ERROR
except Exception as exc:  # pragma: no cover
    companion, IMPORT_ERROR = None, str(exc)

HOST, PORT = "127.0.0.1", 18768


@unittest.skipIf(IMPORT_ERROR, f"Qt/WebRTC not available: {IMPORT_ERROR}")
class CompanionEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        env = os.environ.copy()
        env.update({"HUMBLE_BIND": HOST, "HUMBLE_PORT": str(PORT), "PORT": str(PORT)})
        cls.server = subprocess.Popen(
            [sys.executable, "humble_relay_server.py"],
            cwd=os.path.dirname(os.path.abspath(__file__)),
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.time() + 12
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"http://{HOST}:{PORT}/health", timeout=0.5):
                    return
            except Exception:
                time.sleep(0.15)
        cls.server.terminate()
        raise RuntimeError("relay did not start")

    @classmethod
    def tearDownClass(cls):
        cls.server.terminate()
        try:
            cls.server.wait(timeout=4)
        except subprocess.TimeoutExpired:
            cls.server.kill()

    def pump(self, predicate, what, timeout=25):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(0.02)
        self.fail(f"timed out waiting for: {what}\n host status: {self.host.status.text()!r}"
                  f"\n guest status: {self.guest.status.text()!r}")

    def test_full_flow_two_windows(self):
        from humble_rtc import TestPatternGrabber
        self.host, self.guest = companion.MainWindow(), companion.MainWindow()
        host, guest = self.host, self.guest
        host.name.setText("Hosty")
        guest.name.setText("Friendo")
        for w in (host, guest):
            w.server.setText(f"ws://{HOST}:{PORT}")
            w.connect_relay()
        self.pump(lambda: host.connected_ok and guest.connected_ok, "both connected to relay")

        # Share is not offered before a room exists, and never to a guest.
        self.assertFalse(host.share_btn.isEnabled())

        host.create_room()
        self.pump(lambda: host.token and len(host.code.text()) == 6, "room created")
        self.assertTrue(host.share_btn.isEnabled())

        guest.code.setText(host.code.text())
        guest.join_room()
        self.pump(lambda: host.requests.count() == 1, "join request visible to host")
        self.assertFalse(guest.share_btn.isEnabled())

        # Declining the confirmation must share nothing.
        host.confirm_share = lambda: False
        host.start_share()
        self.app.processEvents()
        self.assertFalse(host._sharing)
        self.assertFalse(host.rtc.sharing)
        self.assertIn("nothing was shared", host.status.text())

        # Approve the friend.
        host.requests.setCurrentRow(0)
        host.decide_request(True)
        self.pump(lambda: guest.host_peer and "Friendo" in [n for n, _ in host.participants.values()],
                  "guest approved + host sees participant")
        self.assertNotEqual(guest.host_peer, guest.peer_id)   # own id is not overwritten by host's
        self.assertTrue(guest.share_btn.isHidden())            # friends get no share controls
        self.assertFalse(host.share_btn.isHidden())
        code_before = host.code.text()
        host.create_room()                                     # a 2nd room mid-session is refused
        self.app.processEvents()
        self.assertIn("already in a room", host.status.text())
        self.assertEqual(host.code.text(), code_before)

        # Confirm and share.
        asked = []
        host.confirm_share = lambda: (asked.append(1), True)[1]
        host.make_grabber = lambda: TestPatternGrabber(640, 360)
        host.start_share()
        self.assertEqual(len(asked), 1)
        self.pump(lambda: guest.preview.has_video(), "live video in the guest's preview")
        self.assertIn("SHARING", host.windowTitle())
        self.assertTrue(host.stop_share_btn.isEnabled())
        self.assertFalse(host.share_btn.isEnabled())

        pix = guest.preview.pixmap()
        self.assertFalse(pix.isNull())
        image = pix.toImage()
        rgb = [image.pixelColor(image.width() // 2, image.height() // 2).getRgb()[:3]]
        self.assertGreater(max(rgb[0]), 150, f"preview looks blank: {rgb}")   # a strong test-pattern colour
        self.assertIn("Watching", guest.status.text())

        # The host's own window does not mirror the stream.
        self.assertFalse(host.preview.has_video())

        # Stop sharing: both sides update.
        host.stop_share()
        self.pump(lambda: not host._sharing, "host UI reset")
        self.pump(lambda: not guest.preview.has_video(), "guest preview cleared")
        self.pump(lambda: "stopped sharing" in guest.status.text() or "not sharing" in guest.preview.text(),
                  "guest told host stopped")
        self.assertNotIn("SHARING", host.windowTitle())
        self.assertTrue(host.share_btn.isEnabled())

        # Friend leaves; host list updates.
        guest.leave()
        self.pump(lambda: not any(r == "guest" for _, r in host.participants.values()), "host sees friend leave")

        for w in (host, guest):
            w.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
