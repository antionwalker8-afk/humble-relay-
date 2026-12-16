"""End-to-end smoke tests for the Humble private room/signaling server.

Run: py -m pip install -r requirements_humble_relay.txt
     py -m unittest -v test_humble_relay.py
"""
import asyncio
import json
import os
import subprocess
import sys
import time
import unittest
import urllib.request

import websockets

HOST = "127.0.0.1"
PORT = 18765
BASE = f"http://{HOST}:{PORT}"
WS_URL = f"ws://{HOST}:{PORT}/ws"


class RelaySmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        env = os.environ.copy()
        env.update({"HUMBLE_BIND": HOST, "HUMBLE_PORT": str(PORT), "PORT": str(PORT)})
        cls.server = subprocess.Popen(
            [sys.executable, "humble_relay_server.py"],
            cwd=os.path.dirname(os.path.abspath(__file__)),
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        deadline = time.time() + 12
        while time.time() < deadline:
            if cls.server.poll() is not None:
                raise RuntimeError("Relay server exited before becoming ready")
            try:
                with urllib.request.urlopen(BASE + "/health", timeout=0.5) as response:
                    if json.loads(response.read()).get("ok"):
                        return
            except Exception:
                time.sleep(0.15)
        cls.server.terminate()
        raise RuntimeError("Relay server did not become ready")

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, "server", None) and cls.server.poll() is None:
            cls.server.terminate()
            try:
                cls.server.wait(timeout=4)
            except subprocess.TimeoutExpired:
                cls.server.kill()

    def test_mobile_page_and_ice_configuration_are_served(self):
        with urllib.request.urlopen(BASE + "/mobile", timeout=2) as response:
            page = response.read().decode("utf-8")
            self.assertEqual(response.status, 200)
            self.assertIn("Humble Relay", page)
            self.assertIn("controller_state", page)
        with urllib.request.urlopen(BASE + "/ice", timeout=2) as response:
            ice = json.loads(response.read())
            self.assertIsInstance(ice, list)
            self.assertTrue(ice)
            self.assertIn("urls", ice[0])

    def test_room_approval_signaling_and_leave(self):
        asyncio.run(self._scenario())

    def test_unexpected_guest_disconnect_notifies_host(self):
        asyncio.run(self._guest_disconnect_scenario())

    async def _guest_disconnect_scenario(self):
        async with websockets.connect(WS_URL) as host:
            await host.send(json.dumps({"type": "create", "name": "Host"}))
            created = json.loads(await host.recv())
            async with websockets.connect(WS_URL) as guest:
                await guest.send(json.dumps({"type": "join", "code": created["code"], "name": "Guest"}))
                waiting = json.loads(await guest.recv())
                request = json.loads(await host.recv())
                self.assertEqual(request["peer"], waiting["peer_id"])
                self.assertNotEqual(request["peer"], waiting["token"])
                await host.send(json.dumps({"type": "approve", "token": created["token"],
                                            "peer": waiting["peer_id"]}))
                self.assertEqual(json.loads(await guest.recv())["type"], "approved")
                self.assertEqual(json.loads(await host.recv())["type"], "peer_approved")
                self.assertEqual(json.loads(await guest.recv())["type"], "participant_joined")
                self.assertEqual(json.loads(await host.recv())["type"], "participant_joined")
                await guest.close()
                departed = json.loads(await asyncio.wait_for(host.recv(), timeout=3))
                self.assertEqual(departed["type"], "peer_left")
                self.assertEqual(departed["peer"], waiting["peer_id"])

    def test_unexpected_host_disconnect_notifies_guest(self):
        asyncio.run(self._host_disconnect_scenario())

    async def _host_disconnect_scenario(self):
        host = await websockets.connect(WS_URL)
        guest = await websockets.connect(WS_URL)
        try:
            await host.send(json.dumps({"type": "create", "name": "Host"}))
            created = json.loads(await host.recv())
            await guest.send(json.dumps({"type": "join", "code": created["code"], "name": "Guest"}))
            waiting = json.loads(await guest.recv())
            await host.recv()  # join_request
            await host.send(json.dumps({"type": "approve", "token": created["token"],
                                        "peer": waiting["peer_id"]}))
            self.assertEqual(json.loads(await guest.recv())["type"], "approved")
            await host.recv()  # peer_approved
            self.assertEqual(json.loads(await guest.recv())["type"], "participant_joined")
            self.assertEqual(json.loads(await host.recv())["type"], "participant_joined")
            await host.close()
            notice = json.loads(await asyncio.wait_for(guest.recv(), timeout=3))
            self.assertEqual(notice["type"], "host_left")
        finally:
            await host.close()
            await guest.close()

    async def _scenario(self):
        async with websockets.connect(WS_URL) as host, websockets.connect(WS_URL) as guest:
            await host.send(json.dumps({"type": "create", "name": "Test Host"}))
            created = json.loads(await host.recv())
            self.assertEqual(created["type"], "created")
            code, host_token = created["code"], created["token"]
            host_peer_id = created["peer_id"]
            self.assertEqual(len(code), 6)

            await guest.send(json.dumps({"type": "join", "code": code, "name": "Test Guest"}))
            waiting = json.loads(await guest.recv())
            request = json.loads(await host.recv())
            self.assertEqual(waiting["type"], "waiting_for_host")
            self.assertEqual(request["type"], "join_request")
            guest_token = waiting["token"]
            guest_peer_id = waiting["peer_id"]
            self.assertEqual(request["peer"], guest_peer_id)
            self.assertNotEqual(host_peer_id, host_token)
            self.assertNotEqual(guest_peer_id, guest_token)
            self.assertNotEqual(request["peer"], guest_token)

            # Pending guests must not send WebRTC negotiation before approval.
            await guest.send(json.dumps({"type": "signal", "token": guest_token,
                                         "peer": host_peer_id,
                                         "data": {"description": {"type": "offer", "sdp": "early"}}}))
            blocked = json.loads(await guest.recv())
            self.assertEqual(blocked["type"], "error")
            self.assertEqual(blocked["error"], "approval_required")

            await host.send(json.dumps({"type": "approve", "token": host_token, "peer": guest_peer_id}))
            approved_guest = json.loads(await guest.recv())
            approved_host = json.loads(await host.recv())
            self.assertEqual(approved_guest["type"], "approved")
            self.assertEqual(approved_guest["peer_id"], host_peer_id)
            self.assertEqual(approved_host["type"], "peer_approved")
            guest_host = json.loads(await guest.recv())
            host_guest = json.loads(await host.recv())
            self.assertEqual(guest_host["type"], "participant_joined")
            self.assertEqual(guest_host["role"], "host")
            self.assertEqual(host_guest["type"], "participant_joined")
            self.assertEqual(host_guest["peer"], guest_peer_id)

            payload = {"description": {"type": "offer", "sdp": "test-sdp"}}
            await guest.send(json.dumps({"type": "signal", "token": guest_token,
                                         "peer": host_peer_id, "data": payload}))
            relayed = json.loads(await host.recv())
            self.assertEqual(relayed["type"], "signal")
            self.assertEqual(relayed["peer"], guest_peer_id)
            self.assertEqual(relayed["data"], payload)

            # Verify the other direction too (ICE candidate relay).
            candidate = {"candidate": {"candidate": "candidate:test", "sdpMid": "0"}}
            await host.send(json.dumps({"type": "signal", "token": host_token,
                                        "peer": guest_peer_id, "data": candidate}))
            relayed_back = json.loads(await guest.recv())
            self.assertEqual(relayed_back["type"], "signal")
            self.assertEqual(relayed_back["peer"], host_peer_id)
            self.assertEqual(relayed_back["data"], candidate)

            # The relay must reject arbitrary non-WebRTC fields.
            await guest.send(json.dumps({"type": "signal", "token": guest_token,
                                         "peer": host_peer_id,
                                         "data": {"controller_input": {"button": "A"}}}))
            rejected_signal = json.loads(await guest.recv())
            self.assertEqual(rejected_signal["type"], "error")
            self.assertEqual(rejected_signal["error"], "unsupported_signal_field")

            await host.send(json.dumps({"type": "leave", "token": host_token}))
            left = json.loads(await host.recv())
            host_left = json.loads(await guest.recv())
            self.assertEqual(left["type"], "left")
            self.assertEqual(host_left["type"], "host_left")


