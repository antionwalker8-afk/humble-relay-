"""Milestone 8 tests: real WebRTC video between two peers via the real relay.

Run: py -m pip install -r requirements_humble_relay.txt -r requirements_humble_companion_relay.txt
     py -m unittest -v test_humble_rtc.py

No screen or window is needed: the host shares a synthetic test pattern, which
exercises the same encode -> network -> decode path as a real screen.
"""
import asyncio
import json
import os
import subprocess
import sys
import time
import unittest
import urllib.request

import numpy as np
import websockets

from humble_rtc import (KEYBOARD_VK, RtcEngine, ScreenTrack, TestPatternGrabber, fit_size,
                        load_ice_servers)

HOST = "127.0.0.1"
PORT = 18766
WS_URL = f"ws://{HOST}:{PORT}/ws"


class RemoteKeyboardSafetyTests(unittest.TestCase):
    def test_keyboard_allowlist_contains_expected_keys_but_not_os_meta(self):
        self.assertIn("KeyW", KEYBOARD_VK)
        self.assertIn("ArrowLeft", KEYBOARD_VK)
        self.assertIn("ShiftLeft", KEYBOARD_VK)
        self.assertIn("F12", KEYBOARD_VK)
        self.assertNotIn("MetaLeft", KEYBOARD_VK)
        self.assertNotIn("PrintScreen", KEYBOARD_VK)

    def test_keyboard_permission_requires_approved_guest_and_windows_support(self):
        async def go():
            engine = RtcEngine(lambda p, d: None, ice_servers=[])
            events = []
            engine.on_event = events.append
            await engine.set_keyboard_allowed("not-approved", True)
            self.assertEqual(events[-1]["event"], "keyboard_error")
            engine._guests.add("approved")
            original = engine._keyboard_api
            engine._keyboard_api = staticmethod(lambda: None)
            try:
                await engine.set_keyboard_allowed("approved", True)
                self.assertEqual(events[-1]["event"], "keyboard_unavailable")
                self.assertNotIn("approved", engine._keyboard_allowed)
            finally:
                engine._keyboard_api = original
        asyncio.run(go())


class Client:
    """A relay client + RtcEngine wired together the way the Companion wires them."""

    def __init__(self, name):
        self.name = name
        self.ws = None
        self.token = self.peer_id = ""
        self.events, self.frames = [], []
        self.signals_in = []
        self.engine = RtcEngine(self._send_signal, on_frame=self.frames.append,
                                on_event=self.events.append, ice_servers=[])
        self.relay_msgs = asyncio.Queue()
        self._pump_task = None

    def _send_signal(self, peer, data):
        asyncio.ensure_future(self.ws.send(json.dumps(
            {"type": "signal", "token": self.token, "peer": peer, "data": data})))

    async def connect(self):
        self.ws = await websockets.connect(WS_URL)
        self._pump_task = asyncio.ensure_future(self._pump())

    async def _pump(self):
        try:
            async for raw in self.ws:
                msg = json.loads(raw)
                kind = msg.get("type")
                if kind == "signal":
                    self.signals_in.append(msg)
                    await self.engine.handle_signal(msg["peer"], msg["data"])
                elif kind == "participant_joined":
                    if msg.get("role") == "host":
                        self.engine.set_host(msg["peer"])
                    elif msg.get("role") == "guest":
                        await self.engine.guest_approved(msg["peer"])
                elif kind == "peer_left":
                    await self.engine.peer_left(msg["peer"])
                await self.relay_msgs.put(msg)
        except websockets.ConnectionClosed:
            pass

    async def expect(self, kind, timeout=5):
        deadline = time.monotonic() + timeout
        while True:
            msg = await asyncio.wait_for(self.relay_msgs.get(), max(0.05, deadline - time.monotonic()))
            if msg.get("type") == kind:
                return msg

    async def send(self, **payload):
        await self.ws.send(json.dumps(payload))

    async def wait_for(self, predicate, timeout=20, what="condition"):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return
            await asyncio.sleep(0.05)
        raise AssertionError(f"[{self.name}] timed out waiting for {what}. events={self.events[-6:]}")

    def event_names(self):
        return [e.get("event") for e in self.events]

    async def close(self):
        await self.engine.close_all()
        if self.ws:
            await self.ws.close()
        if self._pump_task:
            self._pump_task.cancel()


