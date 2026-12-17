HUMBLE PRIVATE RELAY - MILESTONE 8: SCREEN SHARING OVER WEBRTC
==============================================================

WHAT'S NEW IN MILESTONE 9 (MOBILE PREVIEW)
------------------------------------------
* The relay serves a phone-friendly browser client at /mobile over the same HTTPS origin.
* iPhone and Android browsers can enter the existing six-character room code and request
  to join. The host still has to approve each guest before WebRTC negotiation begins.
* The phone receives the host's live screen through WebRTC and shows touchscreen controls.
* Controller and keyboard access are OFF by default. The host selects an approved guest in the Companion and explicitly enables each permission. Keyboard access is Windows-host-only. The host can revoke either permission at any time and use STOP ALL REMOTE INPUT as an emergency stop.
* Phone controls travel over the existing WebRTC data channel, not through the relay server.
* Windows virtual Xbox controller support is optional and requires vgamepad plus the
  ViGEmBus driver. Install requirements_humble_controller.txt on the host PC.

WHAT'S NEW IN MILESTONE 8
-------------------------
* The host can share one monitor, live, with every approved friend (video only).
  Video goes peer-to-peer (WebRTC) from the host to each friend; the relay server
  only passes the connection set-up messages and never sees your video.
* "Share my screen" always asks first. The dialog names the monitor and lists who
  is approved; the default button is No. Friends approved later also see the screen
  while you are sharing (the dialog says so). "Stop sharing" ends it at once.
* Friends see the host's screen in the Companion's preview. If the host stops, the
  friend is told immediately.
* The host picks which monitor to share. Friends never see share controls.
* Launcher: the Friends page now has an "Internet rooms" card with an
  "Open Internet Rooms" button that starts the Companion (.exe or .py beside the
  launcher). NOTE: earlier milestone notes claimed this button existed, but it was
  missing from the launcher.py in the Milestone 7 package. It is really there now.
* Relay: new keep-alive "ping". Rooms used to expire after 15 idle minutes (30 min
  maximum), which would block approving friends during a long session. The Companion
  pings every 60 s; the maximum room life default is now 6 hours (HUMBLE_ROOM_TTL).
* Fixed: when a friend was approved, the Companion overwrote its own peer id with the
  host's. Also: you can no longer create/join a second room while in one.

WHAT STILL DOES NOT EXIST
-------------------------
* No game audio.
* Remote keyboard input is now available when the Windows host explicitly enables it for an approved guest. The mobile client can use a physical keyboard or on-screen keys. The host can revoke permission or use the emergency stop. Mouse input is not implemented.
* No TURN server is provided. Many home networks connect with STUN alone, but some
  (strict NAT, some mobile/corporate networks) need TURN. Without it, those friends
  will see "Video connection failed". See "STUN / TURN" below.
* No public relay is hosted for you (see "Real internet use").
* Not tested here on real Windows hardware across two different networks. See "What
  was and was not tested".

MILESTONE 9 PHONE SETUP
----------------------
1. Host the relay behind HTTPS/WSS and keep /mobile available on that same domain.
2. Open https://YOUR-RELAY-HOST/mobile on the phone.
3. Enter the same six-character code shown in the Windows Companion and request to join.
4. The host approves the phone, then starts screen sharing as usual.
5. To enable phone controls, install the optional controller requirements and ViGEmBus
   driver on the Windows host. Select the phone in Room participants and enable access.
   Controller access is per guest and OFF until the host explicitly enables it.
6. For keyboard input, the host selects the approved guest and enables keyboard permission. The guest can then tap the keyboard panel or use a connected physical keyboard. The host can disable permission at any time; leaving the room or stopping sharing releases held keys.
7. Use a TURN server when direct WebRTC connections fail. Configure matching ICE servers
   in humble_ice_servers.json on the host and HUMBLE_ICE_SERVERS_JSON on the relay.
   The /ice endpoint is public so use short-lived TURN credentials, not permanent secrets.

This is a preview implementation. Browser/device compatibility, public deployment, TURN,
real cross-network latency, and the virtual gamepad driver must be tested on your hardware.
The relay itself must use HTTPS/WSS; opening the page from localhost is only for local tests.

FILES
-----
launcher.py                              Humble Launcher (Friends page has Internet rooms)
HumbleRelayCompanion.py                  Rooms + screen sharing app
humble_rtc.py                            WebRTC engine + screen capture (keep beside the Companion)
humble_relay_server.py                   Private room / signaling server
requirements_humble_relay.txt            Server dependencies
requirements_humble_companion_relay.txt  Companion dependencies (PyQt6, aiortc, mss, numpy, ...)
requirements_humble_controller.txt        Optional vgamepad dependency for phone controls
HumbleRelayMobile.html                    Phone browser client served at /mobile
humble_ice_servers.example.json          Example STUN/TURN config (rename to use)
test_humble_relay.py                     Relay tests
test_humble_rtc.py                       WebRTC tests (real video through the real relay)
test_companion_e2e.py                    Drives two real Companion windows, headless
test_launcher_hook.py                    Tests the launcher button (uses a stub companion)
test_real_capture.py                     OPTIONAL real-screen test (flashes your screen red)
start_humble_relay.bat / run_relay_companion.bat / run_tests.bat

