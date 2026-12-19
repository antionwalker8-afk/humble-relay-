"""Humble Relay Guest - watch and control a host-approved PC session."""
import json
import sys
import threading

from PyQt6.QtCore import QThread, QTimer, pyqtSignal, Qt
from PyQt6.QtGui import QImage, QPixmap
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QMessageBox
)
import websocket

from humble_rtc import RtcRunner, KEYBOARD_VK

APP_NAME = "Humble Relay Guest"
DEFAULT_SERVER = "https://humble-relay-overhaul.onrender.com"


def to_ws_url(value: str) -> str:
    value = value.strip().rstrip("/")
    if not value:
        raise ValueError("Enter the relay server address.")
    if value.startswith("https://"):
        value = "wss://" + value[8:]
    elif value.startswith("http://"):
        value = "ws://" + value[7:]
    elif not value.startswith(("ws://", "wss://")):
        value = "wss://" + value
    if not value.split("://", 1)[-1]:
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
        self._lock = threading.Lock()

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
            with self._lock:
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


class VideoLabel(QLabel):
    def __init__(self):
        super().__init__("Connect and enter your friend's six-character room code.")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(640, 360)
        self.setWordWrap(True)
        self.setStyleSheet(
            "background:#09070d;border:1px solid #4b3762;border-radius:12px;"
            "color:#c8b8da;font-size:15px;padding:12px"
        )
        self._pix = None

    def show_frame(self, image):
        self._pix = QPixmap.fromImage(image)
        self._rescale()

    def clear(self, message):
        self._pix = None
        self.setPixmap(QPixmap())
        self.setText(message)

    def _rescale(self):
        if self._pix:
            self.setPixmap(self._pix.scaled(
                self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation
            ))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._rescale()