async def make_room():
    host = Client("host")
    await host.connect()
    await host.send(type="create", name="Host")
    created = await host.expect("created")
    host.token, host.peer_id, code = created["token"], created["peer_id"], created["code"]
    return host, code


async def add_guest(host, code, name):
    guest = Client(name)
    await guest.connect()
    await guest.send(type="join", code=code, name=name)
    waiting = await guest.expect("waiting_for_host")
    guest.token, guest.peer_id = waiting["token"], waiting["peer_id"]
    request = await host.expect("join_request")
    await host.send(type="approve", token=host.token, peer=request["peer"])
    await guest.expect("approved")
    await guest.expect("participant_joined")      # the host entry
    return guest


def dominant(frame):
    mean = frame.reshape(-1, 3).mean(axis=0)
    return ("red", "green", "blue")[int(np.argmax(mean))], mean


class RtcTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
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

    # ---- pure logic ------------------------------------------------------
    def test_fit_size_downscales_keeps_aspect_and_is_even(self):
        self.assertEqual(fit_size(3840, 2160, 1280, 720), (1280, 720))
        self.assertEqual(fit_size(1920, 1080, 1280, 720), (1280, 720))
        self.assertEqual(fit_size(640, 360, 1280, 720), (640, 360))   # never upscale
        w, h = fit_size(1001, 601, 1280, 720)
        self.assertEqual((w % 2, h % 2), (0, 0))
        w, h = fit_size(5120, 1440, 1280, 720)                        # ultrawide
        self.assertEqual(w, 1280)
        self.assertLessEqual(h, 720)

    def test_screen_track_scales_big_capture(self):
        async def go():
            class Big:
                async def grab(self):
                    return np.zeros((2160, 3840, 4), dtype=np.uint8)
            frame = await ScreenTrack(Big(), (1280, 720)).recv()
            return frame.width, frame.height
        self.assertEqual(asyncio.run(go()), (1280, 720))

    def test_ice_config_default_and_bad_file(self):
        import tempfile
        from pathlib import Path
        self.assertIn("stun:", load_ice_servers(Path("/definitely/missing.json"))[0].urls[0])
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "x.json"
            bad.write_text("{not json")
            self.assertIn("stun:", load_ice_servers(bad)[0].urls[0])   # falls back, no crash
            good = Path(d) / "ok.json"
            good.write_text(json.dumps([{"urls": ["turn:t.example:3478"], "username": "u", "credential": "p"}]))
            s = load_ice_servers(good)[0]
            self.assertEqual((s.username, s.credential), ("u", "p"))

    # ---- real WebRTC through the real relay -------------------------------
    def test_host_shares_and_guest_receives_video(self):
        async def go():
            host, code = await make_room()
            guest = await add_guest(host, code, "Guest")
            try:
                await host.expect("peer_approved")
                await host.expect("participant_joined")
                await host.engine.start_sharing(TestPatternGrabber(640, 360))
                await guest.wait_for(lambda: len(guest.frames) >= 5, what="5 video frames")
                name, mean = dominant(guest.frames[-1])
                self.assertEqual(guest.frames[-1].shape[2], 3)
                self.assertEqual(guest.frames[-1].shape[:2], (360, 640))
                self.assertIn(name, ("red", "green", "blue"))
                self.assertGreater(mean.max(), 150)          # strongly coloured, not black
                self.assertIn("viewing", guest.event_names())
                # the colour cycles, so over time we must see more than one colour
                await guest.wait_for(
                    lambda: len({dominant(f)[0] for f in guest.frames[-40:]}) >= 2,
                    what="colour change (live frames, not a frozen image)")
            finally:
                await host.close(); await guest.close()
        asyncio.run(go())

    def test_stop_sharing_notifies_guest_and_restart_works(self):
        async def go():
            host, code = await make_room()
            guest = await add_guest(host, code, "Guest")
            try:
                await host.engine.start_sharing(TestPatternGrabber())
                await guest.wait_for(lambda: len(guest.frames) >= 3, what="first stream")
                await host.engine.stop_sharing()
                await guest.wait_for(lambda: "share_stopped" in guest.event_names(), what="share_stopped notice")
                await guest.wait_for(lambda: "video_ended" in guest.event_names(), what="video_ended")
                self.assertFalse(host.engine.sharing)
                before = len(guest.frames)
                # share again: guest must accept the new offer from the same host
                await host.engine.start_sharing(TestPatternGrabber())
                await guest.wait_for(lambda: len(guest.frames) >= before + 3, what="second stream")
            finally:
                await host.close(); await guest.close()
        asyncio.run(go())

    def test_late_joiner_and_two_viewers_at_once(self):
        async def go():
            host, code = await make_room()
            g1 = await add_guest(host, code, "One")
            g2 = None
            try:
                await host.engine.start_sharing(TestPatternGrabber())
                await g1.wait_for(lambda: len(g1.frames) >= 3, what="g1 frames")
                g2 = await add_guest(host, code, "Two")      # approved AFTER sharing began
                await g2.wait_for(lambda: len(g2.frames) >= 3, what="late joiner frames")
                n1 = len(g1.frames)
                await g1.wait_for(lambda: len(g1.frames) >= n1 + 3, what="g1 still receiving")
            finally:
                await host.close(); await g1.close()
                if g2:
                    await g2.close()
        asyncio.run(go())

    def test_host_cleans_up_when_guest_leaves(self):
        async def go():
            host, code = await make_room()
            guest = await add_guest(host, code, "Guest")
            try:
                await host.engine.start_sharing(TestPatternGrabber())
                await guest.wait_for(lambda: len(guest.frames) >= 2, what="frames")
                self.assertIn(guest.peer_id, host.engine._pcs)
                await guest.ws.close()                           # abrupt disconnect
                await host.wait_for(lambda: guest.peer_id not in host.engine._pcs, what="peer connection cleanup")
                self.assertTrue(host.engine.sharing)             # host keeps sharing for others
            finally:
                await host.close(); await guest.close()
        asyncio.run(go())

    def test_sharing_with_nobody_then_guest_arrives(self):
        async def go():
            host, code = await make_room()
            guest = None
            try:
                await host.engine.start_sharing(TestPatternGrabber())   # no guests yet
                await asyncio.sleep(0.3)
                guest = await add_guest(host, code, "Guest")
                await guest.wait_for(lambda: len(guest.frames) >= 3, what="frames after arrival")
            finally:
                await host.close()
                if guest:
                    await guest.close()
        asyncio.run(go())

    # ---- security --------------------------------------------------------
    def test_guest_ignores_offer_from_anyone_but_host(self):
        async def go():
            engine = RtcEngine(lambda p, d: None, ice_servers=[])
            events = []
            engine.on_event = events.append
            engine.set_host("HOST_PEER")
            await engine.handle_signal("SOMEONE_ELSE", {"description": {"type": "offer", "sdp": "v=0\r\n"}})
            self.assertEqual(engine._pcs, {})
            self.assertEqual(events[-1]["event"], "ignored_signal")
            self.assertEqual(events[-1]["reason"], "offer_not_from_host")
        asyncio.run(go())

    def test_guest_without_known_host_ignores_all_offers(self):
        async def go():
            engine = RtcEngine(lambda p, d: None, ice_servers=[])
            events = []
            engine.on_event = events.append
            await engine.handle_signal("ANY", {"description": {"type": "offer", "sdp": "v=0\r\n"}})
            self.assertEqual(engine._pcs, {})
            self.assertEqual(events[-1]["event"], "ignored_signal")
        asyncio.run(go())

    def test_host_ignores_unsolicited_answer(self):
        async def go():
            engine = RtcEngine(lambda p, d: None, ice_servers=[])
            events = []
            engine.on_event = events.append
            await engine.handle_signal("STRANGER", {"description": {"type": "answer", "sdp": "v=0\r\n"}})
            self.assertEqual(engine._pcs, {})
            self.assertEqual(events[-1]["reason"], "unexpected_answer")
        asyncio.run(go())

    def test_malformed_signal_data_does_not_crash(self):
        async def go():
            engine = RtcEngine(lambda p, d: None, ice_servers=[])
            engine.set_host("H")
            for junk in ({}, {"description": "x"}, {"description": {"type": "offer"}},
                         {"description": {"type": "offer", "sdp": 5}}, {"candidate": 7}, None):
                await engine.handle_signal("H", junk)
            await engine.handle_signal("H", {"description": {"type": "offer", "sdp": "garbage"}})  # bad SDP
        asyncio.run(go())


if __name__ == "__main__":
    unittest.main(verbosity=2)