TRY IT ON ONE PC (two Companion windows)
-----------------------------------------
1. Run start_humble_relay.bat (leave it open).
2. Run run_relay_companion.bat twice (two windows). Relay address: ws://127.0.0.1:8765
3. Window A: Connect, Create room. Window B: Connect, enter the code, Request to join.
4. Window A: select the request, Approve selected.
5. Window A: Share my screen -> confirm. Window B shows the video.
   Tip: sharing the monitor that the Companion itself is on makes a "mirror tunnel".
   To test with a harmless pattern instead of your screen, start window A with the
   environment variable HUMBLE_TEST_PATTERN=1 (PowerShell: $env:HUMBLE_TEST_PATTERN="1").

REAL INTERNET USE
-----------------
127.0.0.1 only works on the same PC. Friends on other networks need a relay address
they can reach, ideally wss:// (TLS) via a reverse proxy or a host that provides HTTPS.
Do not expose the plain development listener directly to the internet. Anyone who
knows a room code can only send a join REQUEST; nothing is shared until the host
approves, and the host must press Share separately.

STUN / TURN
-----------
By default the Companion uses a public Google STUN server. To use your own STUN or a
TURN server, copy humble_ice_servers.example.json to humble_ice_servers.json (same
folder as the Companion) and edit it. A bad file is ignored (default STUN is used).
TURN relays video through a server, so it uses that server's bandwidth.

THE LAUNCHER BUTTON
-------------------
Friends page -> "Internet rooms" -> "Open Internet Rooms". It looks for
HumbleRelayCompanion.exe, then HumbleRelayCompanion.py, in the launcher's own folder.
Running from source also needs humble_rtc.py in that folder. If you run the launcher
as an .exe and use the .py Companion, Python must be installed (py or python on PATH).

BUILDING THE COMPANION EXE (not tested here - Windows build was not available)
------------------------------------------------------------------------------
   py -m pip install pyinstaller
   py -m PyInstaller --onefile --windowed --name HumbleRelayCompanion ^
       --collect-all aiortc --collect-all av --collect-all aioice --collect-all pylibsrtp ^
       HumbleRelayCompanion.py
aiortc/av bundle native libraries; if the .exe starts but says screen sharing is
unavailable, the --collect-all options (or a hidden import) need adjusting.
Copy dist\HumbleRelayCompanion.exe beside the launcher.

TESTS
-----
   py -m pip install -r requirements_humble_relay.txt -r requirements_humble_companion_relay.txt
   py -m unittest -v test_humble_relay.py test_humble_rtc.py test_companion_e2e.py test_launcher_hook.py
(or run_tests.bat). Optional real-screen test: set HUMBLE_REAL_CAPTURE_TEST=1 then
   py -m unittest -v test_real_capture.py

WHAT WAS AND WAS NOT TESTED
---------------------------
Tested (automated, on Linux, Python 3.12, aiortc 1.17, PyQt6 6.12, mss 10.2):
* Relay: rooms, approval, signaling, disconnect notices, keep-alive/expiry.
* Real WebRTC video host -> friend through the real relay: frames arrive with the
  right size and colours, colours change over time (live, not frozen), stop-sharing
  notice, restart sharing, two viewers at once, a friend approved mid-share,
  host cleanup when a friend disconnects abruptly.
* Security checks: a friend ignores offers not from the host; the host ignores
  unsolicited answers; malformed signaling data does not crash anything.
* Two real Companion windows end to end (buttons, confirmation dialog incl. "No",
  relay messages, WebRTC, preview widget), headless.
* Real screen capture (mss) on a virtual 1280x720 monitor -> WebRTC -> decoded red frames.
* The launcher button on the real Friends page, with a stub companion.
NOT tested: Windows; real GPUs/games (borderless/fullscreen capture behaviour varies);
multiple physical monitors; two different home networks / NAT / TURN; frame rate and
latency under real network conditions; the PyInstaller exe; the cosmetics of the new
launcher card on a real screen.

NEXT MILESTONES
---------------
1. Test mobile viewing and controller input across two real networks with TURN.
2. Improve browser/device compatibility, controller layouts and connection recovery.
3. Game audio (separate opt-in and bandwidth testing).
4. Windows packaging and end-to-end tests on real iPhone/Android devices.
