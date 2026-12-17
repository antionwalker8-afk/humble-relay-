"""Humble Relay Companion - private rooms + WebRTC screen sharing (Milestone 8).

Host: create a room, approve friends, then press "Share my screen" (you are
asked to confirm first). Friends see your chosen monitor live in the preview.

Milestone 9 adds host-approved mobile gamepad input. Game audio and automatic TURN credential provisioning are not included.
"""
import json
import os
import sys
import threading
from urllib.parse import urlparse

from PyQt6.QtCore import QThread, QTimer, pyqtSignal, Qt
from PyQt6.QtGui import QImage, QPixmap
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QListWidget, QListWidgetItem, QMessageBox, QComboBox
)
import websocket

try:  # Rooms and approvals still work if the video libraries are missing.
    from humble_rtc import MssGrabber, RtcRunner, TestPatternGrabber
    RTC_ERROR = ""
except Exception as _exc:  # pragma: no cover - depends on the user's install
    MssGrabber = RtcRunner = TestPatternGrabber = None
    RTC_ERROR = str(_exc)

APP_NAME = "Humble Relay Companion"
PING_INTERVAL_MS = 60_000


def to_ws_url(value: str) -> str:
    value = value.strip().rstrip("/")
    if not value:
        raise ValueError("Enter your relay server address.")
    if value.startswith("https://"):
        value = "wss://" + value[8:]
    elif value.startswith("http://"):
        value = "ws://" + value[7:]
    elif not value.startswith(("ws://", "wss://")):
        value = "wss://" + value
    parsed = urlparse(value)
    if not parsed.netloc:
        raise ValueError("That relay address does not look valid.")
    return value + "/ws"


class RelayWorker(QThread):
    event = pyqtSignal(dict)
    connected = pyqtSignal()
    disconnected = pyqtSignal(str)

    def __init__(self, url):
        super().__init__()
        self.url = url
        self.app = None
        self._send_lock = threading.Lock()

    def run(self):
        def on_open(_ws):
            self.connected.emit()

        def on_message(_ws, raw):
            try:
                obj = json.loads(raw)
                if isinstance(obj, dict):
                    self.event.emit(obj)
            except Exception:
                self.event.emit({"type": "error", "error": "invalid_server_response"})

        def on_error(_ws, error):
            self.disconnected.emit(str(error))

        def on_close(_ws, code, reason):
            self.disconnected.emit(reason or f"Connection closed ({code})")

        self.app = websocket.WebSocketApp(
            self.url, on_open=on_open, on_message=on_message,
            on_error=on_error, on_close=on_close
        )
        self.app.run_forever(ping_interval=25, ping_timeout=10)

    def send_json(self, payload):
        if not self.app or not self.app.sock or not self.app.sock.connected:
            return False
        try:
            with self._send_lock:
                self.app.send(json.dumps(payload, separators=(",", ":")))
            return True
        except Exception:
            return False

    def stop(self):
        if self.app:
            try:
                self.app.close()
            except Exception:
                pass
        self.wait(1500)


