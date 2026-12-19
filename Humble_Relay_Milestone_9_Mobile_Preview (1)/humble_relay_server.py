"""Humble private room/signaling server (MVP).

This service handles private room codes, host approval, and WebRTC signaling.
It does NOT carry game video/audio itself. Media should use WebRTC directly,
with a separately configured TURN server as a fallback when direct paths fail.
"""
from __future__ import annotations

import asyncio
import json
import os
import secrets
import string
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse
import uvicorn

APP_NAME = "Humble Relay"
ROOM_TTL_SECONDS = int(os.getenv("HUMBLE_ROOM_TTL", "21600"))  # 6 h max room life
IDLE_TTL_SECONDS = int(os.getenv("HUMBLE_IDLE_TTL", "900"))
MAX_GUESTS = min(4, max(1, int(os.getenv("HUMBLE_MAX_GUESTS", "4"))))
MAX_MESSAGE_BYTES = 64 * 1024
CODE_ALPHABET = "23456789"  # avoids confusing 0/O and 1/I

app = FastAPI(title=APP_NAME, docs_url=None, redoc_url=None)

@dataclass
class Peer:
    ws: WebSocket
    token: str
    name: str
    role: str
    approved: bool = False
    peer_id: str = ""

@dataclass
class Room:
    code: str
    host_token: str
    host_peer_id: str = ""
    created: float = field(default_factory=time.monotonic)
    touched: float = field(default_factory=time.monotonic)
    peers: dict[str, Peer] = field(default_factory=dict)
    pending: set[str] = field(default_factory=set)

rooms: dict[str, Room] = {}
lock = asyncio.Lock()
join_attempts: dict[str, deque[float]] = defaultdict(deque)


def token() -> str:
    return secrets.token_urlsafe(32)


def new_code() -> str:
    while True:
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))
        if code not in rooms:
            return code


def client_ip(ws: WebSocket) -> str:
    # Do not trust arbitrary X-Forwarded-For headers here. A reverse proxy
    # should be configured to sanitize/set these if proxy-aware limits are added.
    return ws.client.host if ws.client else "unknown"


def limited(ip: str) -> bool:
    now = time.monotonic()
    q = join_attempts[ip]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= 12:
        return True
    q.append(now)
    return False


async def send(ws: WebSocket, payload: dict[str, Any]) -> None:
    await ws.send_text(json.dumps(payload, separators=(",", ":")))


async def notify_room(room: Room, payload: dict[str, Any], skip: str | None = None) -> None:
    stale = []
    for t, peer in list(room.peers.items()):
        if t == skip or (peer.role == "guest" and not peer.approved):
            continue
        try:
            await send(peer.ws, payload)
        except Exception:
            stale.append(t)
    for t in stale:
        room.peers.pop(t, None)
        room.pending.discard(t)


def expire_rooms() -> None:
    now = time.monotonic()
    for code, room in list(rooms.items()):
        if now - room.created > ROOM_TTL_SECONDS or now - room.touched > IDLE_TTL_SECONDS:
            rooms.pop(code, None)


@app.get("/mobile", response_class=HTMLResponse)
async def mobile_client():
    """Serve the phone browser client from the same HTTPS/WSS relay origin."""
    page = __import__("pathlib").Path(__file__).with_name("HumbleRelayMobile.html")
    headers = {"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0", "Pragma": "no-cache", "X-Humble-Relay-Mobile": "refresh-v2"}
    try:
        return HTMLResponse(page.read_text(encoding="utf-8"), headers=headers)
    except OSError:
        return HTMLResponse("Mobile client file is missing.", status_code=503, headers=headers)


@app.get("/ice")
async def ice_configuration():
    """ICE servers shared with browser guests; set TURN credentials on the host."""
    raw = os.getenv("HUMBLE_ICE_SERVERS_JSON", "")
    if raw:
        try:
            value = json.loads(raw)
            if isinstance(value, list) and value:
                return JSONResponse(value)
        except Exception:
            pass
    return JSONResponse([{"urls": ["stun:stun.l.google.com:19302"]}])