class KeepAliveTests(unittest.TestCase):
    """Rooms must survive long sessions when clients ping, and still expire when idle."""
    PORT2 = 18767

    @classmethod
    def setUpClass(cls):
        env = os.environ.copy()
        env.update({"HUMBLE_BIND": HOST, "HUMBLE_PORT": str(cls.PORT2), "PORT": str(cls.PORT2),
                    "HUMBLE_IDLE_TTL": "2"})
        cls.server = subprocess.Popen(
            [sys.executable, "humble_relay_server.py"],
            cwd=os.path.dirname(os.path.abspath(__file__)),
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.time() + 12
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"http://{HOST}:{cls.PORT2}/health", timeout=0.5):
                    return
            except Exception:
                time.sleep(0.15)
        cls.server.terminate()
        raise RuntimeError("keep-alive test relay did not start")

    @classmethod
    def tearDownClass(cls):
        cls.server.terminate()
        try:
            cls.server.wait(timeout=4)
        except subprocess.TimeoutExpired:
            cls.server.kill()

    def test_ping_keeps_room_alive_and_unpinged_room_expires(self):
        asyncio.run(self._scenario())

    async def _scenario(self):
        url = f"ws://{HOST}:{self.PORT2}/ws"
        async with websockets.connect(url) as pinged, websockets.connect(url) as silent, \
                websockets.connect(url) as stranger:
            await pinged.send(json.dumps({"type": "create", "name": "A"}))
            a = json.loads(await pinged.recv())
            await silent.send(json.dumps({"type": "create", "name": "B"}))
            b = json.loads(await silent.recv())

            # A ping without a valid token is refused.
            await stranger.send(json.dumps({"type": "ping", "token": "nope"}))
            self.assertEqual(json.loads(await stranger.recv())["error"], "not_authenticated")

            for _ in range(5):                      # 5 s total, idle limit is 2 s
                await asyncio.sleep(1)
                await pinged.send(json.dumps({"type": "ping", "token": a["token"]}))
                self.assertEqual(json.loads(await pinged.recv())["type"], "pong")

            # Room A is still joinable; room B (never pinged) has expired.
            async with websockets.connect(url) as joiner:
                await joiner.send(json.dumps({"type": "join", "code": a["code"], "name": "J"}))
                self.assertEqual(json.loads(await joiner.recv())["type"], "waiting_for_host")
            async with websockets.connect(url) as joiner2:
                await joiner2.send(json.dumps({"type": "join", "code": b["code"], "name": "J"}))
                self.assertEqual(json.loads(await joiner2.recv())["error"], "room_not_found_or_expired")


if __name__ == "__main__":
    unittest.main(verbosity=2)