class GuestWindow(QMainWindow):
    frame_ready = pyqtSignal()
    rtc_event = pyqtSignal(dict)

    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1120, 760)
        self.worker = None
        self.rtc = None
        self.token = ""
        self.peer_id = ""
        self.host_peer = ""
        self.connected_ok = False
        self.keyboard_allowed = False
        self.controller_allowed = False
        self.held_keys = set()
        self._frame_lock = threading.Lock()
        self._latest_frame = None
        self._frame_pending = False
        self._joystick = None
        self._pygame = None
        self._last_pad_state = None

        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        title = QLabel("Humble Relay Guest")
        title.setStyleSheet("font-size:26px;font-weight:800")
        layout.addWidget(title)
        layout.addWidget(QLabel(
            "Join a friend's room to watch their screen. Keyboard and controller "
            "input work only after the host enables permission."
        ))

        connect_row = QHBoxLayout()
        self.server = QLineEdit(DEFAULT_SERVER)
        self.server.setPlaceholderText("Render relay address")
        self.connect_btn = QPushButton("Connect")
        self.connect_btn.clicked.connect(self.connect_relay)
        connect_row.addWidget(self.server, 1)
        connect_row.addWidget(self.connect_btn)
        layout.addLayout(connect_row)

        join_row = QHBoxLayout()
        self.name = QLineEdit("Friend")
        self.name.setMaxLength(32)
        self.name.setPlaceholderText("Your display name")
        self.code = QLineEdit()
        self.code.setMaxLength(6)
        self.code.setPlaceholderText("6-character room code")
        self.code.setMaxLength(6)
        self.join_btn = QPushButton("Join room")
        self.join_btn.clicked.connect(self.join_room)
        self.leave_btn = QPushButton("Leave")
        self.leave_btn.clicked.connect(self.leave)
        self.leave_btn.setEnabled(False)
        join_row.addWidget(self.name)
        join_row.addWidget(self.code)
        join_row.addWidget(self.join_btn)
        join_row.addWidget(self.leave_btn)
        layout.addLayout(join_row)

        self.status = QLabel("Not connected")
        self.status.setWordWrap(True)
        self.status.setStyleSheet("color:#bba2d6;font-weight:600")
        layout.addWidget(self.status)

        permission_row = QHBoxLayout()
        self.keyboard_status = QLabel("Keyboard: waiting for host permission")
        self.controller_status = QLabel("Controller: waiting for host permission")
        permission_row.addWidget(self.keyboard_status, 1)
        permission_row.addWidget(self.controller_status, 1)
        layout.addLayout(permission_row)

        self.video = VideoLabel()
        self.video.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        layout.addWidget(self.video, 1)
        self.video.setToolTip("Click the video, then use your keyboard. Host permission is required.")

        self.setStyleSheet(
            "QMainWindow,QWidget{background:#130d1d;color:#f3eaff;font-family:'Segoe UI'}"
            "QLineEdit{background:#21172f;border:1px solid #513675;border-radius:8px;"
            "padding:10px;color:white}"
            "QPushButton{background:#7135b8;border:0;border-radius:8px;padding:10px 16px;"
            "color:white;font-weight:700}"
            "QPushButton:disabled{background:#40334f;color:#92869e}"
        )

        self.rtc = RtcRunner(
            self._send_signal, on_frame=self._on_frame, on_event=self.rtc_event.emit
        )
        self.rtc_event.connect(self.on_rtc_event)
        self.frame_ready.connect(self._show_latest_frame)

        self.ping_timer = QTimer(self)
        self.ping_timer.timeout.connect(self._ping)
        self.ping_timer.start(60000)

        self.gamepad_timer = QTimer(self)
        self.gamepad_timer.timeout.connect(self.poll_gamepad)
        self.gamepad_timer.start(40)
        self._init_gamepad()

    def _init_gamepad(self):
        try:
            import pygame
            pygame.init()
            pygame.joystick.init()
            self._pygame = pygame
            if pygame.joystick.get_count():
                self._joystick = pygame.joystick.Joystick(0)
                self._joystick.init()
                self.status.setText(
                    f"Controller detected: {self._joystick.get_name()}. Connect to a room to use it."
                )
        except Exception:
            self._pygame = None
            self._joystick = None

    def connect_relay(self):
        if self.worker:
            return
        try:
            url = to_ws_url(self.server.text())
        except ValueError as exc:
            QMessageBox.warning(self, "Relay address", str(exc))
            return
        self.status.setText("Connecting to Render…")
        self.connect_btn.setEnabled(False)
        self.worker = RelayWorker(url)
        self.worker.connected.connect(self.on_connected)
        self.worker.event.connect(self.on_event)
        self.worker.disconnected.connect(self.on_disconnected)
        self.worker.start()

    def on_connected(self):
        self.connected_ok = True
        self.status.setText("Connected. Enter the room code and click Join room.")
        self.connect_btn.setText("Connected")
        self.join_btn.setEnabled(True)

    def join_room(self):
        if not self.worker or not self.connected_ok:
            QMessageBox.information(self, "Not connected", "Connect to the relay first.")
            return
        if self.token:
            QMessageBox.information(self, "Already joined", "Leave your current room first.")
            return
        code = self.code.text().strip().upper()
        if len(code) != 6:
            QMessageBox.warning(self, "Room code", "Enter the full six-character room code.")
            return
        self.send({"type": "join", "code": code, "name": self.name.text().strip() or "Friend"})
        self.status.setText("Join request sent. Waiting for the host to approve you…")

    def send(self, payload):
        if not self.worker or not self.worker.send_json(payload):
            self.status.setText("Could not send message. Check your relay connection.")

    def _send_signal(self, peer, data):
        if not self.worker or not self.token:
            return False
        return self.worker.send_json({
            "type": "signal", "token": self.token, "peer": peer, "data": data
        })

    def _ping(self):
        if self.token and self.worker:
            self.worker.send_json({"type": "ping", "token": self.token})

    def on_event(self, msg):
        kind = msg.get("type")
        if kind == "waiting_for_host":
            self.token = msg.get("token", "")
            self.peer_id = msg.get("peer_id", "")
            self.status.setText("Waiting for your friend to approve the join request…")
            self.join_btn.setEnabled(False)
            self.leave_btn.setEnabled(True)
        elif kind == "approved":
            self.host_peer = str(msg.get("peer_id", ""))
            if self.host_peer:
                self.rtc.set_host(self.host_peer)
            self.status.setText("Approved! Waiting for your friend to start screen sharing…")
            self.video.clear("Approved — waiting for the host's screen…")
        elif kind == "participant_joined":
            if msg.get("role") == "host":
                self.host_peer = str(msg.get("peer", ""))
                if self.host_peer:
                    self.rtc.set_host(self.host_peer)
        elif kind == "signal":
            peer, data = msg.get("peer"), msg.get("data")
            if self.rtc and isinstance(peer, str) and isinstance(data, dict):
                self.rtc.handle_signal(peer, data)
        elif kind == "host_left":
            self.rtc.close_all()
            self.token = ""
            self.host_peer = ""
            self._set_permissions(False, False)
            self.video.clear("The host closed the room.")
            self.status.setText("The host closed the room.")
            self.leave_btn.setEnabled(False)
            self.join_btn.setEnabled(True)
        elif kind == "rejected":
            self.token = ""
            self.status.setText("The host declined the join request.")
            self.video.clear("The host declined the request.")
            self.leave_btn.setEnabled(False)
            self.join_btn.setEnabled(True)
        elif kind == "error":
            self.status.setText("Relay: " + str(msg.get("error", "unknown error")))
        elif kind == "left":
            self.token = ""
            self.status.setText("You left the room.")
            self.join_btn.setEnabled(True)
            self.leave_btn.setEnabled(False)

    def _set_permissions(self, keyboard, controller):
        self.keyboard_allowed = bool(keyboard)
        self.controller_allowed = bool(controller)
        self.keyboard_status.setText(
            "Keyboard: ENABLED" if self.keyboard_allowed else "Keyboard: not enabled"
        )
        self.controller_status.setText(
            "Controller: ENABLED" if self.controller_allowed else "Controller: not enabled"
        )
        if not self.keyboard_allowed:
            self.held_keys.clear()
            if self.rtc and self.host_peer:
                self.rtc.send_keyboard_state([])
        if not self.controller_allowed:
            self._last_pad_state = None
            if self.rtc and self.host_peer:
                self.rtc.send_controller_state({"buttons": {}})

    def on_rtc_event(self, ev):
        kind = ev.get("event")
        if kind == "viewing":
            self.status.setText("Watching the host's screen. Click the video to use your keyboard.")
        elif kind == "video_ended":
            self.video.clear("The host is not sharing right now.")
        elif kind == "share_stopped":
            self.video.clear("The host stopped sharing.")
        elif kind == "keyboard_permission":
            self._set_permissions(ev.get("allowed"), self.controller_allowed)
        elif kind == "controller_permission":
            self._set_permissions(self.keyboard_allowed, ev.get("allowed"))
        elif kind == "connection_state":
            state = ev.get("state")
            if state == "failed":
                self.status.setText(
                    "Video connection failed. This network may require a TURN server."
                )
            elif state == "connected":
                self.status.setText("Video connection established.")
        elif kind == "error":
            self.status.setText(str(ev.get("message", "Video error")))

    def _on_frame(self, arr):
        h, w = arr.shape[:2]
        image = QImage(arr.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()
        with self._frame_lock:
            self._latest_frame = image
            pending = self._frame_pending
            self._frame_pending = True
        if not pending:
            self.frame_ready.emit()

    def _show_latest_frame(self):
        with self._frame_lock:
            image, self._latest_frame = self._latest_frame, None
            self._frame_pending = False
        if image is not None:
            self.video.show_frame(image)

    @staticmethod
    def _qt_key_to_code(key):
        q = Qt.Key
        if q.Key_A <= key <= q.Key_Z:
            return "Key" + chr(int(key))
        if q.Key_0 <= key <= q.Key_9:
            return "Digit" + chr(int(key))
        mapping = {
            q.Key_Up: "ArrowUp", q.Key_Down: "ArrowDown",
            q.Key_Left: "ArrowLeft", q.Key_Right: "ArrowRight",
            q.Key_Return: "Enter", q.Key_Enter: "Enter",
            q.Key_Escape: "Escape", q.Key_Space: "Space",
            q.Key_Tab: "Tab", q.Key_Backspace: "Backspace",
            q.Key_Delete: "Delete", q.Key_Insert: "Insert",
            q.Key_Home: "Home", q.Key_End: "End",
            q.Key_PageUp: "PageUp", q.Key_PageDown: "PageDown",
            q.Key_Shift: "ShiftLeft", q.Key_Control: "ControlLeft",
            q.Key_Alt: "AltLeft",
        }
        for n in range(1, 13):
            if key == getattr(q, f"Key_F{n}"):
                return f"F{n}"
        return mapping.get(key)

    def _send_keys(self):
        if self.rtc and self.host_peer and self.keyboard_allowed:
            self.rtc.send_keyboard_state(sorted(self.held_keys))

    def keyPressEvent(self, event):
        if self.keyboard_allowed and not event.isAutoRepeat():
            code = self._qt_key_to_code(event.key())
            if code in KEYBOARD_VK:
                self.held_keys.add(code)
                self._send_keys()
                event.accept()
                return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if self.keyboard_allowed and not event.isAutoRepeat():
            code = self._qt_key_to_code(event.key())
            if code in self.held_keys:
                self.held_keys.discard(code)
                self._send_keys()
                event.accept()
                return
        super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        if self.held_keys:
            self.held_keys.clear()
            self._send_keys()
        super().focusOutEvent(event)

    def poll_gamepad(self):
        if not self.controller_allowed or not self._joystick or not self.rtc or not self.host_peer:
            return
        try:
            self._pygame.event.pump()
            joy = self._joystick
            buttons = {
                "a": bool(joy.get_numbuttons() > 0 and joy.get_button(0)),
                "b": bool(joy.get_numbuttons() > 1 and joy.get_button(1)),
                "x": bool(joy.get_numbuttons() > 2 and joy.get_button(2)),
                "y": bool(joy.get_numbuttons() > 3 and joy.get_button(3)),
                "lb": bool(joy.get_numbuttons() > 4 and joy.get_button(4)),
                "rb": bool(joy.get_numbuttons() > 5 and joy.get_button(5)),
                "back": bool(joy.get_numbuttons() > 6 and joy.get_button(6)),
                "start": bool(joy.get_numbuttons() > 7 and joy.get_button(7)),
                "ls": bool(joy.get_numbuttons() > 8 and joy.get_button(8)),
                "rs": bool(joy.get_numbuttons() > 9 and joy.get_button(9)),
            }
            hats = joy.get_hat(0) if joy.get_numhats() else (0, 0)
            buttons.update({
                "dpadLeft": hats[0] < 0, "dpadRight": hats[0] > 0,
                "dpadUp": hats[1] > 0, "dpadDown": hats[1] < 0,
            })
            axes = [joy.get_axis(i) for i in range(joy.get_numaxes())]
            def get_axis(i):
                return max(-1.0, min(1.0, float(axes[i]))) if len(axes) > i else 0.0
            left_trigger = max(0.0, min(1.0, (get_axis(4) + 1.0) / 2.0)) if len(axes) > 4 else 0.0
            right_trigger = max(0.0, min(1.0, (get_axis(5) + 1.0) / 2.0)) if len(axes) > 5 else 0.0
            buttons["lt"] = left_trigger > 0.55
            buttons["rt"] = right_trigger > 0.55
            state = {
                "buttons": buttons,
                "leftX": get_axis(0), "leftY": get_axis(1),
                "rightX": get_axis(2), "rightY": get_axis(3),
                "leftTrigger": left_trigger, "rightTrigger": right_trigger,
            }
            packed = json.dumps(state, sort_keys=True)
            if packed != self._last_pad_state:
                self.rtc.send_controller_state(state)
                self._last_pad_state = packed
        except Exception:
            self._joystick = None
            self.controller_status.setText("Controller: could not read device")

    def leave(self):
        if self.token and self.worker:
            self.send({"type": "leave", "token": self.token})
        self.token = ""
        self.host_peer = ""
        self._set_permissions(False, False)
        if self.rtc:
            self.rtc.close_all()
        if self.worker:
            self.worker.stop()
            self.worker = None
        self.connected_ok = False
        self.connect_btn.setEnabled(True)
        self.connect_btn.setText("Connect")
        self.join_btn.setEnabled(False)
        self.leave_btn.setEnabled(False)
        self.status.setText("Disconnected")
        self.video.clear("Connect and enter your friend's six-character room code.")

    def on_disconnected(self, reason):
        self.worker = None
        self.token = ""
        self.host_peer = ""
        self._set_permissions(False, False)
        if self.rtc:
            self.rtc.close_all()
        self.connected_ok = False
        self.connect_btn.setEnabled(True)
        self.connect_btn.setText("Connect")
        self.join_btn.setEnabled(False)
        self.leave_btn.setEnabled(False)
        self.status.setText("Relay disconnected: " + (reason or "connection closed"))

    def closeEvent(self, event):
        self.leave()
        if self.rtc:
            self.rtc.shutdown()
        if self._pygame:
            try:
                self._pygame.quit()
            except Exception:
                pass
        event.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = GuestWindow()
    window.show()
    sys.exit(app.exec())
