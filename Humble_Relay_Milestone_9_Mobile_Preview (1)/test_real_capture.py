"""OPTIONAL: tests the REAL screen-capture path (mss -> WebRTC -> decoded frames).

It briefly paints a full-screen red window on your primary monitor, so it only runs
when you ask for it:

    Windows (PowerShell):  $env:HUMBLE_REAL_CAPTURE_TEST="1"; py -m unittest -v test_real_capture.py
    Linux (virtual screen): xvfb-run -a -s "-screen 0 1280x720x24" env QT_QPA_PLATFORM=xcb \\
                              HUMBLE_REAL_CAPTURE_TEST=1 python -m unittest -v test_real_capture.py
"""
import asyncio
import os
import time
import unittest

import numpy as np

ENABLED = os.environ.get("HUMBLE_REAL_CAPTURE_TEST") == "1"


@unittest.skipUnless(ENABLED, "set HUMBLE_REAL_CAPTURE_TEST=1 to run (it flashes your screen red)")
class RealCapture(unittest.TestCase):
    def test_real_monitor_reaches_guest_as_video(self):
        from PyQt6.QtCore import Qt
        from PyQt6.QtWidgets import QApplication, QWidget
        from humble_rtc import MssGrabber, RtcEngine

        app = QApplication.instance() or QApplication([])
        win = QWidget()
        win.setStyleSheet("background:#ff0000")
        win.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        win.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        screen = app.primaryScreen().geometry()
        win.setGeometry(screen)
        win.show()
        for _ in range(40):
            app.processEvents()
            time.sleep(0.03)

        frames = []

        async def go():
            host = RtcEngine(lambda p, d: asyncio.ensure_future(guest.handle_signal("HOST", d)), ice_servers=[])
            guest = RtcEngine(lambda p, d: asyncio.ensure_future(host.handle_signal("GUEST", d)),
                              on_frame=frames.append, ice_servers=[])
            guest.set_host("HOST")
            await host.guest_approved("GUEST")
            await host.start_sharing(MssGrabber(1))
            deadline = time.monotonic() + 20
            while len(frames) < 5 and time.monotonic() < deadline:
                await asyncio.sleep(0.05)
            await host.stop_sharing()
            await guest.close_all()
            await host.close_all()

        try:
            asyncio.run(go())
        finally:
            win.close()
        self.assertGreaterEqual(len(frames), 5, "no video frames arrived from the real screen")
        last = frames[-1]
        self.assertLessEqual(last.shape[1], 1280)
        self.assertLessEqual(last.shape[0], 720)
        r, g, b = last.reshape(-1, 3).mean(axis=0)
        self.assertGreater(r, 180, f"screen was red but frame mean RGB is {(r, g, b)}")
        self.assertLess(max(g, b), 80)


if __name__ == "__main__":
    unittest.main(verbosity=2)
