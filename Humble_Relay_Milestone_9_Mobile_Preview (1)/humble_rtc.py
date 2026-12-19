"""Humble WebRTC screen sharing (Milestone 8).

Qt-free engine used by HumbleRelayCompanion.py. The relay server only passes
WebRTC *signaling* (offer/answer) between approved players; video flows
peer-to-peer from the host to each approved guest over WebRTC.

Roles
-----
Host   : captures one monitor and sends it to every approved guest.
Guest  : accepts an offer ONLY from the host peer id learned from the relay,
         and hands decoded frames to on_frame().

Milestone 9 adds host-approved mobile gamepad input over the WebRTC data channel.
Audio and automatic TURN credential provisioning are still not implemented.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np
from aiortc import (RTCConfiguration, RTCIceServer, RTCPeerConnection,
                    RTCSessionDescription, VideoStreamTrack)
from aiortc.contrib.media import MediaRelay
from aiortc.mediastreams import MediaStreamError
from av import VideoFrame

log = logging.getLogger("humble.rtc")

DEFAULT_STUN = "stun:stun.l.google.com:19302"
ICE_CONFIG_NAME = "humble_ice_servers.json"
MAX_CONTROL_MESSAGE = 1024

# Browser KeyboardEvent.code -> Windows virtual-key code. Deliberately excludes
# OS/meta keys and system shortcuts; only explicit, host-approved input is sent.
KEYBOARD_VK = {
    **{f"Key{chr(c)}": c for c in range(ord("A"), ord("Z") + 1)},
    **{f"Digit{n}": ord(n) for n in "0123456789"},
    **{f"F{n}": 0x70 + n - 1 for n in range(1, 13)},
    "ArrowUp": 0x26, "ArrowDown": 0x28, "ArrowLeft": 0x25, "ArrowRight": 0x27,
    "Enter": 0x0D, "Escape": 0x1B, "Space": 0x20, "Tab": 0x09,
    "Backspace": 0x08, "Delete": 0x2E, "Insert": 0x2D,
    "Home": 0x24, "End": 0x23, "PageUp": 0x21, "PageDown": 0x22,
    "ShiftLeft": 0xA0, "ShiftRight": 0xA1,
    "ControlLeft": 0xA2, "ControlRight": 0xA3,
    "AltLeft": 0xA4, "AltRight": 0xA5,
}

try:  # Optional Windows virtual Xbox controller (requires ViGEmBus installed).
    import vgamepad as _vgamepad
except Exception:  # pragma: no cover - optional platform dependency
    _vgamepad = None


# --------------------------------------------------------------------------
# ICE server configuration (STUN/TURN)
# --------------------------------------------------------------------------
def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def load_ice_servers(path: Optional[Path] = None) -> list[RTCIceServer]:
    """Return ICE servers from humble_ice_servers.json, else a public STUN.

    File format (a JSON list):
        [{"urls": ["stun:stun.l.google.com:19302"]},
         {"urls": ["turn:turn.example.com:3478"], "username": "u", "credential": "p"}]
    STUN alone works for many home networks; some networks need TURN.
    """
    path = path or (app_dir() / ICE_CONFIG_NAME)
    try:
        if path.is_file():
            raw = json.loads(path.read_text(encoding="utf-8"))
            servers = []
            for item in raw:
                urls = item["urls"]
                servers.append(RTCIceServer(urls=urls, username=item.get("username"),
                                            credential=item.get("credential")))
            return servers
    except Exception as exc:  # bad config must never stop the app
        log.warning("Ignoring %s: %s", path, exc)
    return [RTCIceServer(urls=[DEFAULT_STUN])]


# --------------------------------------------------------------------------
# Screen capture
# --------------------------------------------------------------------------
class MssGrabber:
    """Grabs one physical monitor with mss on a dedicated thread.

    mss handles are thread-bound on Windows, so the capture object is created
    and used only inside a single worker thread.
    """

    def __init__(self, monitor_index: int = 1):
        self.monitor_index = int(monitor_index or 1)
        self._ex = ThreadPoolExecutor(max_workers=1, thread_name_prefix="humble-capture")
        self._local = threading.local()

    def _grab_sync(self) -> np.ndarray:
        sct = getattr(self._local, "sct", None)
        if sct is None:
            import mss
            sct = self._local.sct = (getattr(mss, "MSS", None) or mss.mss)()
        mons = sct.monitors  # [0] is the combined desktop; 1..N are monitors
        idx = self.monitor_index if 1 <= self.monitor_index < len(mons) else (1 if len(mons) > 1 else 0)
        shot = sct.grab(mons[idx])
        return np.frombuffer(shot.bgra, dtype=np.uint8).reshape(shot.height, shot.width, 4)

    async def grab(self) -> np.ndarray:
        return await asyncio.get_running_loop().run_in_executor(self._ex, self._grab_sync)

    def close(self) -> None:
        def _close():
            sct = getattr(self._local, "sct", None)
            if sct is not None:
                try:
                    sct.close()
                except Exception:
                    pass
        try:
            self._ex.submit(_close)
        except RuntimeError:
            pass
        self._ex.shutdown(wait=False)


class TestPatternGrabber:
    """Synthetic frames (no screen needed): a solid colour that cycles.

    Used by the automated tests and by the Companion when the environment
    variable HUMBLE_TEST_PATTERN=1 is set (handy for same-PC testing, where
    sharing your own screen to yourself would just show a mirror tunnel).
    """
    __test__ = False  # not a unittest case

    COLORS = [(255, 0, 0), (0, 255, 0), (0, 0, 255)]  # RGB

    def __init__(self, width: int = 640, height: int = 360, frames_per_color: int = 15):
        self.width, self.height, self.fpc = width, height, frames_per_color
        self.count = 0
        self.closed = False

    async def grab(self) -> np.ndarray:
        r, g, b = self.COLORS[(self.count // self.fpc) % len(self.COLORS)]
        self.count += 1
        arr = np.empty((self.height, self.width, 4), dtype=np.uint8)
        arr[..., 0], arr[..., 1], arr[..., 2], arr[..., 3] = b, g, r, 255  # BGRA
        return arr

    def close(self) -> None:
        self.closed = True


def fit_size(width: int, height: int, max_w: int, max_h: int) -> tuple[int, int]:
    """Downscale (never upscale) keeping aspect ratio; dimensions forced even."""
    scale = min(1.0, max_w / max(1, width), max_h / max(1, height))
    w = max(2, int(width * scale) // 2 * 2)
    h = max(2, int(height * scale) // 2 * 2)
    return w, h


class ScreenTrack(VideoStreamTrack):
    """A video track fed by a grabber; paced to ~30 fps by aiortc."""
    kind = "video"

    def __init__(self, grabber, max_size: tuple[int, int] = (1280, 720),
                 on_error: Optional[Callable[[str], None]] = None):
        super().__init__()
        self._grabber = grabber
        self._max_w, self._max_h = max_size
        self._on_error = on_error

    async def recv(self):
        pts, time_base = await self.next_timestamp()
        try:
            arr = await self._grabber.grab()
        except Exception as exc:
            if self._on_error:
                self._on_error(f"Screen capture failed: {exc}")
            self.stop()
            raise MediaStreamError("capture failed") from exc
        h, w = arr.shape[:2]
        tw, th = fit_size(w, h, self._max_w, self._max_h)
        frame = VideoFrame.from_ndarray(arr, format="bgra")
        frame = frame.reformat(width=tw, height=th, format="yuv420p")
        frame.pts = pts
        frame.time_base = time_base
        return frame


# --------------------------------------------------------------------------
# Engine
# --------------------------------------------------------------------------
SendSignal = Callable[[str, dict], Any]


class RtcEngine:
    """WebRTC peer management. Every coroutine must run on ONE event loop."""

    def __init__(self, send_signal: SendSignal,
                 on_frame: Optional[Callable[[np.ndarray], None]] = None,
                 on_event: Optional[Callable[[dict], None]] = None,
                 ice_servers: Optional[list[RTCIceServer]] = None,
                 max_size: tuple[int, int] = (1280, 720)):
        self._send_signal = send_signal
        self.on_frame = on_frame
        self.on_event = on_event
        self.ice_servers = load_ice_servers() if ice_servers is None else ice_servers
        self.max_size = max_size
        self._pcs: dict[str, RTCPeerConnection] = {}
        self._channels: dict[str, Any] = {}
        self._controller_allowed: set[str] = set()
        self._keyboard_allowed: set[str] = set()
        self._pressed_keys: dict[str, set[str]] = {}
        self._gamepads: dict[str, Any] = {}
        self._tasks: set[asyncio.Task] = set()
        self._host_peer: Optional[str] = None      # guest side: who may offer to us
        self._guests: set[str] = set()              # host side: approved guests
        self._offered: set[str] = set()             # host side: peers we sent offers to
        self._relay = MediaRelay()
        self._source: Optional[ScreenTrack] = None
        self._grabber = None
        self.sharing = False

    # ---- helpers ---------------------------------------------------------
    def _emit(self, **event) -> None:
        if self.on_event:
            try:
                self.on_event(event)
            except Exception:
                log.exception("on_event callback failed")

    def _spawn(self, coro) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _new_pc(self, peer_id: str) -> RTCPeerConnection:
        pc = RTCPeerConnection(RTCConfiguration(iceServers=self.ice_servers))
        old = self._pcs.get(peer_id)
        self._pcs[peer_id] = pc          # replace first so the old pc's handlers go quiet
        if old is not None:
            self._spawn(old.close())

        @pc.on("connectionstatechange")
        async def _on_state():
            if self._pcs.get(peer_id) is not pc:
                return
            state = pc.connectionState
            self._emit(event="connection_state", peer=peer_id, state=state)
            if state in ("failed", "closed"):
                self._pcs.pop(peer_id, None)
                self._channels.pop(peer_id, None)
                self._release_keyboard(peer_id)
                self._keyboard_allowed.discard(peer_id)
                if peer_id in self._controller_allowed:
                    self._controller_allowed.discard(peer_id)
                    pad = self._gamepads.get(peer_id)
                    if pad is not None:
                        try:
                            pad.reset(); pad.update()
                        except Exception:
                            pass
                    self._emit(event="controller_disabled", peer=peer_id)
                await pc.close()

        return pc

    async def _close_peer(self, peer_id: str) -> None:
        pc = self._pcs.pop(peer_id, None)
        self._channels.pop(peer_id, None)
        self._offered.discard(peer_id)
        self._controller_allowed.discard(peer_id)
        self._keyboard_allowed.discard(peer_id)
        self._release_keyboard(peer_id)
        pad = self._gamepads.pop(peer_id, None)
        if pad is not None:
            try:
                pad.reset(); pad.update()
            except Exception:
                pass
        if pc is not None:
            await pc.close()

    def _send_control_permission(self, peer_id: str) -> None:
        channel = self._channels.get(peer_id)
        if channel is not None and channel.readyState == "open":
            try:
                channel.send(json.dumps({"type": "controller_permission",
                                         "allowed": peer_id in self._controller_allowed}))
                channel.send(json.dumps({"type": "keyboard_permission",
                                         "allowed": peer_id in self._keyboard_allowed}))
            except Exception:
                pass

    async def set_controller_allowed(self, peer_id: str, allowed: bool) -> None:
        """Host-only permission gate for a single approved guest's gamepad input."""
        if peer_id not in self._guests:
            self._emit(event="controller_error", peer=peer_id, message="That guest is not approved.")
            return
        if allowed:
            if _vgamepad is None:
                self._emit(event="controller_unavailable", peer=peer_id,
                           message="Install vgamepad and the ViGEmBus driver on the host PC first.")
                return
            try:
                if peer_id not in self._gamepads:
                    self._gamepads[peer_id] = _vgamepad.VX360Gamepad()
                self._controller_allowed.add(peer_id)
                self._send_control_permission(peer_id)
                self._emit(event="controller_enabled", peer=peer_id)
            except Exception as exc:
                self._emit(event="controller_unavailable", peer=peer_id, message=str(exc))
        else:
            self._controller_allowed.discard(peer_id)
            pad = self._gamepads.get(peer_id)
            if pad is not None:
                try:
                    pad.reset(); pad.update()
                except Exception:
                    pass
            self._send_control_permission(peer_id)
            self._emit(event="controller_disabled", peer=peer_id)

    @staticmethod
    def _keyboard_api():
        if sys.platform != "win32":
            return None
        try:
            import ctypes
            return ctypes.windll.user32
        except Exception:
            return None

    def _release_keyboard(self, peer_id: str) -> None:
        """Release every key held by this guest; safe to call during teardown."""
        held = self._pressed_keys.pop(peer_id, set())
        api = self._keyboard_api()
        if api is None:
            return
        for code in held:
            vk = KEYBOARD_VK.get(code)
            if vk is not None:
                try:
                    api.keybd_event(vk, 0, 0x0002, 0)  # KEYEVENTF_KEYUP
                except Exception:
                    pass

    def _apply_keyboard_state(self, peer_id: str, obj: dict) -> None:
        if peer_id not in self._keyboard_allowed:
            return
        api = self._keyboard_api()
        if api is None:
            return
        raw = obj.get("keys", [])
        if not isinstance(raw, list) or len(raw) > 40:
            return
        wanted = {code for code in raw if isinstance(code, str) and code in KEYBOARD_VK}
        held = self._pressed_keys.setdefault(peer_id, set())
        for code in held - wanted:
            api.keybd_event(KEYBOARD_VK[code], 0, 0x0002, 0)
        for code in wanted - held:
            api.keybd_event(KEYBOARD_VK[code], 0, 0, 0)
        self._pressed_keys[peer_id] = wanted

    async def set_keyboard_allowed(self, peer_id: str, allowed: bool) -> None:
        """Host-only permission gate for remote keyboard input from one approved guest."""
        if peer_id not in self._guests:
            self._emit(event="keyboard_error", peer=peer_id,
                       message="That guest is not approved.")
            return
        if allowed and self._keyboard_api() is None:
            self._emit(event="keyboard_unavailable", peer=peer_id,
                       message="Remote keyboard input is supported on Windows hosts only.")
            return
        if allowed:
            self._keyboard_allowed.add(peer_id)
        else:
            self._keyboard_allowed.discard(peer_id)
            self._release_keyboard(peer_id)
        self._send_control_permission(peer_id)
        self._emit(event="keyboard_enabled" if allowed else "keyboard_disabled", peer=peer_id)

    def _apply_controller_state(self, peer_id: str, obj: dict) -> None:
        if peer_id not in self._controller_allowed:
            return
        pad = self._gamepads.get(peer_id)
        if pad is None or _vgamepad is None:
            return
        try:
            buttons = obj.get("buttons", {})
            if not isinstance(buttons, dict):
                return
            pad.reset()
            names = {
                "a": _vgamepad.XUSB_BUTTON.XUSB_GAMEPAD_A,
                "b": _vgamepad.XUSB_BUTTON.XUSB_GAMEPAD_B,
                "x": _vgamepad.XUSB_BUTTON.XUSB_GAMEPAD_X,
                "y": _vgamepad.XUSB_BUTTON.XUSB_GAMEPAD_Y,
                "lb": _vgamepad.XUSB_BUTTON.XUSB_GAMEPAD_LEFT_SHOULDER,
                "rb": _vgamepad.XUSB_BUTTON.XUSB_GAMEPAD_RIGHT_SHOULDER,
                "back": _vgamepad.XUSB_BUTTON.XUSB_GAMEPAD_BACK,
                "start": _vgamepad.XUSB_BUTTON.XUSB_GAMEPAD_START,
                "ls": _vgamepad.XUSB_BUTTON.XUSB_GAMEPAD_LEFT_THUMB,
                "rs": _vgamepad.XUSB_BUTTON.XUSB_GAMEPAD_RIGHT_THUMB,
                "dpadUp": _vgamepad.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_UP,
                "dpadDown": _vgamepad.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_DOWN,
                "dpadLeft": _vgamepad.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_LEFT,
                "dpadRight": _vgamepad.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_RIGHT,
            }
            for name, button in names.items():
                if bool(buttons.get(name, False)):
                    pad.press_button(button=button)
            def axis(name):
                try:
                    return max(-1.0, min(1.0, float(obj.get(name, 0))))
                except (TypeError, ValueError):
                    return 0.0
            pad.left_joystick(x_value=int(axis("leftX") * 32767),
                              y_value=int(axis("leftY") * 32767))
            pad.right_joystick(x_value=int(axis("rightX") * 32767),
                               y_value=int(axis("rightY") * 32767))
            def trigger(name, fallback):
                try:
                    return int(max(0.0, min(1.0, float(obj.get(name, 1.0 if fallback else 0.0)))) * 255)
                except (TypeError, ValueError):
                    return 255 if fallback else 0
            pad.left_trigger(value=trigger("leftTrigger", buttons.get("lt")))
            pad.right_trigger(value=trigger("rightTrigger", buttons.get("rt")))
            pad.update()
        except Exception as exc:
            self._emit(event="controller_error", peer=peer_id, message=str(exc))

    # ---- host side -------------------------------------------------------
    async def start_sharing(self, grabber) -> None:
        if self.sharing:
            return
        self._grabber = grabber
        self._source = ScreenTrack(grabber, self.max_size,
                                   on_error=lambda m: self._emit(event="error", message=m))
        self.sharing = True
        self._emit(event="sharing_started")
        for peer in list(self._guests):
            await self._offer(peer)

    async def stop_sharing(self) -> None:
        if not self.sharing:
            return
        self.sharing = False
        for peer, ch in list(self._channels.items()):
            try:
                if ch.readyState == "open":
                    ch.send(json.dumps({"type": "share_stopped"}))
            except Exception:
                pass
        await asyncio.sleep(0.25)  # let the notice flush before tearing down
        for peer in list(self._offered):
            await self._close_peer(peer)
        if self._source is not None:
            self._source.stop()
            self._source = None
        if self._grabber is not None:
            try:
                self._grabber.close()
            except Exception:
                pass
            self._grabber = None
        self._emit(event="sharing_stopped")

    async def guest_approved(self, peer_id: str) -> None:
        """Host: an approved guest is now in the room."""
        self._guests.add(peer_id)
        if self.sharing:
            await self._offer(peer_id)

    async def _offer(self, peer_id: str) -> None:
        if not self.sharing or self._source is None:
            return
        pc = self._new_pc(peer_id)
        channel = pc.createDataChannel("control")
        self._channels[peer_id] = channel

        @channel.on("open")
        def _control_open():
            self._send_control_permission(peer_id)

        @channel.on("message")
        def _control_message(message):
            if not isinstance(message, str) or len(message) > MAX_CONTROL_MESSAGE:
                return
            try:
                obj = json.loads(message)
            except ValueError:
                return
            if isinstance(obj, dict) and obj.get("type") == "controller_state":
                self._apply_controller_state(peer_id, obj)
            elif isinstance(obj, dict) and obj.get("type") == "keyboard_state":
                self._apply_keyboard_state(peer_id, obj)

        pc.addTrack(self._relay.subscribe(self._source))
        await pc.setLocalDescription(await pc.createOffer())
        self._offered.add(peer_id)
        self._send_signal(peer_id, {"description": {"type": pc.localDescription.type,
                                                    "sdp": pc.localDescription.sdp}})

    # ---- guest side ------------------------------------------------------
    def set_host(self, peer_id: str) -> None:
        self._host_peer = peer_id

    async def _on_offer(self, peer_id: str, desc: dict) -> None:
        pc = self._new_pc(peer_id)

        @pc.on("track")
        def _on_track(track):
            if track.kind == "video":
                self._emit(event="viewing", peer=peer_id)
                self._spawn(self._consume(track, peer_id))

        @pc.on("datachannel")
        def _on_channel(channel):
            self._channels[peer_id] = channel

            @channel.on("message")
            def _on_message(message):
                if not isinstance(message, str) or len(message) > MAX_CONTROL_MESSAGE:
                    return
                try:
                    obj = json.loads(message)
                except ValueError:
                    return
                if not isinstance(obj, dict):
                    return
                kind = obj.get("type")
                if kind == "share_stopped":
                    self._emit(event="share_stopped", peer=peer_id)
                elif kind == "keyboard_permission":
                    self._emit(event="keyboard_permission", allowed=bool(obj.get("allowed")))
                elif kind == "controller_permission":
                    self._emit(event="controller_permission", allowed=bool(obj.get("allowed")))

        await pc.setRemoteDescription(RTCSessionDescription(sdp=desc["sdp"], type="offer"))
        await pc.setLocalDescription(await pc.createAnswer())
        self._send_signal(peer_id, {"description": {"type": pc.localDescription.type,
                                                    "sdp": pc.localDescription.sdp}})

    async def _consume(self, track, peer_id: str) -> None:
        try:
            while True:
                frame = await track.recv()
                if self.on_frame:
                    self.on_frame(frame.to_ndarray(format="rgb24"))
        except MediaStreamError:
            pass
        except Exception:
            log.exception("video receive loop failed")
        finally:
            self._emit(event="video_ended", peer=peer_id)

    # ---- guest input -----------------------------------------------------
    def _send_guest_control(self, payload: dict) -> None:
        peer_id = self._host_peer
        channel = self._channels.get(peer_id or "")
        if channel is None or channel.readyState != "open":
            return
        try:
            channel.send(json.dumps(payload, separators=(",", ":")))
        except Exception as exc:
            log.debug("guest control send failed: %s", exc)

    def send_keyboard_state(self, keys: list[str]) -> None:
        if self._host_peer:
            safe = [k for k in keys if isinstance(k, str) and k in KEYBOARD_VK][:40]
            self._send_guest_control({"type": "keyboard_state", "keys": safe})

    def send_controller_state(self, state: dict) -> None:
        if self._host_peer and isinstance(state, dict):
            self._send_guest_control({"type": "controller_state", **state})

    # ---- both sides ------------------------------------------------------
    async def handle_signal(self, peer_id: str, data: dict) -> None:
        """Feed a relayed 'signal' payload ({'description':..} / {'candidate':..})."""
        try:
            desc = data.get("description") if isinstance(data, dict) else None
            if isinstance(desc, dict) and isinstance(desc.get("sdp"), str):
                kind = desc.get("type")
                if kind == "offer":
                    if peer_id != self._host_peer:
                        self._emit(event="ignored_signal", peer=peer_id, reason="offer_not_from_host")
                        return
                    await self._on_offer(peer_id, desc)
                elif kind == "answer":
                    pc = self._pcs.get(peer_id)
                    if (peer_id not in self._offered or pc is None
                            or pc.signalingState != "have-local-offer"):
                        self._emit(event="ignored_signal", peer=peer_id, reason="unexpected_answer")
                        return
                    await pc.setRemoteDescription(RTCSessionDescription(sdp=desc["sdp"], type="answer"))
                return
            cand = data.get("candidate") if isinstance(data, dict) else None
            if isinstance(cand, dict) and isinstance(cand.get("candidate"), str):
                pc = self._pcs.get(peer_id)
                if pc is not None:
                    from aiortc.sdp import candidate_from_sdp
                    text = cand["candidate"]
                    c = candidate_from_sdp(text.split(":", 1)[1] if text.startswith("candidate:") else text)
                    c.sdpMid = cand.get("sdpMid")
                    c.sdpMLineIndex = cand.get("sdpMLineIndex")
                    await pc.addIceCandidate(c)
        except Exception as exc:
            log.warning("signal from %s failed: %s", peer_id[:8], exc)
            self._emit(event="error", message=f"Connection setup failed: {exc}")

    async def peer_left(self, peer_id: str) -> None:
        self._guests.discard(peer_id)
        await self._close_peer(peer_id)
        if peer_id == self._host_peer:
            self._emit(event="video_ended", peer=peer_id)

    async def close_all(self) -> None:
        """Leave everything (room closed / disconnected). Engine stays reusable."""
        await self.stop_sharing()
        for peer in list(self._pcs):
            await self._close_peer(peer)
        self._guests.clear()
        self._offered.clear()
        self._controller_allowed.clear()
        self._keyboard_allowed.clear()
        for peer in list(self._pressed_keys):
            self._release_keyboard(peer)
        for pad in self._gamepads.values():
            try:
                pad.reset(); pad.update()
            except Exception:
                pass
        self._gamepads.clear()
        self._host_peer = None