@app.get("/health")
async def health():
    async with lock:
        expire_rooms()
        return JSONResponse({"ok": True, "service": APP_NAME, "active_rooms": len(rooms),
                             "max_guests": MAX_GUESTS, "room_ttl_seconds": ROOM_TTL_SECONDS})


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    ip = client_ip(ws)
    my_room: str | None = None
    my_token: str | None = None
    try:
        while True:
            raw = await ws.receive_text()
            if len(raw.encode("utf-8", "ignore")) > MAX_MESSAGE_BYTES:
                await send(ws, {"type": "error", "error": "message_too_large"})
                await ws.close(code=1009)
                return
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                await send(ws, {"type": "error", "error": "invalid_json"})
                continue
            if not isinstance(msg, dict):
                await send(ws, {"type": "error", "error": "invalid_message"})
                continue
            kind = msg.get("type")

            if kind == "create":
                name = str(msg.get("name") or "Host")[:32]
                async with lock:
                    expire_rooms()
                    code = new_code()
                    host_token = token()
                    host_peer_id = token()
                    room = Room(code=code, host_token=host_token, host_peer_id=host_peer_id)
                    room.peers[host_token] = Peer(ws, host_token, name, "host", True, host_peer_id)
                    rooms[code] = room
                    my_room, my_token = code, host_token
                await send(ws, {"type": "created", "code": code, "token": host_token,
                                "peer_id": host_peer_id, "expires_in": ROOM_TTL_SECONDS,
                                "max_guests": MAX_GUESTS})
                continue

            if kind == "join":
                if limited(ip):
                    await send(ws, {"type": "error", "error": "too_many_attempts", "retry_after": 60})
                    continue
                code = str(msg.get("code") or "").strip().upper()
                name = str(msg.get("name") or "Friend")[:32]
                async with lock:
                    expire_rooms()
                    room = rooms.get(code)
                    if not room:
                        await send(ws, {"type": "error", "error": "room_not_found_or_expired"})
                        continue
                    guest_count = sum(p.role == "guest" for p in room.peers.values())
                    if guest_count >= MAX_GUESTS:
                        await send(ws, {"type": "error", "error": "room_full"})
                        continue
                    guest_token = token()
                    guest_peer_id = token()
                    room.peers[guest_token] = Peer(ws, guest_token, name, "guest", False, guest_peer_id)
                    room.pending.add(guest_token)
                    room.touched = time.monotonic()
                    my_room, my_token = code, guest_token
                    host = room.peers.get(room.host_token)
                if host:
                    try:
                        await send(host.ws, {"type": "join_request", "peer": guest_peer_id, "name": name})
                    except Exception:
                        pass
                await send(ws, {"type": "waiting_for_host", "token": guest_token,
                                "peer_id": guest_peer_id,
                                "message": "Waiting for the host to approve this connection."})
                continue

            # All other messages require a live room membership and matching token.
            supplied = str(msg.get("token") or "")
            async with lock:
                expire_rooms()
                room = rooms.get(my_room or "")
                peer = room.peers.get(supplied) if room and supplied == my_token else None
                if not room or not peer or peer.ws is not ws:
                    await send(ws, {"type": "error", "error": "not_authenticated"})
                    continue
                room.touched = time.monotonic()

                if kind == "ping":
                    # Keep-alive: the Companion pings while in a room so a long game
                    # session is not expired for "idle" (touched was refreshed above).
                    await send(ws, {"type": "pong"})
                    continue

                if kind == "approve" and peer.role == "host":
                    target = str(msg.get("peer") or "")
                    guest_token = next((t for t, p in room.peers.items() if p.peer_id == target), None)
                    guest = room.peers.get(guest_token) if guest_token else None
                    if guest and guest.role == "guest" and guest_token in room.pending:
                        guest.approved = True
                        room.pending.discard(guest_token)
                        await send(guest.ws, {"type": "approved", "peer_id": peer.peer_id,
                                              "host": peer.name})
                        await send(ws, {"type": "peer_approved", "peer": target,
                                        "name": guest.name})
                        # Send the new guest the host and any already-approved guests.
                        await send(guest.ws, {"type": "participant_joined",
                                              "peer": peer.peer_id, "name": peer.name,
                                              "role": "host"})
                        for other in list(room.peers.values()):
                            if other.approved and other.peer_id not in (guest.peer_id, peer.peer_id):
                                await send(guest.ws, {"type": "participant_joined",
                                                      "peer": other.peer_id,
                                                      "name": other.name,
                                                      "role": other.role})
                        # Notify the host and existing approved guests.
                        await notify_room(room, {"type": "participant_joined",
                                                  "peer": guest.peer_id,
                                                  "name": guest.name, "role": "guest"},
                                          skip=guest_token)
                    else:
                        await send(ws, {"type": "error", "error": "pending_peer_not_found"})
                    continue

                if kind == "reject" and peer.role == "host":
                    target = str(msg.get("peer") or "")
                    guest_token = next((t for t, p in room.peers.items() if p.peer_id == target), None)
                    guest = room.peers.pop(guest_token, None) if guest_token else None
                    if guest_token:
                        room.pending.discard(guest_token)
                    if guest:
                        try:
                            await send(guest.ws, {"type": "rejected"})
                            await guest.ws.close(code=1008)
                        except Exception:
                            pass
                    continue

                if kind == "signal":
                    # A guest must be explicitly approved before it can send
                    # any negotiation payload. The host is approved at creation.
                    if not peer.approved:
                        await send(ws, {"type": "error", "error": "approval_required"})
                        continue
                    target = str(msg.get("peer") or "")
                    dest = next((p for p in room.peers.values() if p.peer_id == target), None)
                    if not dest or not dest.approved:
                        await send(ws, {"type": "error", "error": "peer_unavailable"})
                        continue
                    data = msg.get("data")
                    if not isinstance(data, dict):
                        await send(ws, {"type": "error", "error": "invalid_signal_data"})
                        continue
                    # Only pass WebRTC negotiation payloads, never arbitrary commands.
                    if set(data) - {"description", "candidate"}:
                        await send(ws, {"type": "error", "error": "unsupported_signal_field"})
                        continue
                    await send(dest.ws, {"type": "signal", "peer": peer.peer_id,
                                         "from_name": peer.name, "data": data})
                    continue

                if kind == "leave":
                    room.peers.pop(supplied, None)
                    room.pending.discard(supplied)
                    if peer.role == "host":
                        await notify_room(room, {"type": "host_left"})
                        rooms.pop(room.code, None)
                    else:
                        await notify_room(room, {"type": "peer_left", "peer": peer.peer_id}, skip=supplied)
                    await send(ws, {"type": "left"})
                    my_room = my_token = None
                    continue

                await send(ws, {"type": "error", "error": "unsupported_or_unauthorized_action"})

    except WebSocketDisconnect:
        pass
    except Exception:
        # Avoid leaking internals to remote clients.
        try:
            await send(ws, {"type": "error", "error": "server_error"})
        except Exception:
            pass
    finally:
        if my_room and my_token:
            async with lock:
                room = rooms.get(my_room)
                if room:
                    peer = room.peers.pop(my_token, None)
                    room.pending.discard(my_token)
                    if peer and peer.role == "host":
                        rooms.pop(my_room, None)
                        await notify_room(room, {"type": "host_left"})
                    elif peer:
                        await notify_room(room, {"type": "peer_left", "peer": peer.peer_id}, skip=my_token)


if __name__ == "__main__":
    host = os.getenv("HUMBLE_BIND", "127.0.0.1")
    port = int(os.getenv("PORT", os.getenv("HUMBLE_PORT", "8765")))
    # For public hosting, terminate TLS at the hosting provider/reverse proxy.
    # Do not expose this plain-HTTP development listener directly to the internet.
    uvicorn.run(app, host=host, port=port, log_level="info")