class PreviewLabel(QLabel):
    """Video area: keeps the last frame and rescales it with the window."""

    def __init__(self, placeholder):
        super().__init__(placeholder)
        self._placeholder = placeholder
        self._pix = None
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(480, 270)
        self.setWordWrap(True)
        self.setStyleSheet("background:#0c0714;border:1px solid #513675;border-radius:10px;color:#9b83bd")

    def show_image(self, img: QImage):
        self._pix = QPixmap.fromImage(img)
        self._rescale()

    def clear_video(self, text=None):
        self._pix = None
        self.setPixmap(QPixmap())
        self.setText(text if text is not None else self._placeholder)

    def has_video(self):
        return self._pix is not None

    def _rescale(self):
        if self._pix is not None:
            self.setPixmap(self._pix.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                            Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._rescale()


class MainWindow(QMainWindow):
    rtc_event = pyqtSignal(dict)   # from the WebRTC thread
    frame_ready = pyqtSignal()     # a new frame is waiting in self._latest_frame

    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1040, 700)
        self.worker = None
        self.token = ""
        self.peer_id = ""
        self.host_peer = ""
        self.role = ""
        self.pending = {}
        self.participants = {}
        self.controller_allowed = set()
        self.keyboard_allowed = set()
        self.connected_ok = False
        self._sharing = False
        self._frame_lock = threading.Lock()
        self._latest_frame = None
        self._frame_pending = False

        root = QWidget()
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(22, 22, 22, 22)
        outer.setSpacing(18)
        left = QVBoxLayout()
        left.setSpacing(12)
        outer.addLayout(left, 0)
        right = QVBoxLayout()
        right.setSpacing(12)
        outer.addLayout(right, 1)
        layout = left

        title = QLabel("Humble Relay")
        title.setStyleSheet("font-size:26px;font-weight:800")
        layout.addWidget(title)
        note = QLabel("Private rooms with host approval. Share your screen and grant controller access to individual approved friends. Game audio is not enabled yet.")
        note.setWordWrap(True)
        note.setMaximumWidth(400)
        layout.addWidget(note)

        server_row = QHBoxLayout()
        self.server = QLineEdit("wss://your-relay.example")
        self.server.setPlaceholderText("https://your-relay-host")
        self.connect_btn = QPushButton("Connect to relay")
        self.connect_btn.clicked.connect(self.connect_relay)
        server_row.addWidget(self.server, 1)
        server_row.addWidget(self.connect_btn)
        layout.addLayout(server_row)

        self.status = QLabel("Not connected")
        self.status.setWordWrap(True)
        self.status.setMaximumWidth(400)
        self.status.setStyleSheet("color:#9b83bd;font-weight:600")
        layout.addWidget(self.status)

        name_row = QHBoxLayout()
        name_row.addWidget(QLabel("Display name"))
        self.name = QLineEdit("Player")
        self.name.setMaxLength(32)
        name_row.addWidget(self.name, 1)
        layout.addLayout(name_row)

        room_row = QHBoxLayout()
        self.create_btn = QPushButton("Create room")
        self.create_btn.clicked.connect(self.create_room)
        self.code = QLineEdit()
        self.code.setMaxLength(6)
        self.code.setPlaceholderText("6-character room code")
        self.code.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.join_btn = QPushButton("Request to join")
        self.join_btn.clicked.connect(self.join_room)
        room_row.addWidget(self.create_btn)
        room_row.addWidget(self.code)
        room_row.addWidget(self.join_btn)
        layout.addLayout(room_row)

        self.room_label = QLabel("No room")
        self.room_label.setStyleSheet("font-size:18px;font-weight:700")
        layout.addWidget(self.room_label)

        layout.addWidget(QLabel("Room participants"))
        self.participant_list = QListWidget()
        self.participant_list.currentItemChanged.connect(lambda *_: self._update_controller_button())
        self.participant_list.setMaximumHeight(105)
        layout.addWidget(self.participant_list)
        self.controller_btn = QPushButton("Enable controller for selected friend")
        self.controller_btn.clicked.connect(self.toggle_controller_permission)
        self.controller_btn.setEnabled(False)
        layout.addWidget(self.controller_btn)
        self.keyboard_btn = QPushButton("Enable keyboard for selected friend")
        self.keyboard_btn.clicked.connect(self.toggle_keyboard_permission)
        self.keyboard_btn.setEnabled(False)
        layout.addWidget(self.keyboard_btn)
        self.emergency_stop_btn = QPushButton("STOP ALL REMOTE INPUT")
        self.emergency_stop_btn.setObjectName("danger")
        self.emergency_stop_btn.clicked.connect(self.stop_all_remote_input)
        self.emergency_stop_btn.setEnabled(False)
        layout.addWidget(self.emergency_stop_btn)
        layout.addWidget(QLabel("Friend requests (host only)"))
        self.requests = QListWidget()
        layout.addWidget(self.requests, 1)
        action_row = QHBoxLayout()
        self.approve_btn = QPushButton("Approve selected")
        self.approve_btn.clicked.connect(lambda: self.decide_request(True))
        self.reject_btn = QPushButton("Reject selected")
        self.reject_btn.clicked.connect(lambda: self.decide_request(False))
        self.leave_btn = QPushButton("Leave / disconnect")
        self.leave_btn.clicked.connect(self.leave)
        action_row.addWidget(self.approve_btn)
        action_row.addWidget(self.reject_btn)
        action_row.addWidget(self.leave_btn)
        layout.addLayout(action_row)

        # ---- screen sharing panel ---------------------------------------
        head = QLabel("Screen sharing")
        head.setStyleSheet("font-size:20px;font-weight:800")
        right.addWidget(head)
        share_row = QHBoxLayout()
        self.monitor_combo = QComboBox()
        self._fill_monitors()
        self.share_btn = QPushButton("Share my screen")
        self.share_btn.clicked.connect(self.start_share)
        self.stop_share_btn = QPushButton("Stop sharing")
        self.stop_share_btn.setObjectName("danger")
        self.stop_share_btn.clicked.connect(self.stop_share)
        share_row.addWidget(self.monitor_combo, 1)
        share_row.addWidget(self.share_btn)
        share_row.addWidget(self.stop_share_btn)
        right.addLayout(share_row)
        self.preview = PreviewLabel("Create a room (host) or join one (friend).\n\n"
                                    "The host's screen appears here once they start sharing.")
        right.addWidget(self.preview, 1)
        self.share_note = QLabel("")
        self.share_note.setWordWrap(True)
        self.share_note.setStyleSheet("color:#9b83bd")
        right.addWidget(self.share_note)

        self.setStyleSheet("QMainWindow,QWidget{background:#130d1d;color:#f3eaff;font-family:'Segoe UI'} "
                           "QLineEdit,QListWidget,QComboBox{background:#21172f;border:1px solid #513675;border-radius:8px;padding:9px;color:white} "
                           "QPushButton{background:#7135b8;border:0;border-radius:8px;padding:10px 14px;color:white;font-weight:700} "
                           "QPushButton#danger{background:#b83557} "
                           "QPushButton:disabled{background:#40334f;color:#92869e}")

        # ---- WebRTC engine ----------------------------------------------
        self.rtc = None
        if RtcRunner is not None:
            self.rtc = RtcRunner(self._send_signal, on_frame=self._on_rtc_frame,
                                 on_event=self.rtc_event.emit)
            self.rtc_event.connect(self.on_rtc_event)
            self.frame_ready.connect(self._show_latest_frame)
        else:
            self.share_note.setText("Screen sharing is unavailable: " + RTC_ERROR +
                                    "  (install requirements_humble_companion_relay.txt)")

        self._ping_timer = QTimer(self)
        self._ping_timer.timeout.connect(self._ping)
        self._ping_timer.start(PING_INTERVAL_MS)

        self._set_room_controls(False)
        self._update_share_controls()

    # ---- helpers --------------------------------------------------------
    def _fill_monitors(self):
        try:
            import mss
            with (getattr(mss, "MSS", None) or mss.mss)() as sct:
                mons = sct.monitors[1:]
            for i, mon in enumerate(mons, 1):
                tag = " (Primary)" if i == 1 else ""
                self.monitor_combo.addItem(f"Monitor {i}{tag} — {mon['width']} × {mon['height']}", i)
            if not mons:
                raise RuntimeError("no monitors")
        except Exception:
            self.monitor_combo.clear()
            self.monitor_combo.addItem("Main monitor", 1)

    def _name_of(self, peer):
        return self.participants.get(str(peer), ("a friend", ""))[0]

    def _set_room_controls(self, enabled):
        self.create_btn.setEnabled(enabled)
        self.join_btn.setEnabled(enabled)
        self.approve_btn.setEnabled(enabled and self.role == "host")
        self.reject_btn.setEnabled(enabled and self.role == "host")

    def _update_share_controls(self):
        can_host = bool(self.rtc and self.role == "host" and self.token and self.connected_ok)
        self.share_btn.setEnabled(can_host and not self._sharing)
        self.stop_share_btn.setEnabled(bool(self.rtc and self._sharing))
        self.monitor_combo.setEnabled(can_host and not self._sharing)
        is_guest = self.role == "guest"           # friends never get share controls
        self.share_btn.setVisible(not is_guest)
        self.monitor_combo.setVisible(not is_guest)
        self.stop_share_btn.setVisible(self._sharing or self.role == "host")
        self.setWindowTitle(APP_NAME + ("  —  ● SHARING YOUR SCREEN" if self._sharing else ""))

    def _send_signal(self, peer, data):
        """Called from the WebRTC thread."""
        worker = self.worker
        if not worker or not self.token:
            return False
        return worker.send_json({"type": "signal", "token": self.token, "peer": peer, "data": data})

    def _ping(self):
        if self.token and self.worker:
            self.worker.send_json({"type": "ping", "token": self.token})

    # ---- relay connection -----------------------------------------------
    def connect_relay(self):
        if self.worker:
            return
        try:
            url = to_ws_url(self.server.text())
        except ValueError as exc:
            QMessageBox.warning(self, "Relay address", str(exc))
            return
        self.status.setText("Connecting…")
        self.connect_btn.setEnabled(False)
        self.worker = RelayWorker(url)
        self.worker.connected.connect(self.on_connected)
        self.worker.event.connect(self.on_event)
        self.worker.disconnected.connect(self.on_disconnected)
        self.worker.start()

    def on_connected(self):
        self.connected_ok = True
        self.status.setText("Connected to relay")
        self.connect_btn.setText("Connected")
        self._set_room_controls(True)
        self._update_share_controls()

    def send(self, payload):
        if not self.worker or not self.worker.send_json(payload):
            self.status.setText("Could not send message. Check relay connection.")

    def create_room(self):
        if self.token:
            self.status.setText("You are already in a room. Press Leave / disconnect first.")
            return
        self.role = "host"
        self.send({"type": "create", "name": self.name.text().strip() or "Host"})

    def join_room(self):
        if self.token:
            self.status.setText("You are already in a room. Press Leave / disconnect first.")
            return
        code = self.code.text().strip().upper()
        if len(code) != 6:
            QMessageBox.warning(self, "Room code", "Enter the full six-character room code.")
            return
        self.role = "guest"
        self.send({"type": "join", "code": code, "name": self.name.text().strip() or "Friend"})

    def on_event(self, msg):
        kind = msg.get("type")
        if kind == "created":
            self.token = msg.get("token", "")
            self.peer_id = msg.get("peer_id", "")
            self.role = "host"
            code = msg.get("code", "")
            self.room_label.setText(f"Your room code: {code}")
            self.code.setText(code)
            self.status.setText("Room created. Share the code only with friends you trust.")
            self._set_room_controls(True)
            self.preview.clear_video("You are the host.\n\nApprove friends, then press “Share my screen”.")
            self._update_share_controls()
        elif kind == "waiting_for_host":
            self.token = msg.get("token", "")
            self.peer_id = msg.get("peer_id", "")
            self.role = "guest"
            self.room_label.setText(f"Requested room: {self.code.text().strip().upper()}")
            self.status.setText("Join request sent. Waiting for host approval…")
            self._set_room_controls(False)
        elif kind == "join_request":
            peer = msg.get("peer", "")
            name = msg.get("name", "Friend")
            self.pending[peer] = name
            item = QListWidgetItem(f"{name}  ·  {peer[:8]}")
            item.setData(Qt.ItemDataRole.UserRole, peer)
            self.requests.addItem(item)
            self.status.setText(f"{name} wants to join. Approve only people you know.")
        elif kind == "approved":
            # NB: msg["peer_id"] is the HOST's peer id, not ours.
            self.host_peer = str(msg.get("peer_id", ""))
            if self.rtc and self.host_peer:
                self.rtc.set_host(self.host_peer)
            self.status.setText("The host approved your request. Waiting for them to share their screen…")
            self.preview.clear_video("Approved! Waiting for the host to share their screen…")
            self._update_share_controls()
        elif kind == "peer_approved":
            extra = " They will see your screen." if self._sharing else ""
            self.status.setText(f"{msg.get('name', 'Friend')} approved.{extra}")
        elif kind == "participant_joined":
            peer = str(msg.get("peer", ""))
            if peer:
                role = str(msg.get("role", "guest"))
                self.participants[peer] = (str(msg.get("name", "Friend")), role)
                self._refresh_participants()
                if self.rtc:
                    if role == "host" and self.role == "guest":
                        self.host_peer = peer
                        self.rtc.set_host(peer)
                    elif role == "guest" and self.role == "host":
                        self.rtc.guest_approved(peer)   # offers video if already sharing
        elif kind == "signal":
            peer, data = msg.get("peer"), msg.get("data")
            if self.rtc and isinstance(peer, str) and isinstance(data, dict):
                self.rtc.handle_signal(peer, data)
        elif kind == "peer_left":
            peer = str(msg.get("peer", ""))
            name = self._name_of(peer)
            self.controller_allowed.discard(peer)
            self.keyboard_allowed.discard(peer)
            self.participants.pop(peer, None)
            self._refresh_participants()
            if self.rtc:
                self.rtc.peer_left(peer)
            self.status.setText(f"{name} left the room.")
        elif kind == "host_left":
            self.participants.clear()
            self._refresh_participants()
            if self.rtc:
                self.rtc.close_all()
            self.preview.clear_video("The host closed the room.")
            self.status.setText("The host closed the room.")
            self.token = ""
            self.room_label.setText("No room")
            self._update_share_controls()
        elif kind == "rejected":
            self.status.setText("The host declined the request.")
            self.token = ""
            self.preview.clear_video("The host declined the request.")
        elif kind == "left":
            self.status.setText("You left the room.")
            self.token = ""
            self.room_label.setText("No room")
        elif kind == "error":
            self.status.setText("Relay: " + str(msg.get("error", "unknown error")))

    def _refresh_participants(self):
        self.participant_list.clear()
        for peer_id, (name, role) in self.participants.items():
            role_label = "Host" if role == "host" else "Guest"
            permissions = []
            if peer_id in self.controller_allowed: permissions.append("Gamepad ON")
            if peer_id in self.keyboard_allowed: permissions.append("Keyboard ON")
            suffix = " · " + " · ".join(permissions) if permissions else ""
            item = QListWidgetItem(f"{name}  ·  {role_label}{suffix}")
            item.setData(Qt.ItemDataRole.UserRole, peer_id)
            self.participant_list.addItem(item)
        self._update_controller_button()

    def _update_controller_button(self):
        item = self.participant_list.currentItem()
        peer = item.data(Qt.ItemDataRole.UserRole) if item else ""
        is_guest = bool(peer and self.participants.get(peer, ("", ""))[1] == "guest")
        self.controller_btn.setEnabled(bool(self.role == "host" and self.rtc and is_guest))
        self.controller_btn.setText("Disable controller for selected friend" if peer in self.controller_allowed
                                    else "Enable controller for selected friend")
        self.keyboard_btn.setEnabled(bool(self.role == "host" and self.rtc and is_guest))
        self.keyboard_btn.setText("Disable keyboard for selected friend" if peer in self.keyboard_allowed
                                  else "Enable keyboard for selected friend")
        self.emergency_stop_btn.setEnabled(bool(self.role == "host" and (self.controller_allowed or self.keyboard_allowed)))

    def toggle_controller_permission(self):
        item = self.participant_list.currentItem()
        if not item or self.role != "host" or not self.rtc:
            return
        peer = item.data(Qt.ItemDataRole.UserRole)
        if self.participants.get(peer, ("", ""))[1] != "guest":
            return
        allowed = peer not in self.controller_allowed
        self.rtc.set_controller_allowed(peer, allowed)
        if allowed:
            self.controller_allowed.add(peer)
        else:
            self.controller_allowed.discard(peer)
        self._refresh_participants()

    def toggle_keyboard_permission(self):
        item = self.participant_list.currentItem()
        if not item or self.role != "host" or not self.rtc:
            return
        peer = item.data(Qt.ItemDataRole.UserRole)
        if self.participants.get(peer, ("", ""))[1] != "guest":
            return
        allowed = peer not in self.keyboard_allowed
        if allowed:
            answer = QMessageBox.question(
                self, "Allow remote keyboard?",
                f"Allow {self._name_of(peer)} to send keyboard input to this PC? "
                "They will only be able to do this while the permission is enabled. "
                "Use the emergency stop button to revoke all remote input.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.rtc.set_keyboard_allowed(peer, allowed)
        if allowed:
            self.keyboard_allowed.add(peer)
        else:
            self.keyboard_allowed.discard(peer)
        self._refresh_participants()

    def stop_all_remote_input(self):
        if self.role != "host" or not self.rtc:
            return
        for peer in list(self.controller_allowed):
            self.rtc.set_controller_allowed(peer, False)
        for peer in list(self.keyboard_allowed):
            self.rtc.set_keyboard_allowed(peer, False)
        self.controller_allowed.clear()
        self.keyboard_allowed.clear()
        self._refresh_participants()
        self.status.setText("Emergency stop: all remote input permissions revoked.")

    def decide_request(self, approve):
        item = self.requests.currentItem()
        if not item:
            QMessageBox.information(self, "Select a request", "Choose a friend request first.")
            return
        peer = item.data(Qt.ItemDataRole.UserRole)
        self.send({"type": "approve" if approve else "reject", "token": self.token, "peer": peer})
        self.pending.pop(peer, None)
        self.requests.takeItem(self.requests.row(item))

    # ---- screen sharing: host ---------------------------------------------
    def confirm_share(self) -> bool:
        """Explicit consent before any pixels leave this PC."""
        monitor = self.monitor_combo.currentText()
        who = ", ".join(n for n, r in self.participants.values() if r == "guest") or "nobody yet"
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Share your screen?")
        box.setText(f"Share {monitor} live?")
        box.setInformativeText(
            f"Everyone approved in this room can watch everything on that monitor — including "
            f"notifications, messages and any open windows. Currently approved: {who}. "
            f"Friends you approve later will also see it while you are sharing.\n\n"
            f"Close private windows first. You can stop at any time.")
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        return box.exec() == QMessageBox.StandardButton.Yes

    def make_grabber(self):
        if os.environ.get("HUMBLE_TEST_PATTERN") == "1":
            return TestPatternGrabber()
        return MssGrabber(int(self.monitor_combo.currentData() or 1))

    def start_share(self):
        if not self.rtc or self.role != "host" or not self.token or self._sharing:
            return
        if not self.confirm_share():
            self.status.setText("Screen sharing cancelled — nothing was shared.")
            return
        self._sharing = True
        self.rtc.start_sharing(self.make_grabber())
        self._update_share_controls()

    def stop_share(self):
        if not self.rtc or not self._sharing:
            return
        self.rtc.stop_sharing()   # on_rtc_event("sharing_stopped") finishes the UI reset

    # ---- WebRTC events / frames -------------------------------------------
    def _on_rtc_frame(self, arr):
        """WebRTC thread: hand the newest frame to the GUI, dropping stale ones."""
        h, w = arr.shape[:2]
        img = QImage(arr.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()
        with self._frame_lock:
            self._latest_frame = img
            already = self._frame_pending
            self._frame_pending = True
        if not already:
            self.frame_ready.emit()

    def _show_latest_frame(self):
        with self._frame_lock:
            img, self._latest_frame = self._latest_frame, None
            self._frame_pending = False
        if img is not None:
            self.preview.show_image(img)

    def on_rtc_event(self, ev):
        kind = ev.get("event")
        if kind == "sharing_started":
            n = sum(1 for _, r in self.participants.values() if r == "guest")
            self.share_note.setText(f"Sharing {self.monitor_combo.currentText()} with {n} approved friend(s). "
                                    "Your friends see everything on this monitor.")
            self.status.setText("● You are sharing your screen.")
            self.preview.clear_video("You are sharing your screen.\n\nFriends see it live. "
                                     "(Your own preview is hidden to avoid a mirror tunnel.)")
        elif kind == "sharing_stopped":
            was_sharing = self._sharing
            self._sharing = False
            self.controller_allowed.clear()
            self.keyboard_allowed.clear()
            self._refresh_participants()
            self.share_note.setText("")
            if was_sharing:            # not when we are leaving the room anyway
                self.status.setText("Screen sharing stopped.")
                self.preview.clear_video("Screen sharing stopped.")
            self._update_share_controls()
        elif kind == "viewing":
            self.status.setText("Watching the host's screen.")
        elif kind == "share_stopped":
            self.status.setText("The host stopped sharing.")
        elif kind == "video_ended":
            if self.role == "guest":
                self.preview.clear_video("The host is not sharing right now.")
        elif kind == "controller_enabled":
            self.status.setText(f"Controller access enabled for {self._name_of(ev.get('peer'))}.")
            self._refresh_participants()
        elif kind == "controller_disabled":
            self.status.setText(f"Controller access disabled for {self._name_of(ev.get('peer'))}.")
            self._refresh_participants()
        elif kind == "controller_unavailable":
            QMessageBox.warning(self, "Virtual controller unavailable", str(ev.get("message", "Install the optional virtual controller components.")))
            peer = str(ev.get("peer", ""))
            self.controller_allowed.discard(peer)
            self._refresh_participants()
        elif kind == "controller_error":
            self.status.setText("Controller input: " + str(ev.get("message", "error")))
        elif kind == "keyboard_enabled":
            self.status.setText(f"Keyboard access enabled for {self._name_of(ev.get('peer'))}.")
            self._refresh_participants()
        elif kind == "keyboard_disabled":
            self.status.setText(f"Keyboard access disabled for {self._name_of(ev.get('peer'))}.")
            self._refresh_participants()
        elif kind == "keyboard_unavailable":
            QMessageBox.warning(self, "Keyboard input unavailable", str(ev.get("message", "Keyboard input is unavailable.")))
            self.keyboard_allowed.discard(str(ev.get("peer", "")))
            self._refresh_participants()
        elif kind == "keyboard_error":
            self.status.setText("Keyboard input: " + str(ev.get("message", "error")))
        elif kind == "connection_state":
            state, peer = ev.get("state"), ev.get("peer")
            if state == "failed":
                who = self._name_of(peer) if self.role == "host" else "the host"
                self.status.setText(f"Video connection with {who} failed. Some networks need a TURN "
                                    "server — see the README (humble_ice_servers.json).")
            elif state == "connected" and self.role == "host":
                self.status.setText(f"Video connected to {self._name_of(peer)}.")
        elif kind == "error":
            self.status.setText(str(ev.get("message", "Video error")))
            if self._sharing and "capture" in str(ev.get("message", "")).lower():
                self.stop_share()

    # ---- leaving ------------------------------------------------------------
    def _reset_room_state(self):
        self.token = ""
        self.peer_id = ""
        self.host_peer = ""
        self.role = ""
        self._sharing = False
        self.pending.clear()
        self.participants.clear()
        self.controller_allowed.clear()
        self.keyboard_allowed.clear()
        self.requests.clear()
        self._refresh_participants()
        self.room_label.setText("No room")
        self.share_note.setText("")
        self.preview.clear_video()

    def leave(self):
        if self.token:
            self.send({"type": "leave", "token": self.token})
        if self.rtc:
            self.rtc.close_all()
        self._reset_room_state()
        if self.worker:
            self.worker.stop()
            self.worker = None
        self.connected_ok = False
        self.connect_btn.setEnabled(True)
        self.connect_btn.setText("Connect to relay")
        self.status.setText("Disconnected")
        self._set_room_controls(False)
        self._update_share_controls()

    def on_disconnected(self, reason):
        if self.worker:
            self.worker = None
        if self.rtc:
            self.rtc.close_all()
        self._reset_room_state()
        self.connected_ok = False
        self.connect_btn.setEnabled(True)
        self.connect_btn.setText("Connect to relay")
        self._set_room_controls(False)
        self._update_share_controls()
        self.status.setText("Relay disconnected: " + (reason or "connection closed"))

    def closeEvent(self, event):
        self.leave()
        if self.rtc:
            self.rtc.shutdown()
        event.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())