# --------------------------------------------------------------------------
# Thread runner for GUI apps
# --------------------------------------------------------------------------
class RtcRunner:
    """Runs an RtcEngine on its own asyncio thread; methods are thread-safe."""

    def __init__(self, send_signal: SendSignal, on_frame=None, on_event=None,
                 ice_servers=None, max_size=(1280, 720)):
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run, name="humble-rtc", daemon=True)
        self._thread.start()
        self.engine = self._call(self._make, send_signal, on_frame, on_event,
                                 ice_servers, max_size).result(10)

    def _run(self):
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    @staticmethod
    async def _make(send_signal, on_frame, on_event, ice_servers, max_size):
        return RtcEngine(send_signal, on_frame, on_event, ice_servers, max_size)

    def _call(self, fn, *args):
        async def runner():
            return await fn(*args)
        return asyncio.run_coroutine_threadsafe(runner(), self._loop)

    @property
    def sharing(self) -> bool:
        return self.engine.sharing

    def start_sharing(self, grabber):    return self._call(self.engine.start_sharing, grabber)
    def stop_sharing(self):              return self._call(self.engine.stop_sharing)
    def guest_approved(self, peer):      return self._call(self.engine.guest_approved, peer)
    def set_controller_allowed(self, peer, allowed): return self._call(self.engine.set_controller_allowed, peer, allowed)
    def set_keyboard_allowed(self, peer, allowed): return self._call(self.engine.set_keyboard_allowed, peer, allowed)
    def peer_left(self, peer):           return self._call(self.engine.peer_left, peer)
    def handle_signal(self, peer, data): return self._call(self.engine.handle_signal, peer, data)
    def close_all(self):                 return self._call(self.engine.close_all)

    def set_host(self, peer_id: str):
        self._loop.call_soon_threadsafe(self.engine.set_host, peer_id)

    def send_keyboard_state(self, keys):
        self._loop.call_soon_threadsafe(self.engine.send_keyboard_state, list(keys))

    def send_controller_state(self, state):
        self._loop.call_soon_threadsafe(self.engine.send_controller_state, dict(state))

    def shutdown(self):
        try:
            self.close_all().result(5)
        except Exception:
            pass
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(2)
