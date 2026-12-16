import sys, os, re, json, shutil, random, math, urllib.request, subprocess, threading
from pathlib import Path
from PyQt6.QtCore import (Qt, QTimer, QSize, QRectF, QPointF, pyqtSignal, QObject,
                          QPropertyAnimation)
from PyQt6.QtGui import (QColor, QPainter, QPixmap, QIcon, QFont, QPainterPath,
                         QLinearGradient, QRadialGradient, QPen, QBrush)
from PyQt6.QtWidgets import (QApplication, QWidget, QMainWindow, QListWidget,
                             QListWidgetItem, QListView, QLineEdit, QPushButton,
                             QHBoxLayout, QVBoxLayout, QLabel, QMenu, QFileDialog,
                             QAbstractItemView)

APP = "Humble Launcher"
DATA = Path(os.getenv("APPDATA", Path.home())) / "HumbleLauncher"
COVERS, CACHE = DATA / "covers", DATA / "cache"
CONFIG = DATA / "config.json"
for d in (COVERS, CACHE):
    d.mkdir(parents=True, exist_ok=True)
import ctypes, difflib, urllib.parse, struct
from PyQt6.QtGui import QColor as _QC
try:
    _theme = json.loads(CONFIG.read_text()).get("settings", {}).get("theme", "Purple")
except Exception:
    _theme = "Purple"
THEMES = {"Purple": 268, "Blue": 215, "Pink": 325, "Green": 145, "Orange": 28}
THEME_DELTA = (THEMES.get(_theme, 268) - 268) / 360.0
def _shift(c):
    h, sa, l, a = c.getHslF()
    if THEME_DELTA and h >= 0 and 0.69 <= h <= 0.82 and sa > 0.2:
        c.setHslF((h + THEME_DELTA) % 1.0, sa, l, a)
    return c
class QColor(_QC):
    def __init__(s, *a):
        super().__init__(*a)
        if s.isValid():
            _shift(s)
def themed(t):
    if not THEME_DELTA:
        return t
    def hx(m):
        c = _QC("#" + m.group(1)); _shift(c); return c.name()
    def rg(m):
        c = _QC(int(m.group(1)), int(m.group(2)), int(m.group(3))); _shift(c)
        return f"rgba({c.red()},{c.green()},{c.blue()}"
    t = re.sub(r"#([0-9a-fA-F]{6})\b", hx, t)
    return re.sub(r"rgba\((\d+),\s*(\d+),\s*(\d+)", rg, t)
_ow = QWidget.setStyleSheet
def _ss(w, t):
    _ow(w, themed(t))
QWidget.setStyleSheet = _ss
PURPLE = QColor(157, 78, 255)
ACC = _QC(); ACC.setHsvF(max(0, PURPLE.hsvHueF()), .8, 1.0)
CW, CH = 180, 270

# ---------------------------------------------------------------- game discovery
def steam_games():
    root = None
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam")
        root = Path(winreg.QueryValueEx(k, "SteamPath")[0])
    except Exception:
        for p in (r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam"):
            if Path(p).exists():
                root = Path(p)
    if not root:
        return []
    libs = [root]
    vdf = root / "steamapps" / "libraryfolders.vdf"
    if vdf.exists():
        for m in re.findall(r'"path"\s+"([^"]+)"', vdf.read_text(errors="ignore")):
            libs.append(Path(m.replace("\\\\", "\\")))
    out, seen = [], set()
    for lib in libs:
        for acf in (lib / "steamapps").glob("appmanifest_*.acf"):
            t = acf.read_text(errors="ignore")
            i = re.search(r'"appid"\s+"(\d+)"', t)
            n = re.search(r'"name"\s+"([^"]+)"', t)
            inst = re.search(r'"installdir"\s+"([^"]+)"', t)
            if not i or not n or i.group(1) in seen or i.group(1) == "228980":
                continue
            seen.add(i.group(1))
            out.append(dict(source="steam", id=i.group(1), name=n.group(1), steam_root=str(root),
                            dir=str(lib / "steamapps" / "common" / (inst.group(1) if inst else "_"))))
    return out

def epic_games():
    man = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / \
        "Epic/EpicGamesLauncher/Data/Manifests"
    out = []
    for f in man.glob("*.item"):
        try:
            j = json.loads(f.read_text(errors="ignore"))
            cats = [c.lower() for c in j.get("AppCategories", [])]
            if "games" not in cats or "addons" in cats:
                continue
            out.append(dict(source="epic", id=j["AppName"], name=j["DisplayName"], dir=j.get("InstallLocation", ""),
                            uri=f"com.epicgames.launcher://apps/{j['CatalogNamespace']}"
                                f"%3A{j['CatalogItemId']}%3A{j['AppName']}"
                                "?action=launch&silent=true"))
        except Exception:
            pass
    return out

def load_cfg():
    try:
        return json.loads(CONFIG.read_text())
    except Exception:
        return {"manual": []}

def save_cfg(c):
    CONFIG.write_text(json.dumps(c, indent=1))

def all_games():
    g = (steam_games() + epic_games() + gog_games() + xbox_games() + ea_games() + ubi_games()
         + bnet_games() + rock_games() + amz_games() + itch_games() + folder_games() + load_cfg().get("manual", []))
    g = [x for x in g if key(x) not in ST["hidden"]]
    return sorted(g, key=lambda x: x["name"].lower())

def key(g):
    return re.sub(r"[^\w\-]", "_", f"{g['source']}_{g['id']}")

import time, webbrowser
from PyQt6.QtCore import QPoint
from PyQt6.QtGui import QMovie
from PyQt6.QtWidgets import QStackedWidget, QCheckBox, QFrame

def res(n):
    return Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / n

PROFILE_KEYS = ("favorites", "plays", "collections", "notes", "history", "hidden", "launch", "mp", "tools", "pinned")
def _pdefaults():
    return dict(favorites=[], plays={}, collections={}, notes={}, history={}, hidden=[], launch={}, mp={}, tools={}, pinned=[])

def load_settings():
    d = dict(potato=False, animated_bg=True, jiggle=True, skip_intro=False, parsec_path="", sort="Name (A–Z)", folders=[],
             sounds=True, gamepad=True, auto_posters=True, theme="Purple", tray=False, startup=False, update_repo="",
             console_auto=True, console_fs=True, glyphs="Auto", steam_key="", steam_id="", sgdb_key="", rumble=True,
             sound_pack="Classic", welcome_done=False, remap={}, sync_folder="", sync_auto=True, link_stream=True, link_quality="Medium", link_monitor=1, link_auto=False, link_kbm=False, link_guard=True, link_layouts={}, ai_key="", ai_model="claude-sonnet-5-5", **_pdefaults())
    c = load_cfg(); d.update(c.get("settings", {}))
    d["profile"] = c.get("profile", "Default")
    d.update(c.get("profiles", {}).get(d["profile"], {}))
    return d
ST = load_settings()

def save_settings():
    c = load_cfg()
    c["settings"] = {k: v for k, v in ST.items() if k not in PROFILE_KEYS and k != "profile"}
    c.setdefault("profiles", {})[ST["profile"]] = {k: ST[k] for k in PROFILE_KEYS}
    c["profile"] = ST["profile"]; save_cfg(c)

def profiles():
    names = list(load_cfg().get("profiles", {}))
    return names if ST["profile"] in names else [ST["profile"]] + names

def switch_profile(name):
    save_settings(); prof = load_cfg().get("profiles", {}).get(name, {})
    ST.update(_pdefaults()); ST.update(prof); ST["profile"] = name; save_settings()

def delete_profile(name):
    c = load_cfg(); c.get("profiles", {}).pop(name, None); save_cfg(c)

MP_FILE = DATA / "mp_cache.json"
try:
    MPC = json.loads(MP_FILE.read_text())
except Exception:
    MPC = {}
# Steam store categories: multi-player, co-op, MMO, split-screen, cross-platform, PvP, LAN...
MP_IDS = {1, 9, 20, 24, 27, 36, 37, 38, 39, 47, 48, 49}

def is_mp(g):
    k = key(g)
    if k in ST["mp"]:
        return ST["mp"][k]
    return bool(MPC.get(g["id"])) if g["source"] == "steam" else False

def fetch_mp(games):
    todo = [g for g in games if g["source"] == "steam" and g["id"] not in MPC]
    if not todo:
        return
    def run():
        for g in todo:
            try:
                u = f"https://store.steampowered.com/api/appdetails?appids={g['id']}&filters=categories"
                d = json.loads(urllib.request.urlopen(u, timeout=10).read())[g["id"]]
                cats = d.get("data", {}).get("categories", []) if d.get("success") else []
                MPC[g["id"]] = any(c["id"] in MP_IDS for c in cats)
                MP_FILE.write_text(json.dumps(MPC)); bus.meta.emit()
            except Exception:
                pass
            time.sleep(.5)
    threading.Thread(target=run, daemon=True).start()

def parsec_exe():
    if ST["parsec_path"] and Path(ST["parsec_path"]).exists():
        return ST["parsec_path"]
    for base in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", ""),
                 os.environ.get("LOCALAPPDATA", "")):
        for sub in ("Parsec/parsecd.exe", "Parsec/Parsec.exe"):
            if base and (Path(base) / sub).exists():
                return str(Path(base) / sub)
    return None

from PyQt6.QtWidgets import QDialog, QTextEdit, QComboBox, QScrollArea, QInputDialog, QSystemTrayIcon
from PyQt6.QtGui import QImage, QImageReader, QKeyEvent, QKeySequence, QShortcut
from PyQt6.QtCore import QEvent

VERSION = "1.5.0"
SORTS = ["Name (A–Z)", "Recently played", "Most played", "Favorites first"]

# ----- sounds (generated on first run, played with winsound)
PACKS = ("Classic", "Soft", "Arcade")
SND = DATA / "sounds"
def make_sounds():
    import wave
    SND.mkdir(exist_ok=True)
    def wav(name, dur, fn):
        f = SND / name
        if f.exists():
            return
        n = int(22050 * dur); w = wave.open(str(f), "w"); w.setnchannels(1); w.setsampwidth(2); w.setframerate(22050)
        w.writeframes(b"".join(struct.pack("<h", int(32767 * .28 * max(-1, min(1, fn(i / 22050, i / n))))) for i in range(n))); w.close()
    osc = lambda kind, ph: ((1.0 if math.sin(ph) > 0 else -1.0) * .55) if kind == "square" else math.sin(ph)
    for pk, kind, f0 in (("Classic", "sine", 1000), ("Soft", "sine", 620), ("Arcade", "square", 880)):
        e = (lambda k: math.sin(math.pi * k) ** .8) if pk == "Soft" else (lambda k: (1 - k) ** 2)
        wav(f"{pk}_tick.wav", .05, lambda t, k: osc(kind, 2 * math.pi * f0 * t) * e(k))
        wav(f"{pk}_select.wav", .10, lambda t, k: osc(kind, 2 * math.pi * f0 * (1.5 if k > .5 else 1) * t) * e(k))
        wav(f"{pk}_back.wav", .08, lambda t, k: osc(kind, 2 * math.pi * f0 * .7 * t) * e(k))
        wav(f"{pk}_launch.wav", .6, lambda t, k: osc(kind, 2 * math.pi * (f0 * .26 * t + f0 * .7 * t * t / .6)) * math.sin(math.pi * k) ** 1.5)

def play(n):
    if ST["sounds"]:
        try:
            import winsound
            pk = ST["sound_pack"] if ST["sound_pack"] in PACKS else "Classic"
            winsound.PlaySound(str(SND / f"{pk}_{n}"), winsound.SND_FILENAME | winsound.SND_ASYNC)
        except Exception:
            pass

def fmt_time(sec):
    h, m = divmod(int(sec) // 60, 60)
    return f"{h}h {m}m" if h else f"{m}m"

def sort_games(games, mode, filt):
    P = ST["plays"]
    last = lambda g: P.get(key(g), {}).get("last", 0)
    secs = lambda g: P.get(key(g), {}).get("secs", 0)
    nm = lambda g: g["name"].lower()
    if filt == "recent" or mode == "Recently played":
        return sorted(games, key=lambda g: (-last(g), nm(g)))
    if mode == "Most played":
        return sorted(games, key=lambda g: (-secs(g), nm(g)))
    if mode.startswith("Favorites"):
        return sorted(games, key=lambda g: (key(g) not in ST["favorites"], nm(g)))
    return sorted(games, key=nm)

# ----- playtime tracking (watches for a running exe inside the game's folder)
def track(g):
    d = g.get("dir") or (g["id"] if g["source"] == "manual" else "")
    if not d:
        return
    def run():
        try:
            import psutil
        except Exception:
            return
        dl = os.path.normpath(str(d)).lower()
        def find():
            for p in psutil.process_iter(["exe"]):
                try:
                    e = (p.info.get("exe") or "").lower()
                    if e == dl or e.startswith(dl + "\\"):
                        return True
                except Exception:
                    pass
            return False
        for _ in range(45):
            if find():
                break
            time.sleep(2)
        else:
            return
        t0 = time.time()
        while find():
            time.sleep(5)
        e = ST["plays"].setdefault(key(g), {"secs": 0})
        dt_ = int(time.time() - t0); e["secs"] = e.get("secs", 0) + dt_; e["last"] = time.time()
        hd = time.strftime("%Y-%m-%d"); ST["history"][hd] = ST["history"].get(hd, 0) + dt_
        save_settings(); bus.meta.emit()
    threading.Thread(target=run, daemon=True).start()

# ----- Steam poster finder (no API key needed)
MATCH_FILE = DATA / "match_cache.json"
try:
    MATCH = json.loads(MATCH_FILE.read_text())
except Exception:
    MATCH = {}
def clean_name(n):
    n = re.sub(r"[\(\[].*?[\)\]]", " ", n); n = re.sub(r"[™®©]", "", n)
    n = re.sub(r"[_\.]+", " ", n); n = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", n)
    return re.sub(r"\s+", " ", n).strip()

def steam_search(name):
    k = name.lower()
    if k in MATCH:
        return MATCH[k]
    try:
        q = clean_name(name)
        u = "https://store.steampowered.com/api/storesearch/?l=english&cc=us&term=" + urllib.parse.quote(q)
        best, bs = None, 0
        for it in json.loads(urllib.request.urlopen(u, timeout=10).read()).get("items", [])[:8]:
            sc = difflib.SequenceMatcher(None, q.lower(), it["name"].lower()).ratio()
            if sc > bs:
                best, bs = it, sc
        MATCH[k] = str(best["id"]) if best and bs >= .6 else ""
        MATCH_FILE.write_text(json.dumps(MATCH))
        return MATCH[k]
    except Exception:
        return None

_pq, _tried, _pt = [], set(), None
def request_poster(g, force=False):
    global _pt
    k = key(g)
    if k in _tried or not (ST["auto_posters"] or force):
        return
    _tried.add(k); _pq.append(g)
    if not _pt or not _pt.is_alive():
        _pt = threading.Thread(target=_poster_worker, daemon=True); _pt.start()

def dl(url, dest):
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 HumbleLauncher"}), timeout=15).read()
        if len(r) < 1500:
            return False
        Path(dest).write_bytes(r); return True
    except Exception:
        return False

def sgdb(name, kind="grids", dims="600x900"):
    k = ST.get("sgdb_key", "").strip()
    if not k:
        return None
    try:
        H = {"Authorization": "Bearer " + k, "User-Agent": "HumbleLauncher"}
        get = lambda u: json.loads(urllib.request.urlopen(urllib.request.Request(u, headers=H), timeout=10).read())
        gid = get("https://www.steamgriddb.com/api/v2/search/autocomplete/" + urllib.parse.quote(clean_name(name)))["data"][0]["id"]
        d = get(f"https://www.steamgriddb.com/api/v2/{kind}/game/{gid}" + (f"?dimensions={dims}" if dims else ""))["data"]
        return d[0]["url"] if d else None
    except Exception:
        return None

def _poster_worker():
    while _pq:
        g = _pq.pop(0); dest = CACHE / f"{key(g)}.jpg"; ok = False
        aid = g["id"] if g["source"] == "steam" else steam_search(g["name"])
        if aid:
            for fn in ("library_600x900.jpg", "header.jpg"):
                if dl(f"https://cdn.cloudflare.steamstatic.com/steam/apps/{aid}/{fn}", dest):
                    ok = True; break
        if not ok:
            u = sgdb(g["name"], "grids", "600x900"); ok = bool(u) and dl(u, dest)
        if ok:
            bus.cover.emit()
        time.sleep(.3)

# ----- hero art / logo / description for the Home and Controller screens
ART_FILE = DATA / "art_cache.json"
try:
    ART = json.loads(ART_FILE.read_text())
except Exception:
    ART = {}
_art_busy = set()
def art_info(g):
    k = key(g)
    if k in ART:
        return ART[k]
    if k not in _art_busy:
        _art_busy.add(k); threading.Thread(target=_art_worker, args=(g,), daemon=True).start()
    return {}

def _art_worker(g):
    k = key(g); out = {}
    try:
        aid = g["id"] if g["source"] == "steam" else steam_search(g["name"])
        if aid is None:
            raise RuntimeError("offline")
        if aid:
            base = f"https://cdn.cloudflare.steamstatic.com/steam/apps/{aid}/"
            hero = CACHE / f"hero_{aid}.jpg"; logo = CACHE / f"logo_{aid}.png"
            if hero.exists() or dl(base + "library_hero.jpg", hero): out["hero"] = str(hero)
            if logo.exists() or dl(base + "logo.png", logo) or dl(base + "library_logo.png", logo): out["logo"] = str(logo)
            try:
                d = json.loads(urllib.request.urlopen(f"https://store.steampowered.com/api/appdetails?appids={aid}&filters=basic", timeout=10).read())[str(aid)]
                if d.get("success"):
                    out["desc"] = re.sub(r"<[^>]+>", "", d["data"].get("short_description", ""))
            except Exception:
                pass
        if "hero" not in out:
            u = sgdb(g["name"], "heroes", "")
            hero = CACHE / f"hero_{k}.jpg"
            if u and dl(u, hero): out["hero"] = str(hero)
        ART[k] = out; ART_FILE.write_text(json.dumps(ART))
    except Exception:
        pass
    finally:
        bus.art.emit(k)

_PM, _FC = {}, {}
def load_pm(path, maxw=1920):
    if path not in _PM:
        pm = QPixmap(path)
        if not pm.isNull() and pm.width() > maxw:
            pm = pm.scaledToWidth(maxw, Qt.TransformationMode.SmoothTransformation)
        if len(_PM) > 8: _PM.clear()
        _PM[path] = pm
    return _PM[path]

def fit_cover(pm, w, h):
    k = (pm.cacheKey(), w, h)
    if k not in _FC:
        if len(_FC) > 6: _FC.clear()
        _FC[k] = pm.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
    return _FC[k]

def fake_blur(pm):
    sm = pm.scaled(max(8, pm.width() // 24), max(8, pm.height() // 24), Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return sm.scaled(pm.size(), Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)

def cover_big(g):
    f = custom_cover(g) or auto_cover(g)
    pm = QPixmap(str(f)) if f else QPixmap()
    return placeholder(g["name"]) if pm.isNull() else pm

def art_pixmap(g):
    a = art_info(g)
    if a.get("hero") and Path(a["hero"]).exists():
        pm = load_pm(a["hero"])
        if not pm.isNull(): return pm
    return fake_blur(cover_big(g).scaled(480, 720, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation))

def circ(pm, d, rr=None):
    out = QPixmap(d, d); out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out); p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
    path = QPainterPath(); path.addRoundedRect(QRectF(0, 0, d, d), rr or d / 2, rr or d / 2); p.setClipPath(path)
    m = min(pm.width(), pm.height()); p.drawPixmap(0, 0, d, d, pm.copy(0, 0, m, m)); p.end()
    return out

# ----- Steam friends (optional: needs a Steam Web API key)
FRIENDS = []
def start_friends():
    k, sid = ST["steam_key"].strip(), ST["steam_id"].strip()
    if not (k and sid):
        FRIENDS.clear(); return
    def run():
        try:
            rd = lambda u: json.loads(urllib.request.urlopen(u, timeout=10).read())
            fl = rd(f"https://api.steampowered.com/ISteamUser/GetFriendList/v1/?key={k}&steamid={sid}&relationship=friend")["friendslist"]["friends"]
            ids = ",".join(f["steamid"] for f in fl[:100])
            ps = rd(f"https://api.steampowered.com/ISteamUser/GetPlayerSummaries/v2/?key={k}&steamids={ids}")["response"]["players"]
            ps = sorted((p for p in ps if p.get("personastate", 0) > 0), key=lambda p: not p.get("gameextrainfo"))[:8]
            out = []
            for p in ps:
                f = CACHE / f"av_{p['steamid']}.jpg"
                if not f.exists(): dl(p["avatar"], f)
                out.append(dict(name=p["personaname"], game=p.get("gameextrainfo", ""), path=str(f)))
            FRIENDS[:] = out; bus.meta.emit()
        except Exception:
            pass
    threading.Thread(target=run, daemon=True).start()

# ----- more stores
def uninstall_games(kw, source):
    out, seen = [], set()
    for path in (r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"):
        for d in reg_items(path):
            nm, loc, pub = d.get("DisplayName"), d.get("InstallLocation"), str(d.get("Publisher", "")).lower()
            if nm and loc and any(k in pub for k in kw) and nm not in seen and Path(loc).is_dir():
                if any(b in nm.lower() for b in ("battle.net", "launcher", "agent")): continue
                exe = find_exe(loc)
                if exe: seen.add(nm); out.append(dict(source=source, id=nm, name=nm, exe=exe, dir=loc))
    return out

def scan_dirs(base, source):
    out = []
    try:
        for c in sorted(Path(base).iterdir()):
            if c.is_dir():
                exe = find_exe(c)
                if exe: out.append(dict(source=source, id=str(c), name=clean_name(c.name) or c.name, exe=exe, dir=str(c)))
    except Exception:
        pass
    return out

def bnet_games(): return uninstall_games(("blizzard",), "bnet")
def amz_games(): return scan_dirs("C:/Amazon Games/Library", "amz")
def itch_games(): return scan_dirs(Path(os.environ.get("APPDATA", "")) / "itch" / "apps", "itch")
def rock_games():
    out = []
    for d in reg_items(r"SOFTWARE\WOW6432Node\Rockstar Games"):
        p = d.get("InstallFolder"); n = d["_key"]
        if p and Path(p).is_dir() and not any(b in n.lower() for b in ("launcher", "social")):
            exe = find_exe(p)
            if exe: out.append(dict(source="rock", id=n, name=n, exe=exe, dir=p))
    return out

def clean_env():
    return {k: v for k, v in os.environ.items() if not k.startswith(("SDL_JOYSTICK", "PYGAME"))}

# ----- error log
LOG = DATA / "error.log"
def _log_exc(t, v, tb):
    import traceback
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("[%Y-%m-%d %H:%M:%S] ") + "".join(traceback.format_exception(t, v, tb)) + "\n")
    except Exception:
        pass
sys.excepthook = _log_exc
threading.excepthook = lambda a: _log_exc(a.exc_type, a.exc_value, a.exc_traceback)
import shlex
from PyQt6.QtCore import QVariantAnimation, QEasingCurve
IMG_EXT = (".png", ".jpg", ".jpeg", ".webp", ".bmp")

# ----- extra info: news + achievements (Steam)
BTN8 = ("a", "b", "x", "y", "lb", "rb", "start", "back")
EXTRA, _ex_busy = {}, set()
def extra_info(g):
    k = key(g)
    if k in EXTRA:
        return EXTRA[k]
    if k not in _ex_busy:
        _ex_busy.add(k); threading.Thread(target=_extra_worker, args=(g,), daemon=True).start()
    return {}

def _extra_worker(g):
    k = key(g); out = {}
    try:
        aid = g["id"] if g["source"] == "steam" else steam_search(g["name"])
        if aid:
            rd = lambda u: json.loads(urllib.request.urlopen(u, timeout=10).read())
            try:
                items = rd(f"https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/?appid={aid}&count=3&maxlength=0")["appnews"]["newsitems"]
                out["news"] = [(n["title"], n["url"]) for n in items]
            except Exception:
                pass
            kk, sid = ST["steam_key"].strip(), ST["steam_id"].strip()
            if kk and sid:
                try:
                    ach = rd(f"https://api.steampowered.com/ISteamUserStats/GetPlayerAchievements/v1/?key={kk}&steamid={sid}&appid={aid}")["playerstats"].get("achievements", [])
                    out["ach"] = (sum(1 for a in ach if a.get("achieved")), len(ach)) if ach else None
                except Exception:
                    pass
        EXTRA[k] = out
    except Exception:
        pass
    finally:
        bus.art.emit(k)

# ----- screenshots & clips
_SH = {}
def shots(g):
    k = key(g); c = _SH.get(k)
    if c and time.time() - c[0] < 60:
        return c[1]
    found = []; exts = (".jpg", ".jpeg", ".png", ".mp4", ".webm")
    try:
        if g["source"] == "steam":
            found += list((Path(g["steam_root"]) / "userdata").glob(f"*/760/remote/{g['id']}/screenshots/*.jpg"))
        vid = Path.home() / "Videos"; nm = clean_name(g["name"]).lower()
        if (vid / "Captures").is_dir():
            found += [f for f in (vid / "Captures").iterdir() if f.suffix.lower() in exts and f.name.lower().startswith(nm)]
        if vid.is_dir() and len(nm) >= 4:
            for d in vid.iterdir():
                if d.is_dir() and d.name != "Captures" and d.name.lower().startswith(nm[:20]):
                    found += [f for f in d.iterdir() if f.suffix.lower() in exts]
        found = sorted(set(found), key=lambda f: -f.stat().st_mtime)[:24]
    except Exception:
        found = []
    _SH[k] = (time.time(), found)
    return found

_TH = {}
def thumb(f, w=220, h=124):
    k = (str(f), w, h)
    if k not in _TH:
        pm = QPixmap()
        if str(f).lower().endswith((".jpg", ".jpeg", ".png")):
            r = QImageReader(str(f)); sz = r.size()
            if sz.isValid():
                r.setScaledSize(sz.scaled(w * 2, h * 2, Qt.AspectRatioMode.KeepAspectRatioByExpanding))
            img = r.read()
            if not img.isNull():
                pm = QPixmap.fromImage(img).scaled(w, h, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
                pm = pm.copy((pm.width() - w) // 2, (pm.height() - h) // 2, w, h)
        if len(_TH) > 120: _TH.clear()
        _TH[k] = pm
    return _TH[k]

# ----- button remapping
def set_map(logical, physical):
    rm = {k: ST["remap"].get(k, k) for k in BTN8}; inv = {v: k for k, v in rm.items()}
    old = rm[logical]; other = inv[physical]; rm[other] = old; rm[logical] = physical
    ST["remap"] = rm; save_settings()

def btn_name(p, st):
    if st == "ps":
        return {"a": "✕ Cross", "b": "○ Circle", "x": "□ Square", "y": "△ Triangle", "lb": "L1", "rb": "R1", "start": "Options", "back": "Create"}[p]
    return {"a": "A", "b": "B", "x": "X", "y": "Y", "lb": "LB", "rb": "RB", "start": "Menu", "back": "View"}[p]

# ----- sync folder (OneDrive / Dropbox / Google Drive folder)
_SYNC = {}
def merge_prof(a, b):
    g = lambda d, k, t: d.get(k) or t
    out = {"favorites": list(dict.fromkeys(g(a, "favorites", []) + g(b, "favorites", []))),
           "hidden": list(dict.fromkeys(g(a, "hidden", []) + g(b, "hidden", []))),
           "pinned": list(dict.fromkeys(g(a, "pinned", []) + g(b, "pinned", [])))}
    pa, pb = g(a, "plays", {}), g(b, "plays", {})
    out["plays"] = {k: {"secs": max(pa.get(k, {}).get("secs", 0), pb.get(k, {}).get("secs", 0)),
                        "last": max(pa.get(k, {}).get("last", 0), pb.get(k, {}).get("last", 0))} for k in set(pa) | set(pb)}
    ca, cb = g(a, "collections", {}), g(b, "collections", {})
    out["collections"] = {n: list(dict.fromkeys(ca.get(n, []) + cb.get(n, []))) for n in set(ca) | set(cb)}
    ha, hb = g(a, "history", {}), g(b, "history", {})
    out["history"] = {d: max(ha.get(d, 0), hb.get(d, 0)) for d in set(ha) | set(hb)}
    for k in ("notes", "launch", "mp", "tools"):
        out[k] = {**g(b, k, {}), **g(a, k, {})}
    return out

def sync_now(manual=True):
    folder = ST.get("sync_folder", "").strip()
    if not folder or not Path(folder).is_dir():
        if manual: bus.msg.emit("Choose a sync folder in Settings first.")
        return
    def run():
        try:
            save_settings(); local = load_cfg().get("profiles", {}); fp = Path(folder) / "HumbleLauncher-sync.json"
            try:
                remote = json.loads(fp.read_text(encoding="utf-8")).get("profiles", {})
            except Exception:
                remote = {}
            merged = {n: merge_prof(local.get(n, {}), remote.get(n, {})) for n in set(local) | set(remote)}
            fp.write_text(json.dumps({"profiles": merged, "updated": time.time()}), encoding="utf-8")
            cd = Path(folder) / "covers"; cd.mkdir(exist_ok=True)
            for a_, b_ in ((COVERS, cd), (cd, COVERS)):
                for f in a_.glob("*"):
                    if not (b_ / f.name).exists(): shutil.copy(f, b_ / f.name)
            c = load_cfg(); c["profiles"] = merged; save_cfg(c)
            _SYNC["merged"] = merged; bus.sync.emit()
            if manual: bus.msg.emit("Sync complete.")
        except Exception as ex:
            bus.msg.emit(f"Sync failed: {ex}")
    threading.Thread(target=run, daemon=True).start()

# ----- Phone Link: friends join from their phones (controller + optional screen view)
import http.server, secrets, socket, ipaddress, atexit
from PyQt6.QtCore import QBuffer, QByteArray, QIODevice

PHONE_HTML = r"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no,viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes"><meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent"><meta name="apple-mobile-web-app-title" content="Humble L">
<link rel="apple-touch-icon" href="/icon.png"><title>Humble L</title>
<style>
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent;-webkit-user-select:none;user-select:none;touch-action:none}
html,body{margin:0;height:100%;background:#09050f;color:#fff;font-family:system-ui,-apple-system,"Segoe UI",sans-serif;overflow:hidden}
#join{position:fixed;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:12px;padding:24px;background:radial-gradient(circle at 30% 0,#3b1a6b,#09050f 70%)}
#join *{touch-action:manipulation}
.logo{font:900 64px system-ui;color:#b36bff;text-shadow:0 0 24px #9d4eff}
#join input{width:min(300px,86vw);padding:14px 16px;border-radius:14px;border:1px solid #5b2fa0;background:#1a0f2b;color:#fff;font-size:18px;text-align:center;-webkit-user-select:text;user-select:text}
#join button{width:min(300px,86vw);padding:14px;border:0;border-radius:14px;background:linear-gradient(135deg,#a855ff,#6d28d9);color:#fff;font-size:18px;font-weight:700}
#err{color:#ff8a9b;min-height:22px}
#pad{position:fixed;inset:0;display:none}
#view{position:absolute;inset:0;width:100%;height:100%;object-fit:contain;background:#000;opacity:.92}
#bar{position:absolute;top:0;left:0;right:0;display:flex;gap:6px;align-items:center;padding:calc(env(safe-area-inset-top) + 4px) 10px 4px;font-size:12px;background:linear-gradient(#000a,#0000);z-index:8}
#bar span{flex:1;opacity:.9;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}#bar button,#bar select{background:#0008;border:1px solid #fff4;color:#fff;border-radius:8px;padding:4px 8px;font-size:12px;touch-action:manipulation}
#warn{position:absolute;top:34px;left:50%;transform:translateX(-50%);background:#e5483fdd;padding:6px 12px;border-radius:10px;font-size:12px;z-index:9;display:none;max-width:80%;text-align:center}
#gp{position:absolute;inset:0;z-index:2}
.b{position:absolute;width:14vmin;height:14vmin;border-radius:50%;border:2px solid #fff7;background:#fff2;color:#fff;font:800 5vmin system-ui;display:flex;align-items:center;justify-content:center;z-index:3}
.b.on{background:#a855ffbb}
.pill{width:19vmin;height:9vmin;border-radius:4.5vmin;font-size:3.6vmin}
#abxy.hide,#dp.hide,#rz.hide,#lz.hide{display:none}
[data-b="1"]{right:calc(15vmin + env(safe-area-inset-right));bottom:4vmin}[data-b="2"]{right:calc(3vmin + env(safe-area-inset-right));bottom:16vmin}
[data-b="4"]{right:calc(27vmin + env(safe-area-inset-right));bottom:16vmin}[data-b="8"]{right:calc(15vmin + env(safe-area-inset-right));bottom:28vmin}
[data-b="1024"]{left:calc(18vmin + env(safe-area-inset-left));bottom:28vmin}[data-b="2048"]{left:calc(18vmin + env(safe-area-inset-left));bottom:4vmin}
[data-b="4096"]{left:calc(6vmin + env(safe-area-inset-left));bottom:16vmin}[data-b="8192"]{left:calc(30vmin + env(safe-area-inset-left));bottom:16vmin}
#lb{left:3vmin;top:12vmin}#lt{left:3vmin;top:23vmin}#rb{right:3vmin;top:12vmin}#rt{right:3vmin;top:23vmin}
#bk{left:calc(50% - 21vmin);bottom:3vmin}#sr{left:calc(50% + 2vmin);bottom:3vmin}
#lz{position:absolute;left:0;top:30%;width:42%;bottom:0;z-index:2}#rz{position:absolute;right:0;top:30%;width:42%;bottom:0;z-index:2}
.base{position:fixed;display:none;width:32vmin;height:32vmin;border-radius:50%;border:2px solid #fff6;background:#fff1;transform:translate(-50%,-50%);z-index:4;pointer-events:none}
.knob{position:absolute;left:50%;top:50%;width:14vmin;height:14vmin;border-radius:50%;background:#a855ffcc;transform:translate(-50%,-50%)}
#kb{position:absolute;inset:0;z-index:3;display:none}
.k{position:absolute;display:flex;align-items:center;justify-content:center;text-align:center;border:2px solid #fff6;background:#fff1;color:#fff;font:700 3.4vmin system-ui;border-radius:2.2vmin;overflow:hidden;line-height:1.1}
.k.on{background:#a855ffbb}.k.t-look{border-style:dashed;background:#ffffff0a;color:#fff8}.k.t-move{border-radius:50%;background:#ffffff14}
.k .kn{position:absolute;left:50%;top:50%;width:34%;height:34%;border-radius:50%;background:#a855ffcc;transform:translate(-50%,-50%);pointer-events:none;min-width:12px;min-height:12px}
.k.edit{border-color:#ffd86b99;border-style:dashed}.k.sel{outline:3px solid #ffd86b;background:#ffd86b33}
#ed{position:absolute;left:0;right:0;bottom:0;z-index:10;background:#000d;padding:6px 8px calc(6px + env(safe-area-inset-bottom));display:none;flex-direction:column;gap:6px;font-size:12px}
#ed .row{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
#ed *{touch-action:manipulation}#ed input,#ed select,#ed button{font-size:12px;background:#1a0f2b;color:#fff;border:1px solid #fff4;border-radius:8px;padding:4px 6px;-webkit-user-select:text;user-select:text}
#ed input[type=range]{padding:0;width:70px}#ed input[type=checkbox]{width:auto}
#rot{position:fixed;inset:0;background:#09050fee;z-index:20;display:none;align-items:center;justify-content:center;font-size:20px;text-align:center;padding:30px}
@media (orientation:portrait){#pad #rot{display:flex}}
</style></head><body>
<div id="join"><div class="logo">H</div><h2 style="margin:0">Humble L</h2><div style="opacity:.7">Join the game on this PC</div>
<input id="nm" placeholder="Your name" maxlength="16" autocomplete="off"><input id="cd" placeholder="6-digit code" inputmode="numeric" maxlength="6" autocomplete="off">
<button id="go">Join</button><div id="err"></div><div style="opacity:.5;font-size:13px;text-align:center">Tip: add this page to your Home Screen for fullscreen.</div></div>
<div id="pad"><img id="view" alt="">
<div id="bar"><span id="who"></span><button id="md">Keys &amp; mouse</button><select id="ly" style="display:none"></select><button id="edb" style="display:none">Edit</button><button id="tv">Screen</button><button id="lm">D-pad</button><button id="rm">R-stick</button><button id="lv">Leave</button></div>
<div id="warn"></div>
<div id="gp"><div id="lz"></div><div id="rz" class="hide"></div><div class="base" id="lbase"><div class="knob" id="lk"></div></div><div class="base" id="rbase"><div class="knob" id="rk"></div></div>
<div id="dp" class="hide"><div class="b" data-b="1024">▲</div><div class="b" data-b="2048">▼</div><div class="b" data-b="4096">◀</div><div class="b" data-b="8192">▶</div></div>
<div id="abxy"><div class="b" data-b="1">A</div><div class="b" data-b="2">B</div><div class="b" data-b="4">X</div><div class="b" data-b="8">Y</div></div>
<div class="b pill" id="lb" data-b="16">LB</div><div class="b pill" id="lt" data-t="lt">LT</div><div class="b pill" id="rb" data-b="32">RB</div><div class="b pill" id="rt" data-t="rt">RT</div>
<div class="b pill" id="bk" data-b="64">Back</div><div class="b pill" id="sr" data-b="128">Start</div></div>
<div id="kb"></div>
<div id="ed"><div class="row"><b>Edit</b><input id="lname" placeholder="Layout name" maxlength="40" size="14">
<button data-add="key">+Key</button><button data-add="mouse">+Click</button><button data-add="move">+Move</button><button data-add="look">+Look</button><button data-add="scroll">+Scroll</button>
<button id="sv">Save</button><button id="cx">Cancel</button></div>
<div class="row"><span id="inone">Tap a button to edit it. Drag it to move it.</span>
<label class="f f-label">Label <input id="ilab" maxlength="12" size="6"></label><label class="f f-key">Key <input id="ikey" maxlength="24" size="9" placeholder="w or ctrl+c"></label>
<label class="f f-btn">Click <select id="ibtn"><option>left</option><option>right</option><option>middle</option></select></label>
<label class="f f-dir">Scroll <select id="idir"><option>up</option><option>down</option></select></label>
<label class="f f-tog"><input type="checkbox" id="itog"> Latch</label><label class="f f-sens">Speed <input type="range" id="isens" min="0.3" max="4" step="0.1"></label>
<label class="f f-size">W <input type="range" id="iw" min="5" max="70"></label><label class="f f-size">H <input type="range" id="ih" min="6" max="90"></label>
<button id="idup" class="f">Copy</button><button id="idel" class="f">Delete</button></div></div>
<div id="rot">Turn your phone sideways to play</div></div>
<script>
const $=q=>document.querySelector(q),$$=q=>[...document.querySelectorAll(q)],clamp=(v,a,b)=>Math.max(a,Math.min(b,v));
let tok=null,st={b:0,lx:0,ly:0,rx:0,ry:0,lt:0,rt:0},dirty=false,streamOn=true,lmode='stick',rmode='abxy';
let perm=false,mode='pad',layouts=[],cur=null,dflt='',editing=false,sel=null,evq=[],mmx=0,mmy=0;
$('#go').onclick=async()=>{try{const r=await fetch('/join',{method:'POST',body:JSON.stringify({name:$('#nm').value||'Player',code:$('#cd').value.trim()})});const j=await r.json();
 if(!j.ok){$('#err').textContent=j.err||'Could not join';return}tok=j.token;$('#join').style.display='none';$('#pad').style.display='block';
 $('#who').textContent='P'+j.slot+(j.pad?'':' (view only)');streamOn=!!j.stream;if(!j.stream)$('#view').style.display='none';else $('#view').src='/stream?t='+tok;
 loop();setInterval(poll,3000);if(navigator.wakeLock)navigator.wakeLock.request('screen').catch(()=>{})}catch(e){$('#err').textContent='Cannot reach the PC'}};
function send(){fetch('/input',{method:'POST',keepalive:true,body:JSON.stringify(Object.assign({t:tok},st))}).catch(()=>{})}
function flush(){const ev=evq.splice(0,150);fetch('/kbm',{method:'POST',keepalive:true,body:JSON.stringify({t:tok,ev})}).then(r=>r.json()).then(info).catch(()=>{})}
function info(j){if(!j)return;perm=!!j.kbm;warn(mode=='kbm'&&j.kbm&&!j.focus?"The game isn't in front on the PC. Click it there first.":"");if(mode=='kbm'&&!j.kbm)setMode('pad')}
function warn(t){const w=$('#warn');w.textContent=t;w.style.display=t?'block':'none'}
function loop(){if(dirty){dirty=false;send()}
 if(mode=='kbm'){if(mmx||mmy){const x=Math.trunc(mmx),y=Math.trunc(mmy);if(x||y){evq.push(['mm',x,y]);mmx-=x;mmy-=y}}if(evq.length)flush()}
 requestAnimationFrame(loop)}
setInterval(()=>{if(!tok)return;if(mode=='kbm')flush();else send()},1000);
function poll(){fetch('/state?t='+tok).then(r=>r.json()).then(j=>{if(!j.ok){alert('You were disconnected');location.reload();return}
 $('#who').textContent=j.players.map(p=>'P'+p.slot+' '+p.name).join('  •  ');const was=perm;perm=!!j.kbm;dflt=j.default||dflt;$('#md').style.opacity=perm?1:.5;
 if(perm&&!was){warn('Keyboard & mouse unlocked');setTimeout(()=>warn(''),2000)}if(!perm&&mode=='kbm')setMode('pad')}).catch(()=>{})}
function press(el,bit,on){if(on)st.b|=bit;else st.b&=~bit;el.classList.toggle('on',on);dirty=true;if(on&&navigator.vibrate)navigator.vibrate(8)}
$$('[data-b]').forEach(el=>{const bit=+el.dataset.b;el.addEventListener('pointerdown',e=>{el.setPointerCapture(e.pointerId);press(el,bit,true)});
 ['pointerup','pointercancel'].forEach(ev=>el.addEventListener(ev,()=>press(el,bit,false)))});
$$('[data-t]').forEach(el=>{const k=el.dataset.t;el.addEventListener('pointerdown',e=>{el.setPointerCapture(e.pointerId);st[k]=1;el.classList.add('on');dirty=true});
 ['pointerup','pointercancel'].forEach(ev=>el.addEventListener(ev,()=>{st[k]=0;el.classList.remove('on');dirty=true}))});
function stick(zone,base,knob,kx,ky){let id=null,ox=0,oy=0;const R=()=>Math.min(innerWidth,innerHeight)*.16;
 function mv(e){let dx=e.clientX-ox,dy=e.clientY-oy,d=Math.hypot(dx,dy),r=R();if(d>r){dx*=r/d;dy*=r/d}knob.style.transform='translate(calc(-50% + '+dx+'px),calc(-50% + '+dy+'px))';st[kx]=+(dx/r).toFixed(3);st[ky]=+(-dy/r).toFixed(3);dirty=true}
 zone.addEventListener('pointerdown',e=>{if(id!==null)return;id=e.pointerId;zone.setPointerCapture(id);ox=e.clientX;oy=e.clientY;base.style.display='block';base.style.left=ox+'px';base.style.top=oy+'px';mv(e)});
 zone.addEventListener('pointermove',e=>{if(e.pointerId===id)mv(e)});
 const end=e=>{if(e.pointerId!==id)return;id=null;st[kx]=0;st[ky]=0;knob.style.transform='translate(-50%,-50%)';base.style.display='none';dirty=true};
 zone.addEventListener('pointerup',end);zone.addEventListener('pointercancel',end)}
stick($('#lz'),$('#lbase'),$('#lk'),'lx','ly');stick($('#rz'),$('#rbase'),$('#rk'),'rx','ry');
$('#lm').onclick=()=>{lmode=lmode=='stick'?'dpad':'stick';$('#dp').classList.toggle('hide',lmode!='dpad');$('#lz').classList.toggle('hide',lmode!='stick');$('#lm').textContent=lmode=='stick'?'D-pad':'L-stick'};
$('#rm').onclick=()=>{rmode=rmode=='abxy'?'rs':'abxy';$('#abxy').classList.toggle('hide',rmode!='abxy');$('#rz').classList.toggle('hide',rmode!='rs');$('#rm').textContent=rmode=='abxy'?'R-stick':'ABXY'};
$('#tv').onclick=()=>{const v=$('#view');if(v.style.display!=='none'){v.style.display='none';v.src=''}else if(streamOn){v.style.display='block';v.src='/stream?t='+tok}};
$('#lv').onclick=()=>{fetch('/leave',{method:'POST',body:JSON.stringify({t:tok})}).finally(()=>location.reload())};
document.addEventListener('contextmenu',e=>e.preventDefault());
/* ---------- keyboard & mouse layouts ---------- */
const qe=e=>evq.push(e),keys=(s,on)=>{const a=String(s||'').split('+').filter(Boolean);(on?a:a.slice().reverse()).forEach(k=>qe([on?'kd':'ku',k]))};
function setMode(m){if(m=='kbm'&&!perm){warn('Ask the host to allow keyboard & mouse');setTimeout(()=>warn(''),2500);return}
 if(mode=='kbm'&&m!='kbm'){qe(['ra']);flush();endEdit(false);warn('')}mode=m;$('#gp').style.display=m=='pad'?'':'none';$('#kb').style.display=m=='kbm'?'block':'none';
 ['#ly','#edb'].forEach(q=>$(q).style.display=m=='kbm'?'':'none');['#lm','#rm'].forEach(q=>$(q).style.display=m=='pad'?'':'none');$('#md').textContent=m=='pad'?'Keys & mouse':'Gamepad';
 if(m=='kbm')loadLayouts();else{st.b=0;st.lx=st.ly=st.rx=st.ry=st.lt=st.rt=0;dirty=true}}
$('#md').onclick=()=>setMode(mode=='pad'?'kbm':'pad');
function loadLayouts(){fetch('/layouts?t='+tok).then(r=>r.json()).then(j=>{if(!j.ok)return;layouts=j.layouts;dflt=j.default||dflt;const s=$('#ly');s.innerHTML='';
 layouts.forEach((l,i)=>{const o=document.createElement('option');o.value=i;o.textContent=l.name;s.appendChild(o)});let i=layouts.findIndex(l=>l.name==(cur?cur.name:dflt));if(i<0)i=0;s.value=i;pick(i)}).catch(()=>{})}
function pick(i){cur=layouts[i]?JSON.parse(JSON.stringify(layouts[i])):null;sel=null;render()}
$('#ly').onchange=e=>pick(+e.target.value);
const place=(d,e)=>{d.style.left=e.x+'%';d.style.top=e.y+'%';d.style.width=e.w+'%';d.style.height=e.h+'%'};
function render(){const kb=$('#kb');kb.innerHTML='';if(!cur)return;cur.elements.forEach(e=>{const d=document.createElement('div');d.className='k t-'+e.t+(editing?' edit':'');d.dataset.id=e.id;
 d.appendChild(document.createTextNode(e.label||''));if(e.t=='move'){const n=document.createElement('div');n.className='kn';d.appendChild(n)}place(d,e);kb.appendChild(d);bind(d,e)});
 if(editing)selectEl(sel&&cur.elements.includes(sel)?sel:null)}
function bind(d,e){d.addEventListener('pointerdown',ev=>{ev.preventDefault();d.setPointerCapture(ev.pointerId);if(editing)return dragStart(d,e,ev);pdown(d,e,ev)});
 d.addEventListener('pointermove',ev=>{if(editing)return dragMove(d,e,ev);pmove(d,e,ev)});
 const up=ev=>{if(editing)return dragEnd(d);pup(d,e,ev)};d.addEventListener('pointerup',up);d.addEventListener('pointercancel',up)}
function mvdir(d,e,ev){const r=d.getBoundingClientRect();let dx=(ev.clientX-r.left-r.width/2)/(r.width/2),dy=(ev.clientY-r.top-r.height/2)/(r.height/2);const L=Math.hypot(dx,dy);if(L>1){dx/=L;dy/=L}
 const k=e.keys||['w','a','s','d'],want={u:dy<-.4,l:dx<-.4,dn:dy>.4,r:dx>.4},m={u:k[0],l:k[1],dn:k[2],r:k[3]};d._h=d._h||{};
 for(const n in want){if(want[n]&&!d._h[n]){d._h[n]=1;qe(['kd',m[n]])}else if(!want[n]&&d._h[n]){d._h[n]=0;qe(['ku',m[n]])}}
 const kn=d.querySelector('.kn');if(kn)kn.style.transform='translate(calc(-50% + '+dx*r.width*.3+'px),calc(-50% + '+dy*r.height*.3+'px))'}
function mvrel(d,e){const k=e.keys||[],m={u:k[0],l:k[1],dn:k[2],r:k[3]};for(const n in (d._h||{}))if(d._h[n]){d._h[n]=0;qe(['ku',m[n]])}const kn=d.querySelector('.kn');if(kn)kn.style.transform='translate(-50%,-50%)'}
function pdown(d,e,ev){if(navigator.vibrate)navigator.vibrate(6);
 if(e.t=='key'){if(e.toggle){d._on=!d._on;d.classList.toggle('on',d._on);keys(e.key,d._on)}else{d.classList.add('on');keys(e.key,true)}}
 else if(e.t=='mouse'){d.classList.add('on');qe(['mb',e.btn||'left',1])}
 else if(e.t=='scroll'){d.classList.add('on');const s=e.dir=='down'?-1:1;qe(['ws',s]);d._iv=setInterval(()=>qe(['ws',s]),130)}
 else if(e.t=='move'){mvdir(d,e,ev)}
 else if(e.t=='look'){d._lx=ev.clientX;d._ly=ev.clientY;d._t0=performance.now();d._mv=0}}
function pmove(d,e,ev){if(e.t=='move'&&ev.buttons!==0)mvdir(d,e,ev);else if(e.t=='look'&&d._lx!==undefined){const dx=ev.clientX-d._lx,dy=ev.clientY-d._ly;d._lx=ev.clientX;d._ly=ev.clientY;d._mv+=Math.abs(dx)+Math.abs(dy);const s=e.sens||1.2;mmx+=dx*s;mmy+=dy*s}}
function pup(d,e,ev){if(e.t=='key'){if(!e.toggle){d.classList.remove('on');keys(e.key,false)}}
 else if(e.t=='mouse'){d.classList.remove('on');qe(['mb',e.btn||'left',0])}
 else if(e.t=='scroll'){d.classList.remove('on');clearInterval(d._iv)}
 else if(e.t=='move'){mvrel(d,e)}
 else if(e.t=='look'){if(e.tap!==false&&performance.now()-d._t0<220&&d._mv<10){qe(['mb','left',1]);setTimeout(()=>qe(['mb','left',0]),40)}d._lx=undefined}}
/* ---------- editor ---------- */
function dragStart(d,e,ev){selectEl(e);d._dx=ev.clientX;d._dy=ev.clientY;d._ex=e.x;d._ey=e.y}
function dragMove(d,e,ev){if(d._dx===undefined)return;e.x=clamp(d._ex+(ev.clientX-d._dx)/innerWidth*100,0,100-e.w);e.y=clamp(d._ey+(ev.clientY-d._dy)/innerHeight*100,0,100-e.h);place(d,e)}
function dragEnd(d){d._dx=undefined}
function selectEl(e){sel=e;$$('.k').forEach(d=>d.classList.toggle('sel',!!e&&d.dataset.id==e.id));$('#inone').style.display=e?'none':'';$$('.f').forEach(x=>x.style.display=e?'':'none');if(!e)return;
 const t=e.t,vis={label:1,size:1,key:t=='key'||t=='move',btn:t=='mouse',dir:t=='scroll',tog:t=='key',sens:t=='look'};for(const k in vis)$$('.f-'+k).forEach(x=>x.style.display=vis[k]?'':'none');
 $('#ilab').value=e.label||'';$('#ikey').value=t=='move'?(e.keys||[]).join(','):(e.key||'');$('#ibtn').value=e.btn||'left';$('#idir').value=e.dir||'up';$('#itog').checked=!!e.toggle;$('#isens').value=e.sens||1.2;$('#iw').value=e.w;$('#ih').value=e.h}
function upd(){if(!sel)return;sel.label=$('#ilab').value;if(sel.t=='move')sel.keys=$('#ikey').value.split(',').map(x=>x.trim().toLowerCase()).slice(0,4);else if(sel.t=='key')sel.key=$('#ikey').value.trim().toLowerCase();
 sel.btn=$('#ibtn').value;sel.dir=$('#idir').value;sel.toggle=$('#itog').checked;sel.sens=+$('#isens').value;sel.w=+$('#iw').value;sel.h=+$('#ih').value;
 const d=$('#kb').querySelector('[data-id="'+sel.id+'"]');if(d){d.firstChild.textContent=sel.label;place(d,sel)}}
['#ilab','#ikey','#ibtn','#idir','#itog','#isens','#iw','#ih'].forEach(q=>$(q).addEventListener('input',upd));
$('#edb').onclick=()=>{if(!cur)cur={name:'My layout',mode:'kbm',elements:[]};editing=true;$('#ed').style.display='flex';$('#lname').value=cur.name;render()};
function endEdit(save){if(!editing)return;editing=false;$('#ed').style.display='none';sel=null;
 if(save&&cur){cur.name=$('#lname').value.trim()||'My layout';fetch('/layout/save',{method:'POST',body:JSON.stringify({t:tok,layout:cur})}).then(r=>r.json()).then(j=>{if(j.ok){dflt=cur.name;loadLayouts();warn('Layout saved');setTimeout(()=>warn(''),1500)}else warn(j.err||'Could not save')})}else loadLayouts();render()}
$('#sv').onclick=()=>endEdit(true);$('#cx').onclick=()=>endEdit(false);
$$('[data-add]').forEach(b=>b.onclick=()=>{const t=b.dataset.add,e={id:'n'+Date.now(),t,label:{key:'Key',mouse:'Click',move:'Move',look:'Look',scroll:'Scroll'}[t],x:40,y:35,w:t=='look'?40:t=='move'?24:12,h:t=='look'?60:t=='move'?40:16};
 if(t=='key')e.key='e';if(t=='mouse')e.btn='left';if(t=='move')e.keys=['w','a','s','d'];if(t=='look'){e.sens=1.2;e.tap=true}if(t=='scroll')e.dir='up';cur.elements.push(e);sel=e;render()});
$('#idel').onclick=()=>{if(!sel)return;cur.elements=cur.elements.filter(e=>e!==sel);sel=null;render()};
$('#idup').onclick=()=>{if(!sel)return;const c=JSON.parse(JSON.stringify(sel));c.id='n'+Date.now();c.x=clamp(c.x+3,0,100-c.w);c.y=clamp(c.y+3,0,100-c.h);cur.elements.push(c);sel=c;render()};
</script></body></html>"""


# ----- keyboard & mouse injection (Windows SendInput) + touch layouts
VK = {"backspace": 0x08, "tab": 0x09, "enter": 0x0D, "shift": 0xA0, "ctrl": 0xA2, "alt": 0xA4, "caps": 0x14, "esc": 0x1B, "space": 0x20,
      "pgup": 0x21, "pgdn": 0x22, "end": 0x23, "home": 0x24, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "insert": 0x2D, "delete": 0x2E,
      ";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF, "`": 0xC0, "[": 0xDB, "]": 0xDD, "'": 0xDE}
for _c in "abcdefghijklmnopqrstuvwxyz": VK[_c] = ord(_c.upper())
for _d in "0123456789": VK[_d] = ord(_d); VK["num" + _d] = 0x60 + int(_d)
for _i in range(1, 13): VK[f"f{_i}"] = 0x6F + _i
EXT_KEYS = {"left", "up", "right", "down", "insert", "delete", "home", "end", "pgup", "pgdn"}   # the Windows key and menu key are deliberately missing

class Injector:
    def __init__(s):
        s.ok = False
        try:
            from ctypes import wintypes
            class MI(ctypes.Structure): _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("data", ctypes.c_ulong), ("flags", ctypes.c_ulong), ("time", ctypes.c_ulong), ("extra", ctypes.POINTER(ctypes.c_ulong))]
            class KI(ctypes.Structure): _fields_ = [("vk", ctypes.c_ushort), ("scan", ctypes.c_ushort), ("flags", ctypes.c_ulong), ("time", ctypes.c_ulong), ("extra", ctypes.POINTER(ctypes.c_ulong))]
            class U(ctypes.Union): _fields_ = [("mi", MI), ("ki", KI)]
            class IN(ctypes.Structure): _fields_ = [("type", ctypes.c_ulong), ("u", U)]
            s.IN, s.MI, s.KI, s.u32 = IN, MI, KI, ctypes.windll.user32; s.ok = True
        except Exception:
            pass
    def _send(s, inp):
        s.u32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(s.IN))
    def key(s, name, down):
        if not s.ok or name not in VK: return
        vk = VK[name]; sc = s.u32.MapVirtualKeyW(vk, 0)
        fl = 8 | (1 if name in EXT_KEYS else 0) | (0 if down else 2)
        i = s.IN(); i.type = 1; i.u.ki = s.KI(vk, sc, fl, 0, None); s._send(i)
    def move(s, dx, dy):
        if not s.ok: return
        i = s.IN(); i.type = 0; i.u.mi = s.MI(int(dx), int(dy), 0, 1, 0, None); s._send(i)
    def button(s, b, down):
        if not s.ok: return
        f = {("left", True): 2, ("left", False): 4, ("right", True): 8, ("right", False): 0x10, ("middle", True): 0x20, ("middle", False): 0x40}[(b, down)]
        i = s.IN(); i.type = 0; i.u.mi = s.MI(0, 0, 0, f, 0, None); s._send(i)
    def wheel(s, n):
        if not s.ok: return
        i = s.IN(); i.type = 0; i.u.mi = s.MI(0, 0, ctypes.c_ulong(int(n) * 120 & 0xFFFFFFFF).value, 0x800, 0, None); s._send(i)

LAY = DATA / "layouts"
def _L(name, els):
    return dict(name=name, mode="kbm", elements=[dict(id=f"e{i}", **e) for i, e in enumerate(els)])
def _hot(keys, y=10, x0=30, step=7):
    return [dict(t="key", label=k, x=x0 + i * step, y=y, w=6.4, h=11, key=k) for i, k in enumerate(keys)]
TEMPLATES = {
    "Shooter (FPS)": lambda: _L("Shooter (FPS)", [
        dict(t="look", label="Aim", x=50, y=12, w=48, h=80, sens=1.3, tap=True), dict(t="move", label="Move", x=3, y=46, w=26, h=48, keys=["w", "a", "s", "d"]),
        dict(t="key", label="Jump", x=33, y=74, w=11, h=18, key="space"), dict(t="key", label="Sprint", x=33, y=52, w=11, h=18, key="shift", toggle=True),
        dict(t="key", label="Crouch", x=45, y=74, w=10, h=18, key="ctrl", toggle=True), dict(t="mouse", label="Fire", x=85, y=58, w=13, h=26, btn="left"),
        dict(t="mouse", label="ADS", x=71, y=66, w=12, h=22, btn="right"), dict(t="key", label="Reload", x=88, y=34, w=10, h=16, key="r"),
        dict(t="key", label="Use", x=77, y=34, w=10, h=16, key="e"), dict(t="key", label="Scores", x=2, y=12, w=10, h=12, key="tab"),
        dict(t="key", label="Menu", x=13, y=12, w=9, h=12, key="esc")] + _hot(["1", "2", "3", "4"], 12, 34)),
    "Survival / Sandbox": lambda: _L("Survival / Sandbox", [
        dict(t="look", label="Look", x=52, y=24, w=46, h=68, sens=1.2, tap=False), dict(t="move", label="Move", x=3, y=46, w=26, h=48, keys=["w", "a", "s", "d"]),
        dict(t="key", label="Jump", x=33, y=74, w=11, h=18, key="space"), dict(t="key", label="Sprint", x=33, y=52, w=11, h=18, key="shift", toggle=True),
        dict(t="mouse", label="Hit", x=85, y=58, w=13, h=26, btn="left"), dict(t="mouse", label="Place", x=71, y=66, w=12, h=22, btn="right"),
        dict(t="key", label="Use", x=88, y=38, w=10, h=16, key="e"), dict(t="key", label="Bag", x=77, y=38, w=10, h=16, key="i"), dict(t="key", label="Drop", x=66, y=38, w=10, h=16, key="q"),
        dict(t="key", label="Menu", x=2, y=12, w=9, h=12, key="esc")] + _hot(["1", "2", "3", "4", "5", "6", "7", "8", "9"], 12, 22, 6.4)),
    "Strategy / MOBA": lambda: _L("Strategy / MOBA", [
        dict(t="look", label="Mouse pad", x=4, y=14, w=56, h=78, sens=2.0, tap=True), dict(t="mouse", label="Right click", x=84, y=64, w=14, h=26, btn="right"),
        dict(t="mouse", label="Left click", x=68, y=64, w=14, h=26, btn="left"), dict(t="key", label="Q", x=63, y=14, w=9, h=15, key="q"), dict(t="key", label="W", x=73, y=14, w=9, h=15, key="w"),
        dict(t="key", label="E", x=83, y=14, w=9, h=15, key="e"), dict(t="key", label="R", x=63, y=32, w=9, h=15, key="r"), dict(t="key", label="A", x=73, y=32, w=9, h=15, key="a"),
        dict(t="key", label="S", x=83, y=32, w=9, h=15, key="s"), dict(t="key", label="Shift", x=63, y=48, w=14, h=14, key="shift", toggle=True), dict(t="key", label="Ctrl", x=79, y=48, w=14, h=14, key="ctrl", toggle=True),
        dict(t="scroll", label="Zoom +", x=2, y=2, w=10, h=11, dir="up"), dict(t="scroll", label="Zoom -", x=13, y=2, w=10, h=11, dir="down"), dict(t="key", label="Esc", x=88, y=2, w=10, h=11, key="esc")]),
    "Platformer": lambda: _L("Platformer", [
        dict(t="key", label="◀", x=4, y=58, w=14, h=30, key="left"), dict(t="key", label="▶", x=20, y=58, w=14, h=30, key="right"), dict(t="key", label="▲", x=12, y=26, w=14, h=28, key="up"),
        dict(t="key", label="Jump", x=84, y=58, w=14, h=30, key="space"), dict(t="key", label="Action", x=68, y=64, w=14, h=26, key="x"), dict(t="key", label="Dash", x=76, y=30, w=14, h=24, key="z"),
        dict(t="key", label="Pause", x=44, y=12, w=12, h=12, key="esc"), dict(t="key", label="Enter", x=44, y=84, w=12, h=12, key="enter")]),
    "Racing": lambda: _L("Racing", [
        dict(t="key", label="◀", x=4, y=50, w=16, h=40, key="a"), dict(t="key", label="▶", x=22, y=50, w=16, h=40, key="d"), dict(t="key", label="Gas", x=80, y=40, w=18, h=50, key="w"),
        dict(t="key", label="Brake", x=60, y=50, w=18, h=40, key="s"), dict(t="key", label="Handbrake", x=44, y=70, w=14, h=20, key="space"), dict(t="key", label="Nitro", x=82, y=14, w=14, h=20, key="shift"),
        dict(t="key", label="Camera", x=44, y=14, w=14, h=16, key="c"), dict(t="key", label="Reset", x=24, y=14, w=14, h=16, key="r")]),
    "Simple WASD + mouse": lambda: _L("Simple WASD + mouse", [
        dict(t="look", label="Mouse", x=50, y=12, w=48, h=80, sens=1.2, tap=True), dict(t="move", label="Move", x=3, y=46, w=26, h=48, keys=["w", "a", "s", "d"]),
        dict(t="key", label="Space", x=33, y=74, w=14, h=18, key="space"), dict(t="key", label="E", x=33, y=52, w=11, h=18, key="e"),
        dict(t="mouse", label="Left", x=84, y=64, w=14, h=26, btn="left"), dict(t="mouse", label="Right", x=68, y=64, w=14, h=26, btn="right")]),
}

def clean_layout(d):
    """Validate a layout from a phone, a file or an AI. Returns a safe dict, or raises ValueError."""
    if not isinstance(d, dict) or not isinstance(d.get("elements"), list): raise ValueError("That isn't a layout (no 'elements' list).")
    out = []; num = lambda v, a, b, dflt: max(a, min(b, float(v))) if isinstance(v, (int, float)) else dflt
    for i, e in enumerate(d["elements"][:40]):
        if not isinstance(e, dict) or e.get("t") not in ("key", "mouse", "move", "look", "scroll"): continue
        t = e["t"]; w = num(e.get("w"), 5, 70, 12); h = num(e.get("h"), 6, 90, 16)
        c = dict(id=f"e{i}", t=t, label=str(e.get("label", ""))[:12], w=w, h=h, x=num(e.get("x"), 0, 100 - w, 0), y=num(e.get("y"), 0, 100 - h, 0))
        if t == "key":
            toks = [k.strip().lower() for k in str(e.get("key", "")).split("+")]
            if not toks or any(k not in VK for k in toks): continue
            c["key"] = "+".join(toks); c["toggle"] = bool(e.get("toggle"))
        elif t == "mouse": c["btn"] = e.get("btn") if e.get("btn") in ("left", "right", "middle") else "left"
        elif t == "move":
            ks = [str(k).strip().lower() for k in (e.get("keys") or ["w", "a", "s", "d"])][:4]
            if len(ks) != 4 or any(k not in VK for k in ks): continue
            c["keys"] = ks
        elif t == "look": c["sens"] = num(e.get("sens"), .3, 4, 1.2); c["tap"] = e.get("tap") is not False
        elif t == "scroll": c["dir"] = "down" if e.get("dir") == "down" else "up"
        out.append(c)
    if not out: raise ValueError("The layout has no usable buttons.")
    return dict(name=(str(d.get("name") or "My layout")[:40]).strip() or "My layout", mode="kbm", elements=out)

def _slug(n): return re.sub(r"[^a-z0-9]+", "-", n.lower()).strip("-")[:40] or "layout"
def save_layout(d):
    LAY.mkdir(exist_ok=True); (LAY / (_slug(d["name"]) + ".json")).write_text(json.dumps(d), encoding="utf-8")
def list_layouts():
    LAY.mkdir(exist_ok=True)
    if not any(LAY.glob("*.json")):
        for f in TEMPLATES.values(): save_layout(f())
    out = []
    for f in sorted(LAY.glob("*.json")):
        try: out.append(clean_layout(json.loads(f.read_text(encoding="utf-8"))))
        except Exception: pass
    return out
def delete_layout(name):
    (LAY / (_slug(name) + ".json")).unlink(missing_ok=True)

LAYOUT_SPEC = """Return ONLY one JSON object (no markdown, no commentary) describing a phone touch-control layout used in landscape.
Schema: {"name": string, "mode": "kbm", "elements": [ up to 30 elements ]}
Each element: {"t": type, "label": short text (max 12 characters), "x": 0-100, "y": 0-100, "w": 5-70, "h": 6-90, ...extra fields}
x and y are the top-left corner and w and h the size, all as percentages of the screen. Keep everything on screen (x+w<=100, y+h<=100) and avoid overlaps.
Types:
 "key": extra field "key" = a key name or a combo such as "ctrl+c"; optional "toggle": true makes the button latch on/off (good for sprint or crouch).
 "mouse": extra field "btn" = "left", "right" or "middle".
 "move": a thumbstick that presses four keys; extra field "keys" = [up, left, down, right], for example ["w","a","s","d"].
 "look": a touchpad that moves the mouse; extra fields "sens" (0.3-4) and "tap" (true = tapping clicks the left button).
 "scroll": a mouse wheel button; extra field "dir" = "up" or "down".
Valid key names: a-z, 0-9, f1-f12, space, enter, esc, tab, shift, ctrl, alt, caps, backspace, delete, insert, home, end, pgup, pgdn, up, down, left, right, num0-num9 and these symbols: ; = , - . / ` [ ] '
Comfort rules: thumbs rest in the bottom-left and bottom-right corners. Put movement at the bottom-left, the look/aim pad on the right, the most used action buttons near the right thumb, and keep the top 10% of the screen free."""
def ai_prompt(game, controls, prefs):
    return (LAYOUT_SPEC + f"\n\nGame: {game or 'unknown'}\nKnown keyboard and mouse controls: {controls.strip() or 'not given, so use what you know about this game'}\n"
            f"The player's preferences: {prefs.strip() or 'none'}\nMake the layout comfortable for exactly this game.")
def parse_layout_text(t):
    a, b = t.find("{"), t.rfind("}")
    if a < 0 or b <= a: raise ValueError("No JSON layout found in that text.")
    return clean_layout(json.loads(t[a:b + 1]))
def ai_call(prompt):
    k = ST["ai_key"].strip()
    if not k: raise ValueError("Enter your Anthropic API key first, or use “Copy prompt” and paste the answer back.")
    body = json.dumps({"model": ST["ai_model"], "max_tokens": 3000, "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", body, {"x-api-key": k, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    try: j = json.loads(urllib.request.urlopen(req, timeout=90).read())
    except urllib.error.HTTPError as ex: raise ValueError(f"The AI service said {ex.code}: {ex.read()[:200].decode('utf-8', 'ignore')}")
    return "".join(b.get("text", "") for b in j.get("content", []))

class LinkServer:
    PRIV = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "127.0.0.0/8", "100.64.0.0/10")]
    COL = ["#3b8cff", "#e5483f", "#43c463", "#f5c542"]
    def __init__(s):
        s.httpd = None; s.running = False; s.port = 8765; s.code = ""; s.players = {}; s.lock = threading.RLock(); s.fail = {}
        s.vg = None; s.vg_err = ""; s.MAP = {}; s.cv = threading.Condition(); s.jpg = b""; s.fid = 0; s.viewers = 0
        s.cap_thread = None; s.events = []; s.grab = None; s.icon = b""; s.err = ""; s._drv = (0, False)
        s.inject = None; s.allowed = []; s.game = None; s._fg = (0, False); s.focus_override = None; s._inj = None

    def ip_ok(s, ip):
        try: a = ipaddress.ip_address(ip)
        except Exception: return False
        return any(a in n for n in s.PRIV if n.version == a.version)

    @staticmethod
    def local_ip():
        try:
            so = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); so.connect(("10.255.255.255", 1)); ip = so.getsockname()[0]; so.close(); return ip
        except Exception:
            return "127.0.0.1"
    def url(s):
        return f"http://{s.local_ip()}:{s.port}"

    def driver_ok(s):
        if time.time() - s._drv[0] > 10:
            try: ok = subprocess.run(["sc", "query", "ViGEmBus"], capture_output=True, creationflags=0x08000000).returncode == 0
            except Exception: ok = False
            s._drv = (time.time(), ok)
        return s._drv[1]

    def _mkpad(s):
        if s.vg is None:
            try:
                import vgamepad as vg; X = vg.XUSB_BUTTON; s.vg = vg
                s.MAP = {1: X.XUSB_GAMEPAD_A, 2: X.XUSB_GAMEPAD_B, 4: X.XUSB_GAMEPAD_X, 8: X.XUSB_GAMEPAD_Y, 16: X.XUSB_GAMEPAD_LEFT_SHOULDER,
                         32: X.XUSB_GAMEPAD_RIGHT_SHOULDER, 64: X.XUSB_GAMEPAD_BACK, 128: X.XUSB_GAMEPAD_START, 256: X.XUSB_GAMEPAD_LEFT_THUMB,
                         512: X.XUSB_GAMEPAD_RIGHT_THUMB, 1024: X.XUSB_GAMEPAD_DPAD_UP, 2048: X.XUSB_GAMEPAD_DPAD_DOWN,
                         4096: X.XUSB_GAMEPAD_DPAD_LEFT, 8192: X.XUSB_GAMEPAD_DPAD_RIGHT}
            except Exception as ex:
                s.vg = False; s.vg_err = str(ex)
        if not s.vg: return None
        try: return s.vg.VX360Gamepad()
        except Exception as ex:
            s.vg_err = str(ex); return None

    def snapshot(s):
        with s.lock:
            return [dict(token=t, name=p["name"], slot=p["slot"], pad=bool(p["pad"]), away=time.time() - p["last"] > 6, ip=p["ip"], kbm=bool(p["kbm"]))
                    for t, p in sorted(s.players.items(), key=lambda kv: kv[1]["slot"])]

    def join(s, ip, d):
        now = time.time(); f = s.fail.get(ip, [0, 0])
        if f[1] > now: return dict(ok=False, err="Too many wrong codes. Try again in a minute.")
        if str(d.get("code", "")).strip() != s.code:
            f[0] += 1
            if f[0] >= 5: f = [0, now + 60]
            s.fail[ip] = f; return dict(ok=False, err="Wrong code")
        s.fail.pop(ip, None)
        with s.lock:
            used = {p["slot"] for p in s.players.values()}; slot = next((i for i in range(1, 5) if i not in used), 0)
            if not slot: return dict(ok=False, err="The game is full (4 players)")
            name = (str(d.get("name") or "Player")[:16]).strip() or "Player"; tok = secrets.token_urlsafe(16)
            pad = s._mkpad(); s.players[tok] = dict(name=name, slot=slot, pad=pad, b=0, last=now, ip=ip, plock=threading.Lock(), kbm=False, keys=set(), btns=set())
        s.events.append((f"{name} joined", f"Player {slot}" + ("" if pad else " — view only (no controller driver)"))); bus.link.emit()
        return dict(ok=True, token=tok, slot=slot, pad=bool(pad), stream=bool(ST["link_stream"]))

    def apply(s, pl, d):
        pl["last"] = time.time(); pad = pl["pad"]
        if not pad: return
        fl = lambda k: max(-1.0, min(1.0, float(d.get(k, 0) or 0)))
        with pl["plock"]:
            b = int(d.get("b", 0) or 0); ch = b ^ pl["b"]
            if ch:
                for bit, btn in s.MAP.items():
                    if ch & bit: (pad.press_button if b & bit else pad.release_button)(button=btn)
                pl["b"] = b
            pad.left_joystick_float(fl("lx"), fl("ly")); pad.right_joystick_float(fl("rx"), fl("ry"))
            pad.left_trigger_float(fl("lt")); pad.right_trigger_float(fl("rt")); pad.update()

    def leave(s, tok, silent=False, why="left"):
        with s.lock: pl = s.players.pop(tok, None)
        if not pl: return
        s.release_all(pl); pad = pl["pad"]
        if pad:
            try: pad.reset(); pad.update()
            except Exception: pass
        pl["pad"] = None; del pad
        if not silent: s.events.append((f"{pl['name']} {why}", f"Player {pl['slot']} slot is free")); bus.link.emit()

    # --- keyboard & mouse (guarded)
    def injector(s):
        if s.inject: return s.inject
        if not s._inj: s._inj = Injector()
        return s._inj
    def set_game(s, g):
        s.game = g; s.allowed = [p for p in (g.get("dir"), g.get("exe"), g["id"] if g["source"] == "manual" else None) if p]
    def set_kbm(s, tok, on):
        with s.lock: pl = s.players.get(tok)
        if pl:
            pl["kbm"] = bool(on)
            if not on: s.release_all(pl)
            bus.link.emit()
    def focus_ok(s):
        if s.focus_override is not None: return s.focus_override
        if not ST["link_guard"]: return True
        now = time.time()
        if now - s._fg[0] < .3: return s._fg[1]
        ok = False
        try:
            import psutil
            pid = ctypes.c_ulong(); ctypes.windll.user32.GetWindowThreadProcessId(ctypes.windll.user32.GetForegroundWindow(), ctypes.byref(pid))
            exe = os.path.normpath(psutil.Process(pid.value).exe()).lower()
            for p in s.allowed:
                pl = os.path.normpath(p).lower()
                if exe == pl or exe.startswith(pl + os.sep): ok = True
        except Exception:
            ok = False
        s._fg = (now, ok); return ok
    def release_all(s, pl):
        inj = s.injector()
        for k in list(pl.get("keys", ())):
            try: inj.key(k, False)
            except Exception: pass
        for b in list(pl.get("btns", ())):
            try: inj.button(b, False)
            except Exception: pass
        pl["keys"] = set(); pl["btns"] = set()
    def kbm_apply(s, pl, evs):
        ok = s.focus_ok(); inj = s.injector()
        for ev in (evs if isinstance(evs, list) else [])[:150]:
            try:
                t = ev[0]
                if t == "kd":
                    k = str(ev[1]).lower()
                    if ok and k in VK and k not in pl["keys"]: inj.key(k, True); pl["keys"].add(k)
                elif t == "ku":
                    k = str(ev[1]).lower()
                    if k in pl["keys"]: inj.key(k, False); pl["keys"].discard(k)
                elif t == "mm":
                    if ok: inj.move(max(-400, min(400, int(ev[1]))), max(-400, min(400, int(ev[2]))))
                elif t == "mb":
                    b = str(ev[1]); on = bool(int(ev[2]))
                    if b in ("left", "right", "middle"):
                        if on and ok and b not in pl["btns"]: inj.button(b, True); pl["btns"].add(b)
                        elif not on and b in pl["btns"]: inj.button(b, False); pl["btns"].discard(b)
                elif t == "ws":
                    if ok: inj.wheel(max(-10, min(10, int(ev[1]))))
                elif t == "ra": s.release_all(pl)
            except Exception:
                pass
        return ok

    def _reaper(s):
        while s.running:
            time.sleep(3)
            for t, p in list(s.players.items()):
                if time.time() - p["last"] > 45: s.leave(t, why="timed out")

    def ensure_cap(s):
        with s.lock:
            if s.cap_thread and s.cap_thread.is_alive(): return
            s.cap_thread = threading.Thread(target=s._cap, daemon=True); s.cap_thread.start()

    def _cap(s):
        m = None
        try:
            if not s.grab:
                import mss
                m = mss.mss()
                if len(m.monitors) <= 1:
                    raise RuntimeError("No display monitors were detected.")
            while s.running and s.viewers > 0:
                t0 = time.time()
                if s.grab:
                    qi = s.grab()
                else:
                    # mss index 0 is the combined virtual desktop; 1..N are individual displays.
                    idx = int(ST.get("link_monitor", 1) or 1)
                    idx = max(1, min(idx, len(m.monitors) - 1))
                    mon = m.monitors[idx]
                    im = m.grab(mon)
                    qi = QImage(im.bgra, im.width, im.height, im.width * 4, QImage.Format.Format_RGB32).copy()
                w, q = {"Low": (640, 45), "Medium": (960, 55), "High": (1280, 65)}.get(ST["link_quality"], (960, 55))
                if qi.width() > w: qi = qi.scaledToWidth(w, Qt.TransformationMode.FastTransformation)
                ba = QByteArray(); buf = QBuffer(ba); buf.open(QIODevice.OpenModeFlag.WriteOnly); qi.save(buf, "JPEG", q)
                with s.cv:
                    s.jpg = bytes(ba); s.fid += 1; s.cv.notify_all()
                time.sleep(max(0.0, .05 - (time.time() - t0)))
        except Exception as ex:
            s.err = f"Screen capture failed: {ex}"
        finally:
            try:
                if m: m.close()
            except Exception: pass

    def start(s):
        if s.running: return True, ""
        srv = s
        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def log_message(self, *a): pass
            def reply(self, code, body, ctype="application/json"):
                self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store"); self.end_headers(); self.wfile.write(body)
            def guard(self):
                if srv.ip_ok(self.client_address[0]): return True
                self.reply(403, b'{"ok":false,"err":"Not on your local network"}'); return False
            def me(self, tok):
                with srv.lock: return srv.players.get(tok)
            def do_GET(self):
                if not self.guard(): return
                u = urllib.parse.urlparse(self.path); tok = (urllib.parse.parse_qs(u.query).get("t") or [""])[0]
                if u.path == "/": self.reply(200, PHONE_HTML.encode("utf-8"), "text/html; charset=utf-8")
                elif u.path == "/icon.png": self.reply(200, srv.icon, "image/png")
                elif u.path == "/state":
                    pl = self.me(tok)
                    if not pl: self.reply(200, b'{"ok":false}'); return
                    pl["last"] = time.time()
                    self.reply(200, json.dumps({"ok": True, "players": [dict(name=p["name"], slot=p["slot"]) for p in srv.snapshot()],
                                                "kbm": bool(pl["kbm"] and ST["link_kbm"]), "focus": srv.focus_ok(),
                                                "default": ST["link_layouts"].get(key(srv.game), "") if srv.game else ""}).encode())
                elif u.path == "/layouts":
                    pl = self.me(tok)
                    if not pl or not (pl["kbm"] and ST["link_kbm"]): self.reply(200, b'{"ok":false}'); return
                    self.reply(200, json.dumps({"ok": True, "layouts": list_layouts(), "default": ST["link_layouts"].get(key(srv.game), "") if srv.game else ""}).encode())
                elif u.path == "/stream":
                    if not self.me(tok) or not ST["link_stream"]: self.reply(403, b""); return
                    self.send_response(200); self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                    self.send_header("Cache-Control", "no-cache"); self.send_header("Connection", "close"); self.end_headers()
                    with srv.lock: srv.viewers += 1
                    srv.ensure_cap(); last = -1
                    try:
                        while srv.running and self.me(tok) and ST["link_stream"]:
                            with srv.cv:
                                srv.cv.wait_for(lambda: srv.fid != last or not srv.running, timeout=2); jpg, fid = srv.jpg, srv.fid
                            if fid == last or not jpg: continue
                            last = fid; self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(jpg) + jpg + b"\r\n")
                    except Exception: pass
                    finally:
                        with srv.lock: srv.viewers -= 1
                    self.close_connection = True
                else: self.reply(404, b"")
            def do_POST(self):
                if not self.guard(): return
                try: d = json.loads(self.rfile.read(min(65536, int(self.headers.get("Content-Length") or 0))) or b"{}")
                except Exception: d = {}
                p = self.path
                if p == "/join": self.reply(200, json.dumps(srv.join(self.client_address[0], d)).encode())
                elif p == "/input":
                    pl = self.me(d.get("t"))
                    if pl: srv.apply(pl, d)
                    self.reply(200, b'{"ok":true}' if pl else b'{"ok":false}')
                elif p == "/kbm":
                    pl = self.me(d.get("t")); allowed = bool(pl and pl["kbm"] and ST["link_kbm"])
                    if pl: pl["last"] = time.time()
                    focus = srv.kbm_apply(pl, d.get("ev")) if allowed else False
                    if pl and not allowed and (pl["keys"] or pl["btns"]): srv.release_all(pl)
                    self.reply(200, json.dumps({"ok": bool(pl), "kbm": allowed, "focus": bool(focus)}).encode())
                elif p == "/layout/save":
                    pl = self.me(d.get("t"))
                    if not (pl and pl["kbm"] and ST["link_kbm"]): self.reply(200, b'{"ok":false,"err":"Not allowed"}'); return
                    try: lay = clean_layout(d.get("layout")); save_layout(lay); self.reply(200, b'{"ok":true}')
                    except Exception as ex: self.reply(200, json.dumps({"ok": False, "err": str(ex)}).encode())
                elif p == "/leave": srv.leave(d.get("t")); self.reply(200, b'{"ok":true}')
                else: self.reply(404, b"")
        s.httpd = None
        for port in range(8765, 8776):
            try:
                s.httpd = http.server.ThreadingHTTPServer(("0.0.0.0", port), H); s.port = port; break
            except OSError: continue
        if not s.httpd: return False, "Couldn't open a port for Phone Link."
        s.httpd.daemon_threads = True; s.code = f"{secrets.randbelow(10 ** 6):06d}"; s.running = True; s.err = ""
        threading.Thread(target=s.httpd.serve_forever, daemon=True).start(); threading.Thread(target=s._reaper, daemon=True).start()
        bus.link.emit(); return True, ""

    def new_code(s):
        s.code = f"{secrets.randbelow(10 ** 6):06d}"; bus.link.emit()

    def stop(s):
        if not s.running: return
        s.running = False
        with s.cv: s.cv.notify_all()
        try: s.httpd.shutdown(); s.httpd.server_close()
        except Exception: pass
        for t in list(s.players): s.leave(t, silent=True)
        s.httpd = None; bus.link.emit()

link = LinkServer()
atexit.register(link.stop)

# ----- folders -> games
BAD = ("unins", "setup", "crash", "redist", "vcredist", "dxsetup", "dotnet", "cleanup", "touchup",
       "activation", "installer", "report", "easyanticheat", "battleye", "7z", "notification")
def find_exe(folder, depth=3):
    base = Path(folder); fl = re.sub(r"\W", "", base.name.lower()); best, bs = None, -1
    for root, dirs, files in os.walk(folder):
        if len(Path(root).relative_to(base).parts) >= depth:
            dirs[:] = []
        for f in files:
            if f.lower().endswith(".exe") and not any(b in f.lower() for b in BAD):
                p = Path(root) / f; st = re.sub(r"\W", "", p.stem.lower())
                try:
                    sc = p.stat().st_size + (10 ** 9 if st and (st in fl or fl in st) else 0)
                except Exception:
                    continue
                if sc > bs:
                    best, bs = p, sc
    return str(best) if best else None

def folder_games():
    out = []
    for fo in ST["folders"]:
        try:
            for c in sorted(Path(fo).iterdir()):
                if c.is_dir():
                    exe = find_exe(c)
                    if exe:
                        out.append(dict(source="manual", id=exe, name=clean_name(c.name) or c.name, dir=str(c), folder=True))
                elif c.suffix.lower() == ".exe" and not any(b in c.name.lower() for b in BAD):
                    out.append(dict(source="manual", id=str(c), name=clean_name(c.stem) or c.stem, folder=True))
        except Exception:
            pass
    return out

# ----- other stores
def reg_items(path):
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path)
    except Exception:
        return []
    out = []
    for i in range(winreg.QueryInfoKey(k)[0]):
        try:
            n = winreg.EnumKey(k, i); sk = winreg.OpenKey(k, n); d = {"_key": n}
            for j in range(winreg.QueryInfoKey(sk)[1]):
                a, b, _ = winreg.EnumValue(sk, j); d[a] = b
            out.append(d)
        except Exception:
            pass
    return out

def gog_games():
    return [dict(source="gog", id=str(d.get("gameID", d["_key"])), name=d["gameName"], exe=d.get("exe"), dir=d.get("path", ""))
            for d in reg_items(r"SOFTWARE\WOW6432Node\GOG.com\Games") if d.get("gameName") and d.get("exe")]

def ea_games():
    out = []
    for d in reg_items(r"SOFTWARE\WOW6432Node\EA Games"):
        p = d.get("Install Dir")
        exe = find_exe(p) if p and Path(p).is_dir() else None
        if exe:
            out.append(dict(source="ea", id=d["_key"], name=d["_key"], exe=exe, dir=p))
    return out

def ubi_games():
    out = []
    for d in reg_items(r"SOFTWARE\WOW6432Node\Ubisoft\Launcher\Installs"):
        p = d.get("InstallDir", "")
        if p:
            out.append(dict(source="ubi", id=d["_key"], name=Path(p.rstrip("/\\")).name, dir=p,
                            uri=f"uplay://launch/{d['_key']}/0"))
    return out

def pfn_hash(pub):
    import hashlib
    bits = "".join(f"{b:08b}" for b in hashlib.sha256(pub.encode("utf-16-le")).digest()[:8]) + "0"
    A = "0123456789abcdefghjkmnpqrstvwxyz"
    return "".join(A[int(bits[i:i + 5], 2)] for i in range(0, 65, 5))

def xbox_games():
    import xml.etree.ElementTree as ET
    out = []
    for L in "CDEFGH":
        base = Path(f"{L}:/XboxGames")
        if not base.is_dir():
            continue
        for gd in base.iterdir():
            try:
                r = ET.parse(gd / "Content" / "appxmanifest.xml").getroot()
                idn = r.find("{*}Identity"); app = r.find(".//{*}Application")
                pfn = idn.get("Name") + "_" + pfn_hash(idn.get("Publisher"))
                out.append(dict(source="xbox", id=pfn, name=gd.name, dir=str(gd), uri=f"shell:AppsFolder\\{pfn}!{app.get('Id')}"))
            except Exception:
                pass
    return out

# ----- system helpers
def set_startup(on):
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE)
        if on:
            cmd = (f'"{sys.executable}" --minimized' if getattr(sys, "frozen", False)
                   else f'"{sys.executable}" "{Path(__file__).resolve()}" --minimized')
            winreg.SetValueEx(k, "HumbleLauncher", 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(k, "HumbleLauncher")
            except FileNotFoundError:
                pass
    except Exception:
        pass

def make_ico(path):
    from PyQt6.QtCore import QBuffer, QByteArray, QIODevice
    ba = QByteArray(); buf = QBuffer(ba); buf.open(QIODevice.OpenModeFlag.WriteOnly)
    h_pixmap(256).save(buf, "PNG"); data = bytes(ba)
    Path(path).write_bytes(struct.pack("<HHH", 0, 0, 1) + struct.pack("<BBBBHHII", 0, 0, 0, 0, 1, 32, len(data), 22) + data)

def make_shortcut(where):
    ico = DATA / "HumbleLauncher.ico"; make_ico(ico)
    q = lambda x: str(x).replace("'", "''")
    if getattr(sys, "frozen", False):
        tgt, args, wd = sys.executable, "", str(Path(sys.executable).parent)
    else:
        pw = Path(sys.executable).with_name("pythonw.exe")
        tgt = str(pw if pw.exists() else sys.executable)
        args = f'"{Path(__file__).resolve()}"'; wd = str(Path(__file__).resolve().parent)
    ps = (f"$d=[Environment]::GetFolderPath('{where}');"
          f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut($d+'\\Humble L.lnk');"
          f"$s.TargetPath='{q(tgt)}';$s.Arguments='{q(args)}';$s.WorkingDirectory='{q(wd)}';"
          f"$s.IconLocation='{q(ico)},0';$s.Description='Humble Launcher';$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps], check=True, creationflags=0x08000000)

def backup(path):
    import zipfile
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(CONFIG, "config.json")
        for f in COVERS.glob("*"):
            z.write(f, f"covers/{f.name}")

def restore(path):
    import zipfile
    with zipfile.ZipFile(path) as z:
        z.extractall(DATA)
    ST.clear(); ST.update(load_settings())

def check_update(manual=True):
    repo = ST.get("update_repo", "").strip()
    if not repo:
        bus.msg.emit("Enter a GitHub repo (user/name) under Updates first."); return
    def run():
        try:
            j = json.loads(urllib.request.urlopen(f"https://api.github.com/repos/{repo}/releases/latest", timeout=10).read())
            tag = j["tag_name"].lstrip("vV")
            if tag != VERSION:
                bus.msg.emit(f"Update available: v{tag}")
                if manual:
                    webbrowser.open(j["html_url"])
            elif manual:
                bus.msg.emit("You're up to date.")
        except Exception:
            if manual:
                bus.msg.emit("Couldn't check for updates.")
    threading.Thread(target=run, daemon=True).start()

# ---------------------------------------------------------------- covers
class Bus(QObject):
    cover = pyqtSignal()
    meta = pyqtSignal()
    msg = pyqtSignal(str)
    art = pyqtSignal(str)
    sync = pyqtSignal()
    link = pyqtSignal()
bus = Bus()

def custom_cover(g):
    for f in COVERS.glob(key(g) + ".*"):
        return f
    return None

def auto_cover(g):
    if g["source"] != "steam":
        c = CACHE / f"{key(g)}.jpg"
        if c.exists():
            return c
        request_poster(g); return None
    root = Path(g["steam_root"]) / "appcache" / "librarycache"
    for pat in (f"{g['id']}_library_600x900.jpg", f"{g['id']}/**/library_600x900.jpg"):
        for f in root.glob(pat):
            return f
    cached = CACHE / f"{key(g)}.jpg"
    if cached.exists():
        return cached
    def dl():
        try:
            url = f"https://cdn.cloudflare.steamstatic.com/steam/apps/{g['id']}/library_600x900.jpg"
            urllib.request.urlretrieve(url, cached)
            bus.cover.emit()
        except Exception:
            pass
    threading.Thread(target=dl, daemon=True).start()
    return None

def placeholder(name):
    pm = QPixmap(CW, CH)
    p = QPainter(pm)
    gr = QLinearGradient(0, 0, CW, CH)
    gr.setColorAt(0, QColor("#2a0f4d")); gr.setColorAt(1, QColor("#0d0618"))
    p.fillRect(0, 0, CW, CH, gr)
    p.setPen(QColor("#d8b8ff")); f = QFont("Segoe UI", 13, QFont.Weight.Bold); p.setFont(f)
    p.drawText(QRectF(12, 12, CW - 24, CH - 24),
               Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, name)
    p.end()
    return pm

def make_icon(g):
    f = custom_cover(g) or auto_cover(g)
    pm = QPixmap(str(f)) if f else QPixmap()
    if pm.isNull():
        pm = placeholder(g["name"])
    pm = pm.scaled(CW, CH, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                   Qt.TransformationMode.SmoothTransformation)
    x, y = (pm.width() - CW) // 2, (pm.height() - CH) // 2
    return QIcon(pm.copy(x, y, CW, CH))

# ---------------------------------------------------------------- icon / gamepad / details
def h_pixmap(sz=256):
    pm = QPixmap(sz, sz); pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm); p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
    bg = QLinearGradient(0, 0, sz, sz); bg.setColorAt(0, QColor("#220c42")); bg.setColorAt(1, QColor("#09050f"))
    p.setBrush(bg); p.setPen(QPen(QColor(157, 78, 255, 220), sz * .02))
    p.drawRoundedRect(QRectF(sz * .03, sz * .03, sz * .94, sz * .94), sz * .22, sz * .22)
    path = QPainterPath(); path.addText(0, 0, QFont("Segoe UI Black", 100), "H"); br = path.boundingRect()
    p.translate(sz / 2, sz / 2); k = sz * .6 / br.height(); p.scale(k, k); p.translate(-br.center().x(), -br.center().y())
    for w, a in ((34, 25), (20, 50), (10, 90)):
        p.setPen(QPen(QColor(157, 78, 255, a), w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush); p.drawPath(path)
    hg = QLinearGradient(0, br.top(), 0, br.bottom())
    hg.setColorAt(0, QColor("#e2c4ff")); hg.setColorAt(.5, QColor("#a855ff")); hg.setColorAt(1, QColor("#6d1fd6"))
    p.setPen(Qt.PenStyle.NoPen); p.setBrush(hg); p.drawPath(path); p.end()
    return pm

class Pad:
    """Xbox controller via XInput (Windows only)."""
    def __init__(s):
        s.ok = False
        try:
            class GP(ctypes.Structure):
                _fields_ = [("b", ctypes.c_ushort), ("lt", ctypes.c_ubyte), ("rt", ctypes.c_ubyte), ("lx", ctypes.c_short),
                            ("ly", ctypes.c_short), ("rx", ctypes.c_short), ("ry", ctypes.c_short)]
            class XS(ctypes.Structure):
                _fields_ = [("pkt", ctypes.c_ulong), ("gp", GP)]
            s.st = XS(); s.fn = ctypes.windll.xinput1_4.XInputGetState; s.ok = True
        except Exception:
            pass
    def read(s):
        if not s.ok or s.fn(0, ctypes.byref(s.st)) != 0:
            return None
        g = s.st.gp; b = g.b
        dx = (1 if (b & 8 or g.lx > 16000) else 0) - (1 if (b & 4 or g.lx < -16000) else 0)
        dy = (1 if (b & 2 or g.ly < -16000) else 0) - (1 if (b & 1 or g.ly > 16000) else 0)
        return b, dx, dy

class Detail(QDialog):
    loaded = pyqtSignal(str, str, str)
    def __init__(s, win, g):
        super().__init__(win); s.g = g; s.win = win; s.setWindowTitle(g["name"]); s.setFixedWidth(680); s.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        l = QVBoxLayout(s); l.setContentsMargins(0, 0, 0, 20); l.setSpacing(0)
        s.banner = QLabel(); s.banner.setFixedSize(680, 250)
        s.set_banner(make_icon(g).pixmap(CW, CH)); l.addWidget(s.banner)
        b = QVBoxLayout(); b.setContentsMargins(26, 16, 26, 0); b.setSpacing(10); l.addLayout(b)
        t = QLabel(g["name"]); t.setWordWrap(True); t.setStyleSheet("font-size:26px;font-weight:800;color:white")
        pl = ST["plays"].get(key(g), {}); sec = pl.get("secs", 0)
        last = time.strftime("%b %d, %Y", time.localtime(pl["last"])) if pl.get("last") else "never"
        m = QLabel(f"{BADGE.get(g['source'], '')}   •   Played: {fmt_time(sec) if sec >= 60 else '—'}   •   Last launched: {last}"
                   + ("   •   MULTIPLAYER" if is_mp(g) else ""))
        m.setStyleSheet("color:#a98bd6;font-size:12px")
        s.desc = QLabel("Loading description…"); s.desc.setWordWrap(True); s.desc.setStyleSheet("color:#d9c9f0;font-size:13px")
        s.notes = QTextEdit(); s.notes.setPlaceholderText("Your notes about this game…"); s.notes.setFixedHeight(80)
        s.notes.setPlainText(ST["notes"].get(key(g), ""))
        s.news = QLabel(); s.news.setWordWrap(True); s.news.setOpenExternalLinks(True); s.news.setStyleSheet("color:#a98bd6;font-size:12px")
        s.ach = QLabel(""); s.ach.setStyleSheet("color:#ffd86b;font-size:13px;font-weight:600")
        s.shots_sa = QScrollArea(); s.shots_sa.setFixedHeight(96); s.shots_sa.setFrameShape(QFrame.Shape.NoFrame); s.shots_sa.setWidgetResizable(True)
        sw_ = QWidget(); sl_ = QHBoxLayout(sw_); sl_.setContentsMargins(0, 0, 0, 0); sl_.setSpacing(8); s.shots_sa.setWidget(sw_)
        sh = shots(g)
        for f in sh[:12]:
            bt = QPushButton(); bt.setFixedSize(132, 76); bt.setCursor(Qt.CursorShape.PointingHandCursor); pm = thumb(f, 128, 72)
            if not pm.isNull(): bt.setIcon(QIcon(pm)); bt.setIconSize(QSize(128, 72))
            else: bt.setText("▶ clip")
            bt.setStyleSheet("QPushButton{border:1px solid rgba(255,255,255,.2);border-radius:8px;background:rgba(0,0,0,.35);color:white}")
            bt.clicked.connect(lambda _, f=f: os.startfile(str(f))); sl_.addWidget(bt)
        sl_.addStretch()
        for w in (t, m, s.ach, s.desc, s.news) + ((s.shots_sa,) if sh else ()) + (s.notes,):
            b.addWidget(w)
        row = QHBoxLayout(); b.addLayout(row)
        def btn(text, fn, obj="ghost"):
            x = QPushButton(text); x.setObjectName(obj); x.clicked.connect(lambda _: fn()); row.addWidget(x); return x
        btn("▶  Play", lambda: (win.launch(g), s.accept()), "primary")
        if is_mp(g):
            btn("👥  Parsec", lambda: (win.parsec(g), s.accept()))
        fb = btn("", lambda: None)
        def fav():
            win.toggle_fav(g); fb.setText("☆  Unfavorite" if key(g) in ST["favorites"] else "★  Favorite")
        fb.setText("☆  Unfavorite" if key(g) in ST["favorites"] else "★  Favorite"); fb.clicked.disconnect(); fb.clicked.connect(lambda _: fav())
        row.addStretch(); btn("Close", s.accept)
        s.loaded.connect(s.on_loaded); s.finished.connect(s.save); bus.art.connect(s.fill_extra); extra_info(g); s.fill_extra(key(g))
        threading.Thread(target=s.fetch, daemon=True).start()

    def set_banner(s, pm):
        pm = pm.scaled(680, 250, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
        s.banner.setPixmap(pm.copy((pm.width() - 680) // 2, (pm.height() - 250) // 2, 680, 250))

    def fetch(s):
        g = s.g; img = ""; txt = "No description found on Steam."; news = ""
        try:
            aid = g["id"] if g["source"] == "steam" else steam_search(g["name"])
            if aid:
                f = CACHE / f"hdr_{aid}.jpg"
                for fn in (("library_hero.jpg", "header.jpg") if not f.exists() else ()):
                    try:
                        urllib.request.urlretrieve(f"https://cdn.cloudflare.steamstatic.com/steam/apps/{aid}/{fn}", f); break
                    except Exception:
                        continue
                img = str(f) if f.exists() else ""
                d = json.loads(urllib.request.urlopen(
                    f"https://store.steampowered.com/api/appdetails?appids={aid}&filters=basic", timeout=10).read())[str(aid)]
                if d.get("success"):
                    txt = re.sub(r"<[^>]+>", "", d["data"].get("short_description", "")) or txt
            if aid:
                try:
                    nj = json.loads(urllib.request.urlopen(
                        f"https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/?appid={aid}&count=3&maxlength=0", timeout=10).read())
                    news = "<b>LATEST NEWS</b><br>" + "<br>".join(
                        f"• <a style='color:#c9a0ff' href='{n['url']}'>{n['title'][:70]}</a>" for n in nj["appnews"]["newsitems"])
                except Exception:
                    pass
            s.loaded.emit(img, txt, news)
        except Exception:
            pass

    def fill_extra(s, k):
        if k != key(s.g): return
        a = extra_info(s.g).get("ach")
        if a: s.ach.setText(f"🏆  Achievements: {a[0]} / {a[1]}  ({int(100 * a[0] / max(a[1], 1))}%)")

    def on_loaded(s, img, txt, news):
        if img:
            pm = QPixmap(img)
            if not pm.isNull():
                s.set_banner(pm)
        s.desc.setText(txt); s.news.setText(news)

    def save(s, *_):
        ST["notes"][key(s.g)] = s.notes.toPlainText(); save_settings()

# ---------------------------------------------------------------- controllers
def kind_of(n):
    n = n.lower()
    if any(k in n for k in ("dualsense", "dualshock", "ps5", "ps4", "playstation", "wireless controller")): return "ps"
    if any(k in n for k in ("xbox", "xinput")): return "xbox"
    if any(k in n for k in ("switch", "nintendo", "pro controller")): return "switch"
    return "generic"

class Controllers:
    """Any controller SDL knows (PlayStation, Xbox, Switch Pro, generic). Falls back to XInput."""
    def __init__(s):
        s.pads = []; s.prev = set(); s.sig = None; s.ok = False; s.xi = None
        had = "SDL_VIDEODRIVER" in os.environ
        try:
            os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"; os.environ["SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS"] = "1"
            os.environ["SDL_VIDEODRIVER"] = "dummy"
            import pygame
            from pygame._sdl2 import controller as C
            pygame.display.init(); pygame.joystick.init(); C.init()
            s.pg, s.C = pygame, C
            s.map = {"a": pygame.CONTROLLER_BUTTON_A, "b": pygame.CONTROLLER_BUTTON_B, "x": pygame.CONTROLLER_BUTTON_X,
                     "y": pygame.CONTROLLER_BUTTON_Y, "back": pygame.CONTROLLER_BUTTON_BACK, "start": pygame.CONTROLLER_BUTTON_START,
                     "lb": pygame.CONTROLLER_BUTTON_LEFTSHOULDER, "rb": pygame.CONTROLLER_BUTTON_RIGHTSHOULDER,
                     "up": pygame.CONTROLLER_BUTTON_DPAD_UP, "down": pygame.CONTROLLER_BUTTON_DPAD_DOWN,
                     "left": pygame.CONTROLLER_BUTTON_DPAD_LEFT, "right": pygame.CONTROLLER_BUTTON_DPAD_RIGHT}
            s.ok = True
        except Exception:
            s.xi = Pad()
        finally:
            if not had:
                os.environ.pop("SDL_VIDEODRIVER", None)

    def rumble(s, low=.5, high=.5, ms=250):
        if not ST["rumble"]: return
        for pd in s.pads:
            try: pd["c"].rumble(low, high, ms)
            except Exception: pass

    def poll(s):
        """-> (newly pressed names, dx, dy, 'connect'/'disconnect'/None)"""
        ev = None; down = set()
        try:
            if s.ok:
                s.pg.event.clear()
                ids = tuple(i for i in range(s.C.get_count()) if s.C.is_controller(i))
                if ids != s.sig:
                    s.sig = ids; old = len(s.pads); s.pads = []
                    for i in ids:
                        c = s.C.Controller(i); nm = getattr(c, "name", None) or s.C.name_forindex(i) or "Controller"
                        s.pads.append(dict(name=nm, kind=kind_of(nm), c=c))
                    ev = "connect" if len(s.pads) > old else ("disconnect" if len(s.pads) < old else None)
                for pd in s.pads:
                    c = pd["c"]
                    for nm, bt in s.map.items():
                        if c.get_button(bt): down.add(nm)
                    lx = c.get_axis(s.pg.CONTROLLER_AXIS_LEFTX); ly = c.get_axis(s.pg.CONTROLLER_AXIS_LEFTY)
                    if lx > 16000: down.add("right")
                    if lx < -16000: down.add("left")
                    if ly > 16000: down.add("down")
                    if ly < -16000: down.add("up")
            elif s.xi:
                r = s.xi.read()
                if r:
                    b = r[0]
                    for nm, m_ in (("a", 0x1000), ("b", 0x2000), ("x", 0x4000), ("y", 0x8000), ("lb", 0x100), ("rb", 0x200), ("start", 0x10), ("back", 0x20)):
                        if b & m_: down.add(nm)
                    if r[1] > 0: down.add("right")
                    if r[1] < 0: down.add("left")
                    if r[2] > 0: down.add("down")
                    if r[2] < 0: down.add("up")
                    if not s.pads: s.pads = [dict(name="Xbox Controller", kind="xbox")]; ev = "connect"
                elif s.pads:
                    s.pads = []; ev = "disconnect"
        except Exception:
            pass
        dx = ("right" in down) - ("left" in down); dy = ("down" in down) - ("up" in down)
        new = down - s.prev; s.prev = down
        return new, dx, dy, ev

def glyph_style(win):
    g = ST["glyphs"]
    if g == "PlayStation": return "ps"
    if g == "Xbox": return "xbox"
    k = win.ctl.pads[0]["kind"] if win.ctl.pads else "ps"
    return "xbox" if k in ("xbox", "switch") else "ps"

def draw_glyph(p, name, x, cy, st, r=15, dry=False):
    """Draws a controller button prompt with its left edge at x; returns its width."""
    ps = st == "ps"
    if name in ("a", "b", "x", "y"):
        if not dry:
            cx = x + r; p.save()
            if ps:
                sym = {"a": "✕", "b": "○", "x": "□", "y": "△"}[name]; col = {"a": "#7da7ff", "b": "#ff6b6b", "x": "#ff8de0", "y": "#5ee0a0"}[name]
                p.setPen(QPen(QColor(255, 255, 255, 210), 1.6)); p.setBrush(QColor(255, 255, 255, 20)); p.drawEllipse(QPointF(cx, cy), r, r)
                p.setFont(QFont("Segoe UI Symbol", int(r * .85), QFont.Weight.Bold)); p.setPen(QColor(col))
                p.drawText(QRectF(cx - r, cy - r, 2 * r, 2 * r), Qt.AlignmentFlag.AlignCenter, sym)
            else:
                col = {"a": "#43c463", "b": "#e5483f", "x": "#3b8cff", "y": "#f5c542"}[name]
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(col)); p.drawEllipse(QPointF(cx, cy), r, r)
                p.setFont(QFont("Segoe UI", int(r * .8), QFont.Weight.Bold)); p.setPen(QColor("white"))
                p.drawText(QRectF(cx - r, cy - r, 2 * r, 2 * r), Qt.AlignmentFlag.AlignCenter, name.upper())
            p.restore()
        return 2 * r
    lab = {"lb": "L1" if ps else "LB", "rb": "R1" if ps else "RB", "start": "OPTIONS" if ps else "MENU", "back": "CREATE" if ps else "VIEW", "dup": "↑"}[name]
    f = QFont("Segoe UI", int(r * .62), QFont.Weight.Bold); w = QFontMetrics(f).horizontalAdvance(lab) + 18
    if not dry:
        p.save(); p.setFont(f); p.setPen(QPen(QColor(255, 255, 255, 210), 1.5)); p.setBrush(QColor(255, 255, 255, 22))
        rc = QRectF(x, cy - r * .72, w, r * 1.44); p.drawRoundedRect(rc, r * .72, r * .72)
        p.setPen(QColor("white")); p.drawText(rc, Qt.AlignmentFlag.AlignCenter, lab); p.restore()
    return w

class Toast(QWidget):
    def __init__(s, parent):
        super().__init__(parent); s.t = s.sub = ""; s.v = 0.0; s.gen = 0
        s.setFixedSize(470, 72); s.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents); s.hide()
        s.anim = QVariantAnimation(s); s.anim.setDuration(380); s.anim.setEasingCurve(QEasingCurve.Type.OutCubic); s.anim.valueChanged.connect(s._pos)
        s.hold = QTimer(s); s.hold.setSingleShot(True); s.hold.timeout.connect(s.out)
    def show_msg(s, title, sub=""):
        s.t, s.sub = title, sub; s.gen += 1; s.raise_(); s._pos(s.v if s.isVisible() else 0.0); s.show()
        s.anim.stop(); s.anim.setStartValue(float(s.v)); s.anim.setEndValue(1.0); s.anim.start(); s.hold.start(3800)
    def _pos(s, v):
        s.v = v; pw = s.parentWidget().width()
        s.move((pw - s.width()) // 2, int(-s.height() + v * (s.height() + 36))); s.update()
    def out(s):
        g = s.gen; s.anim.stop(); s.anim.setStartValue(float(s.v)); s.anim.setEndValue(0.0); s.anim.start()
        QTimer.singleShot(420, lambda: s.hide() if s.gen == g else None)
    def paintEvent(s, e):
        p = QPainter(s); p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        r = QRectF(s.rect()).adjusted(2, 2, -2, -2)
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(0, 0, 0, 70)); p.drawRoundedRect(r.translated(0, 3), 36, 36)
        g = QLinearGradient(0, 0, s.width(), 0); g.setColorAt(0, QColor(22, 30, 58, 245)); g.setColorAt(1, QColor(10, 14, 32, 245))
        p.setBrush(g); p.setPen(QPen(QColor(255, 255, 255, 70), 1.2)); p.drawRoundedRect(r, 34, 34)
        p.setBrush(QColor(255, 255, 255, 235)); p.setPen(Qt.PenStyle.NoPen); p.drawEllipse(QPointF(44, 36), 22, 22)
        p.setFont(QFont("Segoe UI Emoji", 15)); p.setPen(QColor("#0b1230")); p.drawText(QRectF(22, 14, 44, 44), Qt.AlignmentFlag.AlignCenter, "🎮")
        p.setFont(QFont("Segoe UI", 13, QFont.Weight.Bold)); p.setPen(QColor("white")); p.drawText(QRectF(82, 10, 370, 28), Qt.AlignmentFlag.AlignVCenter, s.t)
        p.setFont(QFont("Segoe UI", 10)); p.setPen(QColor(190, 205, 240)); p.drawText(QRectF(82, 38, 370, 24), Qt.AlignmentFlag.AlignVCenter, s.sub)

# ---------------------------------------------------------------- console (PS5-style) mode
def draw_hints(p, W, yy, hints, st, cx=None):
    hf = QFont("Segoe UI", 11); fm = QFontMetrics(hf); tot = 0
    for gl, tx in hints:
        tot += sum(draw_glyph(p, g_, 0, 0, st, 12, True) + 6 for g_ in gl) + fm.horizontalAdvance(tx) + 36
    x = (cx if cx is not None else W / 2) - tot / 2
    for gl, tx in hints:
        for g_ in gl: x += draw_glyph(p, g_, x, yy, st, 12) + 6
        p.setFont(hf); p.setPen(QColor(235, 240, 255)); p.drawText(QPointF(x + 2, yy + 5), tx); x += fm.horizontalAdvance(tx) + 36

class OSK:
    """Controller-friendly on-screen keyboard."""
    ROWS = ["1234567890-=", "qwertyuiop[]", "asdfghjkl;'", "zxcvbnm,./"]
    SPECIAL = ["SHIFT", "SPACE", "BACK", "DONE", "CANCEL"]
    LAB = {"SHIFT": "⇧ Shift", "SPACE": "Space", "BACK": "⌫", "DONE": "✓ Done", "CANCEL": "✕ Cancel"}
    def __init__(s):
        s.active = False; s.text = s.title = ""; s.cb = None; s.r = 1; s.c = 0; s.shift = False
    def open(s, title, text, cb):
        s.title, s.text, s.cb, s.active, s.r, s.c, s.shift = title, text, cb, True, 1, 0, False
    def rows(s):
        return s.ROWS + [s.SPECIAL]
    def act(s, a):
        rows = s.rows()
        if a == "left": s.c = (s.c - 1) % len(rows[s.r])
        elif a == "right": s.c = (s.c + 1) % len(rows[s.r])
        elif a == "up": s.r = max(0, s.r - 1); s.c = min(s.c, len(rows[s.r]) - 1)
        elif a == "down": s.r = min(4, s.r + 1); s.c = min(s.c, len(rows[s.r]) - 1)
        elif a == "a": s.press(rows[s.r][s.c])
        elif a == "b": s.text = s.text[:-1]
        elif a == "x": s.text += " "
        elif a == "y": s.shift = not s.shift
        elif a == "start": s.done(True)
        elif a == "back": s.done(False)
    def press(s, k):
        if k == "SHIFT": s.shift = not s.shift
        elif k == "SPACE": s.text += " "
        elif k == "BACK": s.text = s.text[:-1]
        elif k == "DONE": s.done(True)
        elif k == "CANCEL": s.done(False)
        else: s.text += k.upper() if s.shift else k; s.shift = False
    def done(s, ok):
        s.active = False; cb = s.cb; s.cb = None
        if ok and cb: cb(s.text)
    def key(s, e):
        k = e.key()
        if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter): s.done(True)
        elif k == Qt.Key.Key_Escape: s.done(False)
        elif k == Qt.Key.Key_Backspace: s.text = s.text[:-1]
        elif e.text() and e.text().isprintable(): s.text += e.text()
    def paint(s, p, W, H, st):
        p.fillRect(QRectF(0, 0, W, H), QColor(2, 5, 16, 205))
        pw = min(W - 120, 1000); x0 = (W - pw) / 2; y0 = H * .16; ph = H * .68
        p.setPen(QPen(QColor(255, 255, 255, 60), 1)); p.setBrush(QColor(8, 14, 36, 248)); p.drawRoundedRect(QRectF(x0, y0, pw, ph), 26, 26)
        p.setPen(QColor(200, 214, 245)); p.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold)); p.drawText(QRectF(x0 + 28, y0 + 14, pw, 26), Qt.AlignmentFlag.AlignVCenter, s.title.upper())
        fld = QRectF(x0 + 28, y0 + 46, pw - 56, 54); p.setBrush(QColor(255, 255, 255, 22)); p.setPen(QPen(QColor(255, 255, 255, 90), 1.2)); p.drawRoundedRect(fld, 14, 14)
        p.setPen(QColor("white")); p.setFont(QFont("Segoe UI", 16))
        p.drawText(fld.adjusted(16, 0, -16, 0), Qt.AlignmentFlag.AlignVCenter, s.text[-58:] + ("▏" if int(time.time() * 2) % 2 == 0 else ""))
        kh = (ph - 190) / 5
        for r_, row in enumerate(s.rows()):
            kw = (pw - 56) / (12 if r_ < 4 else 5); sx = x0 + 28 + ((12 - len(row)) * kw / 2 if r_ < 4 else 0)
            for c_, k in enumerate(row):
                rc = QRectF(sx + c_ * kw + 3, y0 + 116 + r_ * kh, kw - 6, kh - 8); sel = (r_, c_) == (s.r, s.c)
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(255, 255, 255, 240) if sel else QColor(255, 255, 255, 28)); p.drawRoundedRect(rc, 12, 12)
                p.setFont(QFont("Segoe UI", 14, QFont.Weight.DemiBold)); p.setPen(QColor("#0b1230") if sel else QColor("white"))
                p.drawText(rc, Qt.AlignmentFlag.AlignCenter, s.LAB.get(k, k.upper() if s.shift else k))
        draw_hints(p, W, y0 + ph - 26, [(("a",), "Type"), (("b",), "Delete"), (("x",), "Space"), (("y",), "Shift"), (("start",), "Done"), (("back",), "Cancel")], st)

class ConsoleView(QWidget):
    BASE = [("Games", "all"), ("Favorites", "fav"), ("Recent", "recent"), ("Multiplayer", "multi")]
    LOGICAL = [("a", "Confirm"), ("b", "Back"), ("x", "Favorite"), ("y", "Details / Notes"), ("lb", "Previous tab"), ("rb", "Next tab"), ("start", "Options"), ("back", "Desktop")]
    def __init__(s, win):
        super().__init__(win.bg); s.win = win; s.tab = 0; s.idx = 0; s.off = 0.0; s.items = []; s.page = None; s.df = 0; s.ds = 0; s.si = 0
        s.query = ""; s.remap = None; s.osk = OSK(); s.tabs = list(s.BASE)
        s.bgpm = s.bgold = None; s.fade = 1.0; s.launching = 0.0; s.lname = ""; s.pms = {}; s.hits = []; s.av = None
        s.setFocusPolicy(Qt.FocusPolicy.StrongFocus); s.setMouseTracking(True); s.hide()
        s.timer = QTimer(s); s.timer.timeout.connect(s.tick)
    def enter(s):
        s.setGeometry(s.parentWidget().rect()); s.reload(); s.show(); s.raise_(); s.setFocus(); s.timer.start(33 if ST["potato"] else 16)
    def leave(s):
        s.timer.stop(); s.hide()
    def match(s, g, k):
        k_ = key(g)
        if k.startswith("col:"): return k_ in ST["collections"].get(k[4:], [])
        return {"all": True, "fav": k_ in ST["favorites"], "recent": bool(ST["plays"].get(k_, {}).get("last")), "multi": is_mp(g)}[k]
    def reload(s):
        s.pms = {}; s.tabs = s.BASE + [(n, "col:" + n) for n in ST["pinned"] if n in ST["collections"]] + [("Settings", "settings")]
        s.tab = min(s.tab, len(s.tabs) - 1); k = s.tabs[s.tab][1]; q = s.query.lower()
        s.items = [] if k == "settings" else [g for g in sort_games(s.win.games, ST["sort"], k) if s.match(g, k) and q in g["name"].lower()]
        s.idx = min(s.idx, max(0, len(s.items) - 1)); s.off = float(s.idx); s.pick()
    def cur(s):
        return s.items[s.idx] if s.items else None
    def pick(s):
        g = s.page or s.cur()
        if g: s.bgold = s.bgpm; s.bgpm = art_pixmap(g); s.fade = 0.0
    def on_art(s, k):
        g = s.page or s.cur()
        if g and key(g) == k and s.isVisible(): s.bgpm = art_pixmap(g); s.fade = 1.0; s.bgold = None
    def tile(s, g):
        k = key(g)
        if k not in s.pms:
            pm = cover_big(g).scaled(280, 420, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
            s.pms[k] = pm.copy((pm.width() - 280) // 2, (pm.height() - 420) // 2, 280, 420)
        return s.pms[k]
    def start(s, g):
        s.launching = 1.0; s.lname = g["name"]; s.win.launch(g)

    # ----- settings tab (controller friendly)
    def menu_items(s):
        w = s.win; onoff = lambda v: "On" if v else "Off"
        def tog(k): return lambda d: w.set_opt(k, not ST[k])
        def cyc(k, opts, extra=None):
            def f(d):
                ST[k] = opts[(opts.index(ST[k]) + (d or 1)) % len(opts)]; save_settings(); play("tick.wav")
                if extra: extra()
            return f
        def prof(d):
            n = profiles(); w.set_profile(n[(n.index(ST["profile"]) + (d or 1)) % len(n)])
        def tlink(d):
            w.friends.toggle()
            w.toast.show_msg("Phone Link is on" if link.running else "Phone Link is off", f"Code {link.code} — open Friends on the desktop to see the QR" if link.running else "Friends can't join")
        def start_remap(d): s.remap = {"i": 0}
        def reset(d): ST["remap"] = {}; save_settings(); w.toast.show_msg("Button mapping reset", "Back to the default layout")
        return [("Vibration", onoff(ST["rumble"]), lambda d: (ST.__setitem__("rumble", not ST["rumble"]), save_settings(), w.ctl.rumble(.5, .5, 200))),
                ("Sound effects", onoff(ST["sounds"]), tog("sounds")), ("Sound pack", ST["sound_pack"], cyc("sound_pack", list(PACKS))),
                ("Button prompts", ST["glyphs"], cyc("glyphs", ["Auto", "PlayStation", "Xbox"])),
                ("Fullscreen in Controller Mode", onoff(ST["console_fs"]), tog("console_fs")), ("Potato mode", onoff(ST["potato"]), tog("potato")),
                ("Profile", ST["profile"], prof), ("Remap buttons", "Press ✕ to start", start_remap), ("Reset button mapping", "", reset),
                ("Phone Link", onoff(link.running), tlink), ("Exit Controller Mode", "", lambda d: w.exit_console(True))]
    def capture(s, new):
        for n in BTN8:
            if n in new:
                set_map(s.LOGICAL[s.remap["i"]][0], n); s.remap["i"] += 1; play("select.wav")
                if s.remap["i"] >= len(s.LOGICAL):
                    s.remap = None; s.win.toast.show_msg("Buttons remapped", "Your layout is saved")
                return

    # ----- input
    def act(s, a):
        if s.osk.active: s.osk.act(a); return
        if s.remap: return
        if s.page is not None: s.act_detail(a); return
        n = len(s.items); k = s.tabs[s.tab][1]
        if a in ("lb", "rb"):
            s.tab = (s.tab + (1 if a == "rb" else -1)) % len(s.tabs); s.idx = 0; s.reload(); play("tick.wav"); return
        if a == "back": s.win.exit_console(True); return
        if k == "settings":
            it = s.menu_items(); m = len(it)
            if a == "up": s.si = (s.si - 1) % m
            elif a == "down": s.si = (s.si + 1) % m
            elif a in ("left", "right", "a"): it[s.si][2](-1 if a == "left" else 1); play("tick.wav")
            return
        if a in ("left", "right") and n:
            ni = max(0, min(n - 1, s.idx + (1 if a == "right" else -1)))
            if ni != s.idx: s.idx = ni; s.pick(); play("tick.wav")
        elif a == "a" and n: s.start(s.cur())
        elif a == "x" and n: s.win.toggle_fav(s.cur()); play("select.wav")
        elif a == "y" and n: s.page = s.cur(); s.df = 0; s.ds = 0; extra_info(s.page); s.pick(); play("select.wav")
        elif a == "up": s.osk.open("Search games", s.query, s.set_query)
        elif a == "b" and s.query: s.set_query("")
        elif a == "start":
            nx = SORTS[(SORTS.index(ST["sort"]) + 1) % len(SORTS)] if ST["sort"] in SORTS else SORTS[0]
            ST["sort"] = nx; save_settings(); s.win.sort.blockSignals(True); s.win.sort.setCurrentText(nx); s.win.sort.blockSignals(False); s.reload()
    def set_query(s, t):
        s.query = t.strip(); s.idx = 0; s.reload()
    def act_detail(s, a):
        g = s.page; sh = shots(g)
        if a == "b": s.page = None; s.pick(); play("back.wav")
        elif a == "up": s.df = 0
        elif a == "down" and sh: s.df = 1
        elif a in ("left", "right") and s.df == 1: s.ds = max(0, min(len(sh) - 1, s.ds + (1 if a == "right" else -1))); play("tick.wav")
        elif a == "a":
            if s.df == 1 and sh: os.startfile(str(sh[s.ds]))
            else: s.page = None; s.start(g)
        elif a == "x": s.win.toggle_fav(g); play("select.wav")
        elif a == "y": s.osk.open("Notes — " + g["name"], ST["notes"].get(key(g), ""), lambda t: (ST["notes"].__setitem__(key(g), t), save_settings()))
        elif a == "start":
            def setargs(t):
                ST["launch"].setdefault(key(g), {})["args"] = t.strip(); save_settings(); s.win.toast.show_msg("Launch options saved", t.strip() or "No arguments")
            s.osk.open("Launch arguments — " + g["name"], ST["launch"].get(key(g), {}).get("args", ""), setargs)
    def tick(s):
        s.off += (s.idx - s.off) * .22
        if abs(s.idx - s.off) < .002: s.off = float(s.idx)
        s.fade = min(1.0, s.fade + .06); s.launching = max(0.0, s.launching - .006); s.update()
    def keyPressEvent(s, e):
        if s.osk.active: s.osk.key(e); return
        if e.key() == Qt.Key.Key_Escape:
            if s.remap: s.remap = None
            elif s.page is not None: s.act("b")
            else: s.act("back")
            return
        m = {Qt.Key.Key_Left: "left", Qt.Key.Key_Right: "right", Qt.Key.Key_Up: "up", Qt.Key.Key_Down: "down", Qt.Key.Key_Return: "a",
             Qt.Key.Key_Enter: "a", Qt.Key.Key_F: "x", Qt.Key.Key_I: "y", Qt.Key.Key_Q: "lb", Qt.Key.Key_E: "rb", Qt.Key.Key_S: "start", Qt.Key.Key_Backspace: "b"}
        if e.key() in m: s.act(m[e.key()])
    def wheelEvent(s, e):
        if s.page is None and not s.osk.active: s.act("right" if e.angleDelta().y() < 0 else "left")
    def mousePressEvent(s, e):
        if s.page is not None or s.osk.active or s.remap: return
        for kind, r, i in s.hits:
            if r.contains(e.position()):
                if kind == "tab": s.tab = i; s.idx = 0; s.reload()
                elif i == s.idx: s.act("a")
                else: s.idx = i; s.pick(); play("tick.wav")
                return

    # ----- painting
    def paintEvent(s, e):
        p = QPainter(s); p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        W, H = s.width(), s.height(); st = glyph_style(s.win); s.hits = []; pot = ST["potato"]
        bg = QLinearGradient(0, 0, W, H); bg.setColorAt(0, QColor("#040716")); bg.setColorAt(1, QColor("#0b1d52")); p.fillRect(s.rect(), bg)
        for pm, a in ((s.bgold, .55 * (1 - s.fade)), (s.bgpm, .55 * s.fade)):
            if pm and not pm.isNull() and a > 0:
                sc = fit_cover(pm, W, H); p.setOpacity(a); p.drawPixmap(-(sc.width() - W) // 2, -(sc.height() - H) // 2, sc)
        p.setOpacity(1.0)
        g = QLinearGradient(0, 0, 0, H)
        g.setColorAt(0, QColor(2, 5, 16, 175)); g.setColorAt(.35, QColor(2, 5, 16, 55)); g.setColorAt(.7, QColor(2, 5, 16, 150)); g.setColorAt(1, QColor(2, 5, 16, 235))
        p.fillRect(s.rect(), g)
        x = 60; x += draw_glyph(p, "lb", x, 58, st, 14) + 22; tf = QFont("Segoe UI Semibold", 15); fm = QFontMetrics(tf)
        for i, (nm, _) in enumerate(s.tabs):
            w = fm.horizontalAdvance(nm); act = i == s.tab; p.setFont(tf); p.setPen(QColor(255, 255, 255, 255 if act else 130)); p.drawText(QPointF(x, 64), nm)
            if act: p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor("white")); p.drawRoundedRect(QRectF(x, 74, w, 4), 2, 2)
            s.hits.append(("tab", QRectF(x, 40, w, 44), i)); x += w + 34
        draw_glyph(p, "rb", x - 10, 58, st, 14)
        p.setFont(QFont("Segoe UI", 15)); p.setPen(QColor("white"))
        p.drawText(QRectF(W - 330, 36, 190, 44), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, time.strftime("%H:%M"))
        p.setFont(QFont("Segoe UI Emoji", 13)); p.setPen(QColor(255, 255, 255, 200))
        p.drawText(QRectF(W - 400, 36, 60, 44), Qt.AlignmentFlag.AlignCenter, "🎮" + (str(len(s.win.ctl.pads)) if len(s.win.ctl.pads) > 1 else ""))
        if s.av is None: s.av = circ(h_pixmap(80), 44)
        p.drawPixmap(W - 100, 36, s.av)
        if s.query:
            p.setFont(QFont("Segoe UI", 12)); p.setPen(QColor(205, 218, 245)); p.drawText(QRectF(W - 640, 36, 220, 44), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "🔍 " + s.query)
        k = s.tabs[s.tab][1]
        if s.page is not None: s.draw_detail(p, W, H, st)
        elif k == "settings": s.draw_settings(p, W, H, st)
        else: s.draw_tiles(p, W, H, st, pot)
        if s.osk.active: s.osk.paint(p, W, H, st)
        if s.remap:
            p.fillRect(s.rect(), QColor(3, 6, 18, 225)); lg, nm = s.LOGICAL[s.remap["i"]]
            p.setPen(QColor("white")); p.setFont(QFont("Segoe UI", 26, QFont.Weight.Bold))
            p.drawText(QRectF(0, H / 2 - 70, W, 60), Qt.AlignmentFlag.AlignCenter, f"Press the button for:  {nm}")
            p.setFont(QFont("Segoe UI", 13)); p.setPen(QColor(190, 205, 240)); p.drawText(QRectF(0, H / 2, W, 40), Qt.AlignmentFlag.AlignCenter, f"{s.remap['i'] + 1} of {len(s.LOGICAL)}   •   Esc cancels")
        if s.launching > 0:
            a = min(1.0, s.launching * 4); p.fillRect(s.rect(), QColor(3, 6, 18, int(220 * a))); p.setOpacity(a)
            p.setFont(QFont("Segoe UI", 24, QFont.Weight.Bold)); p.setPen(QColor("white"))
            p.drawText(QRectF(0, H / 2 - 20, W, 50), Qt.AlignmentFlag.AlignCenter, f"Starting {s.lname}")
            ang = -time.time() * 360; p.setPen(QPen(QColor("white"), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)); p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawArc(QRectF(W / 2 - 24, H / 2 + 50, 48, 48), int(ang * 16), 110 * 16)

    def draw_tiles(s, p, W, H, st, pot):
        n = len(s.items)
        if not n:
            p.setFont(QFont("Segoe UI", 20)); p.setPen(QColor(255, 255, 255, 180))
            p.drawText(s.rect(), Qt.AlignmentFlag.AlignCenter, "Nothing here yet" + (" — no games match your search" if s.query else " — add games on the desktop layout"))
        else:
            TW, TH, GAP, x0 = 190, 285, 26, 110; cy = H * .46; extra = TW * .30; sel = None
            for i in range(max(0, int(s.off) - 3), min(n, int(s.off) + 14)):
                d = i - s.off; k = max(0.0, 1 - abs(d)); sc = 1 + .30 * k; w, h = TW * sc, TH * sc
                xl = x0 + d * (TW + GAP) + extra * max(0.0, min(1.0, d)); rect = QRectF(xl, cy - h / 2, w, h)
                if xl > W or xl + w < 0: continue
                path = QPainterPath(); path.addRoundedRect(rect, 20, 20); gm = s.items[i]
                if not pot: p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(0, 0, 0, 110)); p.drawRoundedRect(rect.translated(0, 10), 20, 20)
                p.save(); p.setClipPath(path); p.drawPixmap(rect.toRect(), s.tile(gm))
                if k < 1: p.fillRect(rect, QColor(0, 0, 0, int(115 * (1 - k))))
                p.restore()
                if k > .4:
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    if not pot:
                        for ww, a in ((14, 22), (8, 45)): p.setPen(QPen(QColor(150, 190, 255, int(a * k)), ww)); p.drawRoundedRect(rect.adjusted(-2, -2, 2, 2), 22, 22)
                    p.setPen(QPen(QColor(255, 255, 255, int(255 * k)), 4)); p.drawRoundedRect(rect.adjusted(-3, -3, 3, 3), 22, 22)
                s.hits.append(("tile", rect, i))
                if i == s.idx: sel = rect
            g_ = s.cur()
            if sel is not None and g_:
                pl = ST["plays"].get(key(g_), {}); sec = pl.get("secs", 0); y = sel.bottom() + 40
                p.setFont(QFont("Segoe UI", 28, QFont.Weight.Bold)); p.setPen(QColor("white"))
                p.drawText(QRectF(sel.left(), y - 34, W - sel.left() - 60, 44), Qt.AlignmentFlag.AlignVCenter, g_["name"])
                p.setFont(QFont("Segoe UI", 12)); p.setPen(QColor(200, 214, 245))
                p.drawText(QRectF(sel.left(), y + 12, W - sel.left() - 60, 24), Qt.AlignmentFlag.AlignVCenter,
                           f"{BADGE.get(g_['source'], '')}   •   {fmt_time(sec) + ' played' if sec >= 60 else 'Not played yet'}" + ("   •   MULTIPLAYER" if is_mp(g_) else ""))
                pill = QRectF(sel.left(), y + 46, 170, 48); p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor("white")); p.drawRoundedRect(pill, 24, 24)
                draw_glyph(p, "a", pill.left() + 14, pill.center().y(), st, 14)
                p.setFont(QFont("Segoe UI", 14, QFont.Weight.Bold)); p.setPen(QColor("#0b1230")); p.drawText(QRectF(pill.left() + 50, pill.top(), 110, 48), Qt.AlignmentFlag.AlignVCenter, "Play")
        draw_hints(p, W, H - 46, [(("a",), "Play"), (("x",), "Favorite"), (("y",), "Details"), (("dup",), "Search"), (("lb", "rb"), "Tabs"), (("start",), "Sort"), (("back",), "Desktop")], st)

    def draw_settings(s, p, W, H, st):
        items = s.menu_items(); x = 110; w = min(W - 220, 780); y = 120; s.si = min(s.si, len(items) - 1)
        for i, (lab, val, _) in enumerate(items):
            r = QRectF(x, y + i * 58, w, 50); sel = i == s.si
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(255, 255, 255, 238) if sel else QColor(255, 255, 255, 24)); p.drawRoundedRect(r, 25, 25)
            p.setFont(QFont("Segoe UI", 14, QFont.Weight.DemiBold)); p.setPen(QColor("#0b1230") if sel else QColor("white"))
            p.drawText(QRectF(r.left() + 26, r.top(), w * .55, 50), Qt.AlignmentFlag.AlignVCenter, lab)
            p.setFont(QFont("Segoe UI", 13)); p.setPen(QColor("#33406b") if sel else QColor(200, 214, 245))
            p.drawText(QRectF(r.left() + w * .5, r.top(), w * .5 - 26, 50), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, ("◂ " + val + " ▸") if (sel and val and val != "Press ✕ to start") else val)
        draw_hints(p, W, H - 46, [(("a",), "Change"), (("lb", "rb"), "Tabs"), (("back",), "Desktop")], st)

    def draw_detail(s, p, W, H, st):
        g = s.page; ex = extra_info(g); a = art_info(g); pl = ST["plays"].get(key(g), {}); sec = pl.get("secs", 0); x = 110; cw = min(W * .46, 620)
        p.setPen(QColor("white")); p.setFont(QFont("Segoe UI", 38, QFont.Weight.ExtraBold)); p.drawText(QRectF(x, 112, cw + 120, 60), Qt.AlignmentFlag.AlignVCenter, g["name"])
        last = time.strftime("%b %d, %Y", time.localtime(pl["last"])) if pl.get("last") else "never"
        p.setFont(QFont("Segoe UI", 12)); p.setPen(QColor(200, 214, 245))
        p.drawText(QRectF(x, 176, cw + 120, 24), Qt.AlignmentFlag.AlignVCenter, f"{BADGE.get(g['source'], '')}   •   {fmt_time(sec) + ' played' if sec >= 60 else 'Not played yet'}   •   Last launched: {last}" + ("   •   MULTIPLAYER" if is_mp(g) else ""))
        y = 210
        if ex.get("ach"):
            d_, t_ = ex["ach"]; p.setPen(QColor("#ffd86b")); p.setFont(QFont("Segoe UI", 12, QFont.Weight.DemiBold)); p.drawText(QRectF(x, y, 280, 22), Qt.AlignmentFlag.AlignVCenter, f"🏆  {d_} / {t_} achievements")
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(255, 255, 255, 40)); p.drawRoundedRect(QRectF(x + 270, y + 6, 200, 10), 5, 5)
            p.setBrush(QColor("#ffd86b")); p.drawRoundedRect(QRectF(x + 270, y + 6, 200 * d_ / max(t_, 1), 10), 5, 5); y += 30
        p.setFont(QFont("Segoe UI", 12)); p.setPen(QColor(222, 230, 250))
        p.drawText(QRectF(x, y + 4, cw, 96), Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, a.get("desc") or "No description yet.")
        pill = QRectF(x, y + 112, 170, 48); foc = s.df == 0
        p.setPen(QPen(QColor(255, 255, 255, 255 if foc else 60), 3 if foc else 1)); p.setBrush(QColor("white") if foc else QColor(255, 255, 255, 40)); p.drawRoundedRect(pill, 24, 24)
        draw_glyph(p, "a", pill.left() + 14, pill.center().y(), st, 14); p.setFont(QFont("Segoe UI", 14, QFont.Weight.Bold)); p.setPen(QColor("#0b1230") if foc else QColor("white"))
        p.drawText(QRectF(pill.left() + 50, pill.top(), 110, 48), Qt.AlignmentFlag.AlignVCenter, "Play")
        rx = W * .60; rw = W - rx - 60; p.setPen(QColor(160, 190, 240)); p.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold)); p.drawText(QRectF(rx, 112, rw, 20), Qt.AlignmentFlag.AlignVCenter, "LATEST NEWS")
        p.setFont(QFont("Segoe UI", 12)); p.setPen(QColor("white"))
        for i, (tt, _) in enumerate(ex.get("news", [])[:3]):
            p.drawText(QRectF(rx, 138 + i * 44, rw, 40), Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, "• " + tt)
        if not ex.get("news"): p.setPen(QColor(170, 185, 220)); p.drawText(QRectF(rx, 138, rw, 24), Qt.AlignmentFlag.AlignVCenter, "No news yet")
        p.setPen(QColor(160, 190, 240)); p.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold)); p.drawText(QRectF(rx, 280, rw, 20), Qt.AlignmentFlag.AlignVCenter, "YOUR NOTES")
        p.setFont(QFont("Segoe UI", 12)); p.setPen(QColor(222, 230, 250))
        p.drawText(QRectF(rx, 306, rw, 110), Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, ST["notes"].get(key(g), "") or "Press Y to write a note.")
        sh = shots(g); sy = H * .62
        p.setPen(QColor(160, 190, 240)); p.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold)); p.drawText(QRectF(x, sy - 30, 400, 20), Qt.AlignmentFlag.AlignVCenter, "SCREENSHOTS & CLIPS")
        if not sh: p.setFont(QFont("Segoe UI", 12)); p.setPen(QColor(170, 185, 220)); p.drawText(QRectF(x, sy, 600, 40), Qt.AlignmentFlag.AlignVCenter, "No captures found for this game yet.")
        first = max(0, s.ds - 3)
        for j, f in enumerate(sh[first:first + 6]):
            i = first + j; rc = QRectF(x + j * 236, sy, 220, 124); path = QPainterPath(); path.addRoundedRect(rc, 12, 12); pm = thumb(f)
            p.save(); p.setClipPath(path)
            if pm.isNull():
                p.fillRect(rc, QColor(20, 30, 60)); p.setPen(QColor("white")); p.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold)); p.drawText(rc, Qt.AlignmentFlag.AlignCenter, "▶ clip")
            else: p.drawPixmap(rc.toRect(), pm)
            p.restore(); on = s.df == 1 and i == s.ds
            p.setBrush(Qt.BrushStyle.NoBrush); p.setPen(QPen(QColor(255, 255, 255, 255 if on else 50), 4 if on else 1)); p.drawRoundedRect(rc, 12, 12)
        draw_hints(p, W, H - 46, [(("a",), "Play / Open"), (("x",), "Favorite"), (("y",), "Notes"), (("start",), "Launch args"), (("b",), "Back")], st)

# ---------------------------------------------------------------- Home (hero) page
class HeroRow(QWidget):
    picked = pyqtSignal(object); played = pyqtSignal(object)
    def __init__(s, label, g):
        super().__init__(); s.label, s.g = label, g; s.sel = s.hv = False
        s.setFixedSize(290, 66); s.setCursor(Qt.CursorShape.PointingHandCursor)
        s.ic = circ(make_icon(g).pixmap(CW, CH), 46, 11)
    def set_sel(s, v):
        s.sel = v; s.update()
    def enterEvent(s, e):
        s.hv = True; s.update()
    def leaveEvent(s, e):
        s.hv = False; s.update()
    def mousePressEvent(s, e):
        s.picked.emit(s.g)
    def mouseDoubleClickEvent(s, e):
        s.played.emit(s.g)
    def paintEvent(s, e):
        p = QPainter(s); p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        r = QRectF(s.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        p.setBrush(QColor(12, 10, 24, 235 if (s.sel or s.hv) else 175)); p.setPen(QPen(QColor(255, 255, 255, 235 if s.sel else 45), 2 if s.sel else 1))
        p.drawRoundedRect(r, 16, 16); p.drawPixmap(10, 10, s.ic)
        f = QFont("Segoe UI", 7, QFont.Weight.Bold); f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.2); p.setFont(f)
        p.setPen(QColor(255, 255, 255, 230 if s.sel else 150)); p.drawText(QRectF(68, 10, 210, 16), Qt.AlignmentFlag.AlignVCenter, s.label.upper())
        p.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold)); p.setPen(QColor("white"))
        p.drawText(QRectF(68, 28, 212, 28), Qt.AlignmentFlag.AlignVCenter, QFontMetrics(p.font()).elidedText(s.g["name"], Qt.TextElideMode.ElideRight, 205))

class Strip(QWidget):
    def __init__(s, win):
        super().__init__(); s.win = win; s.items = []; s.setFixedWidth(60); s.setMouseTracking(True)
    def set_items(s, items):
        s.items = []
        for it in items:
            if it["kind"] == "game":
                pm = circ(make_icon(it["g"]).pixmap(CW, CH), 36); tip = it["g"]["name"]
            else:
                pm = circ(QPixmap(it["f"]["path"]), 36) if Path(it["f"]["path"]).exists() else circ(h_pixmap(72), 36)
                tip = it["f"]["name"] + (f" — playing {it['f']['game']}" if it["f"]["game"] else " — online")
            s.items.append(dict(it, pm=pm, tip=tip))
        s.update()
    def idx_at(s, y):
        i = int((y - 40) // 44); return i if 0 <= i < len(s.items) else -1
    def mousePressEvent(s, e):
        i = s.idx_at(e.position().y())
        if i >= 0 and s.items[i]["kind"] == "game": s.win.home.select(s.items[i]["g"])
    def mouseMoveEvent(s, e):
        i = s.idx_at(e.position().y()); s.setToolTip(s.items[i]["tip"] if i >= 0 else "")
    def paintEvent(s, e):
        if not s.items: return
        p = QPainter(s); p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        r = QRectF(4, 32, 52, 12 + 44 * len(s.items)); p.setBrush(QColor(10, 8, 20, 190)); p.setPen(QPen(QColor(255, 255, 255, 40), 1)); p.drawRoundedRect(r, 26, 26)
        for i, it in enumerate(s.items):
            y = 40 + 44 * i; p.drawPixmap(12, y, it["pm"])
            if it["kind"] == "friend":
                p.setPen(QPen(QColor("#0a0814"), 2)); p.setBrush(QColor("#3ddc84" if not it["f"]["game"] else "#8ab4ff")); p.drawEllipse(QPointF(44, y + 31), 5, 5)

class TopPills(QWidget):
    COL = {"steam": "#1b6fa8", "epic": "#2a2a2a", "gog": "#8e3fb8", "xbox": "#107c10", "ea": "#e04a2f", "ubi": "#0070ff",
           "bnet": "#148eff", "rock": "#f7a600", "amz": "#00a8e1", "itch": "#fa5c5c", "manual": "#6d28d9"}
    LET = {"steam": "S", "epic": "E", "gog": "G", "xbox": "X", "ea": "EA", "ubi": "U", "bnet": "B", "rock": "R", "amz": "A", "itch": "i", "manual": "+"}
    def __init__(s, win):
        super().__init__(); s.win = win; s.setFixedSize(430, 46); s.av = None; s.prect = QRectF(); s.setCursor(Qt.CursorShape.PointingHandCursor); s.setToolTip('Switch profile')
    def mousePressEvent(s, e):
        if s.prect.contains(e.position()): s.win.profile_menu()
    def paintEvent(s, e):
        p = QPainter(s); p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        srcs = sorted({g["source"] for g in s.win.games})[:6]; w1 = 18 + 34 * max(1, len(srcs)); w2 = 210
        x = s.width() - w1 - 12 - w2; p.setPen(QPen(QColor(255, 255, 255, 50), 1)); p.setBrush(QColor(10, 8, 20, 185))
        p.drawRoundedRect(QRectF(x, 2, w1, 42), 21, 21)
        for i, src in enumerate(srcs):
            cx = x + 26 + 34 * i; p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(s.COL.get(src, "#6d28d9"))); p.drawEllipse(QPointF(cx, 23), 14, 14)
            p.setPen(QColor("white")); p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold)); p.drawText(QRectF(cx - 14, 9, 28, 28), Qt.AlignmentFlag.AlignCenter, s.LET.get(src, "?"))
        x2 = x + w1 + 12; s.prect = QRectF(x2, 2, w2, 42); p.setPen(QPen(QColor(255, 255, 255, 50), 1)); p.setBrush(QColor(10, 8, 20, 185)); p.drawRoundedRect(QRectF(x2, 2, w2, 42), 21, 21)
        if s.av is None: s.av = circ(h_pixmap(80), 34)
        p.drawPixmap(int(x2 + 5), 6, s.av)
        rec = [g for g in s.win.games if ST["plays"].get(key(g), {}).get("last")]
        sub = ("Last played: " + max(rec, key=lambda g: ST["plays"][key(g)]["last"])["name"]) if rec else "Humble Launcher"
        p.setPen(QColor("white")); p.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        p.drawText(QRectF(x2 + 46, 6, w2 - 54, 18), Qt.AlignmentFlag.AlignVCenter, (ST["profile"] if ST["profile"] != "Default" else os.environ.get("USERNAME", "Player")))
        p.setPen(QColor(190, 180, 220)); p.setFont(QFont("Segoe UI", 8))
        p.drawText(QRectF(x2 + 46, 23, w2 - 54, 16), Qt.AlignmentFlag.AlignVCenter, QFontMetrics(p.font()).elidedText(sub, Qt.TextElideMode.ElideRight, w2 - 56))

class Home(QWidget):
    def __init__(s, win):
        super().__init__(); s.win = win; s.g = None; s.rows = []; s.sig = None; s._asig = None; s.mode = None; s.msig = None
        v = QVBoxLayout(s); v.setContentsMargins(8, 2, 20, 12); v.setSpacing(0)
        top = QHBoxLayout(); top.addStretch(); top.addWidget(TopPills(win)); v.addLayout(top)
        mid = QHBoxLayout(); v.addLayout(mid, 1)
        left = QVBoxLayout(); left.setContentsMargins(24, 0, 20, 0); left.addStretch()
        s.logo = QLabel(); s.logo.setFixedHeight(150); s.logo.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom)
        s.name = QLabel(); s.name.setWordWrap(True); s.name.setStyleSheet("font-size:46px;font-weight:900;color:white")
        s.meta = QLabel(); s.meta.setStyleSheet("color:#cdbfe8;font-size:12px;font-weight:600;letter-spacing:1px")
        s.desc = QLabel(); s.desc.setWordWrap(True); s.desc.setMaximumWidth(470); s.desc.setStyleSheet("color:#e4dcf5;font-size:13px")
        row = QHBoxLayout(); row.setSpacing(10)
        s.play = QPushButton("▶  PLAY"); s.play.setObjectName("playpill"); s.play.setCursor(Qt.CursorShape.PointingHandCursor)
        s.fav = QPushButton("☆  ADD TO FAVORITES"); s.fav.setObjectName("favpill"); s.fav.setCursor(Qt.CursorShape.PointingHandCursor)
        s.play.clicked.connect(lambda: s.g and win.launch(s.g)); s.fav.clicked.connect(lambda: s.g and (win.toggle_fav(s.g), s.select(s.g)))
        row.addWidget(s.play); row.addWidget(s.fav); row.addStretch()
        for w in (s.logo, s.name, s.meta, s.desc): left.addWidget(w)
        left.addSpacing(10); left.addLayout(row); s.modes = QHBoxLayout(); s.modes.setSpacing(8); left.addSpacing(10); left.addLayout(s.modes); left.addSpacing(24); mid.addLayout(left, 1)
        right = QVBoxLayout(); right.addSpacing(26); s.rows_l = QVBoxLayout(); s.rows_l.setSpacing(8); right.addLayout(s.rows_l); right.addStretch(); mid.addLayout(right)
        s.strip = Strip(win); mid.addWidget(s.strip)
        bot = QHBoxLayout(); bot.addStretch(); ch = QPushButton("⌄"); ch.setObjectName("chev"); ch.setToolTip("Open library")
        ch.clicked.connect(lambda: win.go("library")); bot.addWidget(ch); bot.addStretch(); v.addLayout(bot)

    def refresh(s):
        games = s.win.games; P = ST["plays"]; used = set(); picks = []
        def take(label, c):
            for g in c:
                if key(g) not in used: used.add(key(g)); picks.append((label, g)); return
        sec = lambda g: P.get(key(g), {}).get("secs", 0); last = lambda g: P.get(key(g), {}).get("last", 0)
        take("Most Played", [g for g in sorted(games, key=lambda g: -sec(g)) if sec(g) >= 60])
        take("Most Recent", [g for g in sorted(games, key=lambda g: -last(g)) if last(g)])
        take("Favorite", [g for g in games if key(g) in ST["favorites"]])
        take("Multiplayer", [g for g in games if is_mp(g)])
        take("Not Played Yet", [g for g in games if key(g) not in P])
        for g in games:
            if len(picks) >= 5: break
            take("In Your Library", [g])
        s.build_modes()
        if s.mode in ST["collections"]:
            picks = [(s.mode, g) for g in games if key(g) in ST["collections"][s.mode]][:7]
        sig = [(l, key(g)) for l, g in picks]
        if sig != s.sig:
            s.sig = sig
            while s.rows_l.count():
                w = s.rows_l.takeAt(0).widget()
                if w: w.deleteLater()
            s.rows = []
            for l, g in picks:
                r = HeroRow(l, g); r.picked.connect(s.select); r.played.connect(s.win.launch); s.rows_l.addWidget(r); s.rows.append(r)
        rec = sorted((g for g in games if last(g)), key=lambda g: -last(g))
        s.strip.set_items([dict(kind="friend", f=f) for f in FRIENDS[:8]] if FRIENDS else [dict(kind="game", g=g) for g in (rec + [x for x in games if x not in rec])[:8]])
        if not picks:
            s.g = None; s.name.setText("No games yet"); s.name.show(); s.logo.hide(); s.meta.setText("")
            s.desc.setText("Press the ＋ button on the left to add a game, or drop an .exe or a folder onto this window."); return
        keep = next((g for g in games if s.g and key(g) == key(s.g)), None)
        s.select(keep or picks[0][1])

    def build_modes(s):
        names = ["Picks"] + [n for n in ST["pinned"] if n in ST["collections"]]
        if names == s.msig: return
        s.msig = names
        while s.modes.count():
            w = s.modes.takeAt(0).widget()
            if w: w.deleteLater()
        if len(names) > 1:
            for n in names:
                b = QPushButton(n if n == "Picks" else "📁 " + n); b.setObjectName("pill"); b.setCheckable(True); b.setChecked((s.mode or "Picks") == n)
                b.clicked.connect(lambda _, n=n: s.set_mode(None if n == "Picks" else n)); s.modes.addWidget(b)
            s.modes.addStretch()
    def set_mode(s, m):
        s.mode = m; s.sig = None; s.msig = None; s.refresh()

    def step(s, d):
        if not s.rows: return
        i = next((i for i, r in enumerate(s.rows) if s.g and key(r.g) == key(s.g)), -1)
        s.select(s.rows[max(0, min(len(s.rows) - 1, i + d))].g)

    def on_art(s, k):
        if s.g and key(s.g) == k: s.select(s.g)

    def select(s, g):
        s.g = g; k = key(g); a = art_info(g)
        for r in s.rows: r.set_sel(key(r.g) == k)
        s.name.setText(g["name"]); lg = a.get("logo")
        if lg and Path(lg).exists():
            pm = load_pm(lg, 900).scaled(400, 150, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            s.logo.setPixmap(pm); s.logo.show(); s.name.hide()
        else:
            s.logo.hide(); s.name.show()
        sec = ST["plays"].get(k, {}).get("secs", 0)
        s.meta.setText(f"{BADGE.get(g['source'], '')}   •   {fmt_time(sec) + ' PLAYED' if sec >= 60 else 'NOT PLAYED YET'}" + ("   •   MULTIPLAYER" if is_mp(g) else ""))
        s.desc.setText(a.get("desc", "")); s.fav.setText("★  IN FAVORITES" if k in ST["favorites"] else "☆  ADD TO FAVORITES")
        sig = (k, a.get("hero"))
        if sig != s._asig:
            s._asig = sig; s.win.bg.set_art(art_pixmap(g))

# ---------------------------------------------------------------- Stats page
class Stats(QWidget):
    def __init__(s, win):
        super().__init__(); s.win = win
    def refresh(s):
        s.update()
    def panel(s, p, r, title):
        p.setPen(QPen(QColor(157, 78, 255, 50), 1)); p.setBrush(QColor(14, 8, 28, 205)); p.drawRoundedRect(r, 16, 16)
        p.setPen(QColor("#cbb6ee")); p.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold)); p.drawText(QRectF(r.left() + 18, r.top() + 10, r.width(), 24), Qt.AlignmentFlag.AlignVCenter, title.upper())
    def paintEvent(s, e):
        p = QPainter(s); p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        games = s.win.games; P = ST["plays"]; km = {key(g): g for g in games}
        tot = sum(v.get("secs", 0) for v in P.values()); played = sum(1 for v in P.values() if v.get("secs", 0) >= 60)
        W = s.width() - 38; x0 = 10
        p.setPen(QColor("white")); p.setFont(QFont("Segoe UI", 26, QFont.Weight.ExtraBold)); p.drawText(QRectF(x0, 8, 400, 46), Qt.AlignmentFlag.AlignVCenter, "Stats")
        cards = (("Total playtime", fmt_time(tot) if tot >= 60 else "—"), ("Games played", str(played)), ("In library", str(len(games))), ("Favorites", str(len(ST["favorites"]))))
        cw = (W - 42) / 4
        for i, (lab, val) in enumerate(cards):
            r = QRectF(x0 + i * (cw + 14), 66, cw, 90); s.panel(p, r, lab)
            p.setPen(QColor("white")); p.setFont(QFont("Segoe UI", 26, QFont.Weight.Bold)); p.drawText(QRectF(r.left() + 18, r.top() + 34, r.width(), 50), Qt.AlignmentFlag.AlignVCenter, val)
        ph = max(220, s.height() - 190); L = QRectF(x0, 174, W / 2 - 7, ph); R = QRectF(x0 + W / 2 + 7, 174, W / 2 - 7, ph)
        s.panel(p, L, "Most played"); s.panel(p, R, "Last 14 days")
        top = sorted(((v.get("secs", 0), k) for k, v in P.items() if k in km and v.get("secs", 0) >= 60), reverse=True)[:8]
        if not top:
            p.setPen(QColor(160, 140, 200)); p.setFont(QFont("Segoe UI", 11)); p.drawText(L.adjusted(18, 50, -18, -10), Qt.TextFlag.TextWordWrap, "Play some games and your hours will show up here.")
        mx = top[0][0] if top else 1
        for j, (sec, k) in enumerate(top):
            y = L.top() + 48 + j * 34; p.setPen(QColor("white")); p.setFont(QFont("Segoe UI", 10, QFont.Weight.DemiBold))
            p.drawText(QRectF(L.left() + 18, y, 170, 26), Qt.AlignmentFlag.AlignVCenter, QFontMetrics(p.font()).elidedText(km[k]["name"], Qt.TextElideMode.ElideRight, 165))
            bw = max(6, (L.width() - 290) * sec / mx); p.setPen(Qt.PenStyle.NoPen); p.setBrush(PURPLE); p.drawRoundedRect(QRectF(L.left() + 195, y + 5, bw, 16), 8, 8)
            p.setPen(QColor(205, 190, 235)); p.drawText(QRectF(L.left() + 200 + bw, y, 90, 26), Qt.AlignmentFlag.AlignVCenter, fmt_time(sec))
        Hh = ST["history"]; days = [time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400 * (13 - i))) for i in range(14)]
        vals = [Hh.get(d, 0) for d in days]; vm = max(vals) or 1; bw = (R.width() - 36) / 14; base = R.bottom() - 34; hh = R.height() - 100
        for i, (d, v) in enumerate(zip(days, vals)):
            h = max(3, hh * v / vm) if v else 3; x = R.left() + 18 + i * bw
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(PURPLE if v else QColor(255, 255, 255, 25)); p.drawRoundedRect(QRectF(x + 3, base - h, bw - 6, h), 5, 5)
            p.setPen(QColor(150, 130, 190)); p.setFont(QFont("Segoe UI", 8)); p.drawText(QRectF(x, base + 6, bw, 18), Qt.AlignmentFlag.AlignCenter, d[8:])
            if v >= 60:
                p.setPen(QColor(220, 205, 250)); p.drawText(QRectF(x - 6, base - h - 20, bw + 12, 16), Qt.AlignmentFlag.AlignCenter, fmt_time(v))

# ---------------------------------------------------------------- Friends page (Phone Link)
class QRView(QWidget):
    def __init__(s):
        super().__init__(); s.setFixedSize(230, 230); s.m = None
    def set_url(s, url):
        try:
            import segno; s.m = [list(r) for r in segno.make(url, error="m").matrix] if url else None
        except Exception:
            s.m = None
        s.update()
    def paintEvent(s, e):
        p = QPainter(s); p.setRenderHint(QPainter.RenderHint.Antialiasing); p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(255, 255, 255)); p.drawRoundedRect(s.rect(), 16, 16)
        if not s.m:
            p.setPen(QColor(60, 60, 60)); p.setFont(QFont("Segoe UI", 10)); p.drawText(QRectF(s.rect()), Qt.AlignmentFlag.AlignCenter, "Turn Phone Link on\nto show a QR code"); return
        n = len(s.m); q = (s.width() - 32) / n; p.setBrush(QColor(0, 0, 0))
        for y, row in enumerate(s.m):
            for x, v in enumerate(row):
                if v: p.drawRect(QRectF(16 + x * q, 16 + y * q, q + .6, q + .6))

def find_relay_companion():
    """Locate HumbleRelayCompanion.exe / .py in the launcher's own folder."""
    base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
    for name, kind in (("HumbleRelayCompanion.exe", "exe"), ("HumbleRelayCompanion.py", "py")):
        if (base / name).is_file():
            return base / name, kind
    return None, None


def launch_relay_companion():
    """Start the Internet Rooms companion. Returns (process or None, message)."""
    path, kind = find_relay_companion()
    if not path:
        return None, "Internet Rooms: put HumbleRelayCompanion.exe (or .py) in the same folder as the launcher."
    if kind == "exe":
        cmd = [str(path)]
    else:
        # A frozen launcher's sys.executable is the launcher itself, so look for Python instead.
        py = (shutil.which("py") or shutil.which("python")) if getattr(sys, "frozen", False) else sys.executable
        if not py:
            return None, "Internet Rooms needs Python installed to run HumbleRelayCompanion.py."
        cmd = [py, str(path)]
    try:
        proc = subprocess.Popen(cmd, cwd=str(path.parent), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return proc, "Opened Humble Internet Rooms."
    except Exception as ex:
        return None, f"Couldn't open Internet Rooms: {ex}"


class FriendsPage(QScrollArea):
    def __init__(s, win):
        super().__init__(); s.win = win; s.sig = None; s._url = None; s.setWidgetResizable(True); s.setFrameShape(QFrame.Shape.NoFrame)
        w = QWidget(); s.setWidget(w); v = QVBoxLayout(w); v.setContentsMargins(10, 12, 26, 20); v.setSpacing(12)
        t = QLabel("Friends"); t.setStyleSheet("font-size:30px;font-weight:800;color:white")
        sub = QLabel("Friends join from their phones — no app needed. A phone becomes a controller and can show your screen. Everyone must be on the same Wi-Fi."); sub.setWordWrap(True); sub.setStyleSheet("color:#9a80c4;font-size:12px")
        v.addWidget(t); v.addWidget(sub)
        s.btn = QPushButton("Start Phone Link"); s.btn.setObjectName("primary"); s.btn.setFixedWidth(220); s.btn.clicked.connect(s.toggle); v.addWidget(s.btn)
        def card(lay):
            f = QFrame(); f.setObjectName("card"); f.setStyleSheet("#card{background:rgba(20,10,36,0.78);border:1px solid rgba(157,78,255,0.18);border-radius:14px;}")
            f.setLayout(lay); lay.setContentsMargins(18, 16, 18, 16); return f
        row = QHBoxLayout(); row.setSpacing(12)
        l1 = QHBoxLayout(); l1.setSpacing(18); s.qr = QRView(); l1.addWidget(s.qr)
        c1 = QVBoxLayout(); c1.setSpacing(4)
        a = QLabel("SCAN WITH YOUR FRIENDS' PHONE CAMERA"); a.setStyleSheet("color:#6f5a94;font-size:10px;font-weight:700;letter-spacing:2px")
        s.addr = QLabel("Phone Link is off"); s.addr.setWordWrap(True); s.addr.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse); s.addr.setStyleSheet("color:white;font-size:14px;font-weight:700")
        b = QLabel("PAIRING CODE"); b.setStyleSheet("color:#6f5a94;font-size:10px;font-weight:700;letter-spacing:2px")
        s.code = QLabel("— — —"); s.code.setStyleSheet("color:white;font-size:38px;font-weight:900;letter-spacing:6px")
        br = QHBoxLayout(); cp = QPushButton("Copy link"); cp.setObjectName("ghost"); nc = QPushButton("New code"); nc.setObjectName("ghost")
        cp.clicked.connect(lambda: link.running and QApplication.clipboard().setText(link.url())); nc.clicked.connect(lambda: link.running and link.new_code())
        br.addWidget(cp); br.addWidget(nc); br.addStretch()
        for x in (a, s.addr, b, s.code): c1.addWidget(x)
        c1.addLayout(br); c1.addStretch(); l1.addLayout(c1, 1); row.addWidget(card(l1), 3)
        r1 = QVBoxLayout(); r1.setSpacing(8); h = QLabel("PLAYERS"); h.setStyleSheet("color:#6f5a94;font-size:10px;font-weight:700;letter-spacing:2px"); r1.addWidget(h)
        s.pl = QVBoxLayout(); s.pl.setSpacing(6); r1.addLayout(s.pl); s.empty = QLabel("Nobody has joined yet."); s.empty.setStyleSheet("color:#9a80c4"); r1.addWidget(s.empty); r1.addStretch()
        row.addWidget(card(r1), 2); v.addLayout(row)
        o = QVBoxLayout(); o.setSpacing(10)
        def line(title, desc, widget):
            r = QHBoxLayout(); col = QVBoxLayout(); col.setSpacing(1); x = QLabel(title); x.setStyleSheet("font-size:14px;font-weight:700"); y = QLabel(desc); y.setStyleSheet("color:#9a80c4;font-size:11px"); y.setWordWrap(True)
            col.addWidget(x); col.addWidget(y); r.addLayout(col, 1); r.addWidget(widget); o.addLayout(r)
        sw1 = Switch(ST["link_stream"]); sw1.toggled.connect(lambda on: (ST.__setitem__("link_stream", on), save_settings()))
        line("🖥  Show my screen on friends' phones", "Friends will see your whole main monitor, so close private windows first. Games in borderless/windowed mode work best.", sw1)
        # Choose one physical display for the Phone Link stream. mss monitor 0 is the
        # combined desktop, so only individual monitors (1..N) are offered here.
        s.monitor = QComboBox()
        try:
            import mss
            with mss.mss() as _mss:
                _monitors = _mss.monitors[1:]
            for _i, _mon in enumerate(_monitors, 1):
                _primary = " (Primary)" if _i == 1 else ""
                s.monitor.addItem(f"Monitor {_i}{_primary} — {_mon['width']} × {_mon['height']}", _i)
            if not _monitors:
                s.monitor.addItem("No monitors detected", 1)
                s.monitor.setEnabled(False)
        except Exception as _ex:
            s.monitor.addItem("Monitor detection unavailable", 1)
            s.monitor.setEnabled(False)
        _mi = s.monitor.findData(int(ST.get("link_monitor", 1) or 1))
        s.monitor.setCurrentIndex(max(0, _mi))
        def _set_monitor(_index):
            ST["link_monitor"] = int(s.monitor.currentData() or 1)
            save_settings()
            # Wake the stream loop so it switches to the newly selected display promptly.
            with link.cv:
                link.cv.notify_all()
        s.monitor.currentIndexChanged.connect(_set_monitor)
        line("Screen to share", "Choose which physical monitor friends see. The selection is remembered.", s.monitor)
        qc = QComboBox(); qc.addItems(["Low", "Medium", "High"]); qc.setCurrentText(ST["link_quality"]); qc.currentTextChanged.connect(lambda x: (ST.__setitem__("link_quality", x), save_settings()))
        line("Screen quality", "Low uses less Wi-Fi and is smoother. High looks sharper.", qc)
        sw2 = Switch(ST["link_auto"]); sw2.toggled.connect(lambda on: (ST.__setitem__("link_auto", on), save_settings()))
        line("Start Phone Link when the launcher opens", "Off by default. Anyone on your Wi-Fi who knows the code can join while it's on.", sw2)
        v.addWidget(card(o))
        ir = QHBoxLayout(); ic = QVBoxLayout(); ic.setSpacing(2)
        ia = QLabel("🌐  Internet rooms"); ia.setStyleSheet("font-size:14px;font-weight:700")
        ib_ = QLabel("Play with friends who are NOT on your Wi-Fi. Share a private 6-character room, approve each friend, then stream your screen. Phones can join in a browser; gamepad access stays off until you enable it."); ib_.setStyleSheet("color:#9a80c4;font-size:11px"); ib_.setWordWrap(True)
        ic.addWidget(ia); ic.addWidget(ib_); ir.addLayout(ic, 1)
        s.inet_btn = QPushButton("Open Internet Rooms"); s.inet_btn.setObjectName("primary"); s.inet_btn.clicked.connect(s.open_internet_rooms); ir.addWidget(s.inet_btn)
        v.addWidget(card(ir))
        hl = QHBoxLayout(); hl.setSpacing(10); s.games = QComboBox(); s.games.setMinimumWidth(260)
        hb = QPushButton("Launch game and host"); hb.setObjectName("primary"); hb.clicked.connect(s.host)
        hc = QVBoxLayout(); x = QLabel("Play together"); x.setStyleSheet("font-size:14px;font-weight:700"); y = QLabel("Pick a game with local multiplayer or co-op. Each phone shows up as its own controller."); y.setStyleSheet("color:#9a80c4;font-size:11px"); y.setWordWrap(True)
        hc.addWidget(x); hc.addWidget(y); hl.addLayout(hc, 1); hl.addWidget(s.games); hl.addWidget(hb); v.addWidget(card(hl))
        dl = QHBoxLayout(); s.drv = QLabel(""); s.drv.setWordWrap(True); s.drv.setStyleSheet("color:#cbb6ee;font-size:12px")
        db = QPushButton("Get controller driver"); db.setObjectName("ghost"); db.clicked.connect(lambda: webbrowser.open("https://github.com/nefarius/ViGEmBus/releases"))
        dl.addWidget(s.drv, 1); dl.addWidget(db); v.addWidget(card(dl))
        ko = QVBoxLayout(); ko.setSpacing(10)
        hd = QLabel("KEYBOARD & MOUSE FOR FRIENDS"); hd.setStyleSheet("color:#6f5a94;font-size:10px;font-weight:700;letter-spacing:2px"); ko.addWidget(hd)
        def line2(title, desc, widget):
            r = QHBoxLayout(); col = QVBoxLayout(); col.setSpacing(1); x = QLabel(title); x.setStyleSheet("font-size:14px;font-weight:700"); y = QLabel(desc); y.setStyleSheet("color:#9a80c4;font-size:11px"); y.setWordWrap(True)
            col.addWidget(x); col.addWidget(y); r.addLayout(col, 1); r.addWidget(widget); ko.addLayout(r)
        sw3 = Switch(ST["link_kbm"]); sw3.toggled.connect(lambda on: (ST.__setitem__("link_kbm", on), save_settings(), s.refresh()))
        line2("⌨  Let friends use keyboard and mouse", "For games that need them. Each friend still needs your OK with the “Keys and mouse” button in the player list, and it only works while your game is in front.", sw3)
        sw4 = Switch(ST["link_guard"]); sw4.toggled.connect(lambda on: (ST.__setitem__("link_guard", on), save_settings()))
        line2("Only while my game is in front", "Recommended. If you turn this off, an approved friend could control your whole desktop, not just the game.", sw4)
        lr = QHBoxLayout(); s.lay = QComboBox(); s.lay.setMinimumWidth(220); lr.addWidget(s.lay, 1)
        for text, fn in (("New from template", s.template_menu), ("✨ AI layout…", s.ai_dialog), ("Use for selected game", s.assign_layout), ("Import", s.import_layout), ("Export", s.export_layout), ("Delete", s.do_delete)):
            b_ = QPushButton(text); b_.setObjectName("ghost"); b_.clicked.connect(lambda _, fn=fn: fn()); lr.addWidget(b_)
        ko.addLayout(lr)
        nt = QLabel("Friends edit layouts on their phone: tap Keys and mouse, then Edit, to drag buttons around, add new ones and save. Layouts are shared by everyone and stored in your launcher folder."); nt.setWordWrap(True); nt.setStyleSheet("color:#9a80c4;font-size:11px"); ko.addWidget(nt)
        v.addWidget(card(ko)); v.addStretch(); s.fill_layouts()
        s.t = QTimer(s); s.t.timeout.connect(s.refresh); s.t.start(1500)

    def fill_games(s):
        cur = s.games.currentText(); s.games.clear()
        for g in sorted(s.win.games, key=lambda g: (not is_mp(g), g["name"].lower())):
            s.games.addItem(("👥 " if is_mp(g) else "") + g["name"], g)
        if cur: s.games.setCurrentText(cur)
    def open_internet_rooms(s):
        proc = getattr(s, "_relay_proc", None)
        if proc is not None and proc.poll() is None:
            s.win.status.setText("Internet Rooms is already open."); return
        s._relay_proc, msg = launch_relay_companion()
        s.win.status.setText(msg)
    def toggle(s):
        if link.running: link.stop()
        else:
            if not link.icon:
                from PyQt6.QtCore import QBuffer as QB, QByteArray as QA
                ba = QA(); bf = QB(ba); bf.open(QIODevice.OpenModeFlag.WriteOnly); h_pixmap(180).save(bf, "PNG"); link.icon = bytes(ba)
            ok, msg = link.start()
            if not ok: s.win.status.setText(msg)
        s.refresh()
    def host(s):
        g = s.games.currentData()
        if not link.running: s.toggle()
        if g: link.set_game(g); s.win.launch(g); s.win.status.setText(f"Hosting {g['name']} — friends can join with the code")
    def kick(s, tok):
        link.leave(tok, why="was removed")
    def fill_layouts(s):
        cur = s.lay.currentText(); s.lay.clear(); s.lay.addItems([l["name"] for l in list_layouts()])
        if cur: s.lay.setCurrentText(cur)
    def template_menu(s):
        m = QMenu(s); A = {m.addAction(n): n for n in TEMPLATES}; r = m.exec(QCursor.pos())
        if r in A:
            d = TEMPLATES[A[r]](); n, ok = QInputDialog.getText(s, "Layout name", "Name your layout:", text=d["name"])
            if ok and n.strip(): d["name"] = n.strip()[:40]; save_layout(d); s.fill_layouts(); s.lay.setCurrentText(d["name"])
    def assign_layout(s):
        g = s.games.currentData()
        if g and s.lay.currentText(): ST["link_layouts"][key(g)] = s.lay.currentText(); save_settings(); s.win.status.setText(f"“{s.lay.currentText()}” is now the default layout for {g['name']}.")
    def import_layout(s):
        f, _ = QFileDialog.getOpenFileName(s, "Import a layout", "", "Layout (*.json)")
        if f:
            try: d = parse_layout_text(Path(f).read_text(encoding="utf-8")); save_layout(d); s.fill_layouts(); s.lay.setCurrentText(d["name"]); s.win.status.setText("Layout imported.")
            except Exception as ex: s.win.status.setText(f"Couldn't import: {ex}")
    def export_layout(s):
        n = s.lay.currentText(); f, _ = QFileDialog.getSaveFileName(s, "Export layout", n + ".json", "Layout (*.json)")
        if f and n:
            d = next((x for x in list_layouts() if x["name"] == n), None)
            if d: Path(f).write_text(json.dumps(d, indent=1), encoding="utf-8"); s.win.status.setText("Layout exported.")
    def do_delete(s):
        n = s.lay.currentText()
        if n and len(list_layouts()) > 1: delete_layout(n); s.fill_layouts()
    def ai_dialog(s):
        d = QDialog(s); d.setWindowTitle("AI layout"); d.setFixedWidth(660); l = QVBoxLayout(d); l.setContentsMargins(22, 20, 22, 20); l.setSpacing(8)
        g = s.games.currentData(); gn = QLineEdit(g["name"] if g else ""); gn.setPlaceholderText("Game name")
        ct = QTextEdit(); ct.setFixedHeight(58); ct.setPlaceholderText("Optional: the game's controls, e.g. WASD move, Space jump, E interact, mouse aim, 1-5 hotbar")
        pf = QTextEdit(); pf.setFixedHeight(58); pf.setPlaceholderText("How do you like to play? e.g. big jump button, left-handed, as few buttons as possible")
        ky = QLineEdit(ST["ai_key"]); ky.setEchoMode(QLineEdit.EchoMode.Password); ky.setPlaceholderText("Anthropic API key (optional, stored on this PC)")
        out = QTextEdit(); out.setFixedHeight(120); out.setPlaceholderText("The layout appears here. You can also paste layout JSON from any AI chat and press “Use this layout”.")
        for t_, w_ in (("Game", gn), ("Controls the game uses", ct), ("Your preferences", pf), ("API key", ky), ("Result", out)):
            q = QLabel(t_); q.setStyleSheet("color:#9a80c4;font-size:11px"); l.addWidget(q); l.addWidget(w_)
        class Sig(QObject): done = pyqtSignal(str, bool)
        sg = Sig(); row = QHBoxLayout(); gen = QPushButton("Generate with my key"); gen.setObjectName("primary"); cp = QPushButton("Copy prompt for any AI"); cp.setObjectName("ghost")
        use = QPushButton("Use this layout"); use.setObjectName("ghost"); cl = QPushButton("Close"); cl.setObjectName("ghost")
        for b_ in (gen, cp, use): row.addWidget(b_)
        row.addStretch(); row.addWidget(cl); l.addLayout(row)
        def use_it():
            try: lay = parse_layout_text(out.toPlainText()); save_layout(lay); s.fill_layouts(); s.lay.setCurrentText(lay["name"]); s.win.status.setText(f"Saved layout “{lay['name']}”."); d.accept()
            except Exception as ex: out.setPlainText(f"Couldn't use that: {ex}\n\n" + out.toPlainText())
        def run():
            ST["ai_key"] = ky.text().strip(); save_settings(); gen.setEnabled(False); gen.setText("Working…"); p_ = ai_prompt(gn.text(), ct.toPlainText(), pf.toPlainText())
            def work():
                try: sg.done.emit(ai_call(p_), True)
                except Exception as ex: sg.done.emit(f"Error: {ex}", False)
            threading.Thread(target=work, daemon=True).start()
        sg.done.connect(lambda t_, ok: (out.setPlainText(t_), gen.setEnabled(True), gen.setText("Generate with my key"), ok and use_it()))
        gen.clicked.connect(run); use.clicked.connect(use_it); cl.clicked.connect(d.reject)
        cp.clicked.connect(lambda: (QApplication.clipboard().setText(ai_prompt(gn.text(), ct.toPlainText(), pf.toPlainText())), out.setPlaceholderText("Prompt copied. Paste it into any AI chat, then paste its JSON answer here.")))
        d.exec()
    def refresh(s):
        on = link.running; s.btn.setText("Stop Phone Link" if on else "Start Phone Link"); url = link.url() if on else ""
        if url != s._url: s._url = url; s.qr.set_url(url)
        s.addr.setText(url + "\nOpen this on a phone on the same Wi-Fi" if on else "Phone Link is off")
        s.code.setText(f"{link.code[:3]} {link.code[3:]}" if on else "— — —")
        snap = link.snapshot(); sig = (on, ST["link_kbm"], tuple((p["token"], p["away"], p["kbm"]) for p in snap))
        if sig != s.sig:
            s.sig = sig
            while s.pl.count():
                w = s.pl.takeAt(0).widget()
                if w: w.deleteLater()
            for p in snap:
                r = QWidget(); h = QHBoxLayout(r); h.setContentsMargins(0, 0, 0, 0)
                d = QLabel("●"); d.setStyleSheet(f"color:{LinkServer.COL[p['slot'] - 1]};font-size:16px")
                n = QLabel(f"P{p['slot']}  {p['name']}"); n.setStyleSheet("font-size:13px;font-weight:700")
                st_ = QLabel(("away" if p["away"] else "connected") + ("" if p["pad"] else " · view only")); st_.setStyleSheet("color:#9a80c4;font-size:11px")
                k = QPushButton("Kick"); k.setObjectName("ghost"); k.clicked.connect(lambda _, t=p["token"]: s.kick(t))
                km = QPushButton("Keys and mouse"); km.setObjectName("ghost"); km.setCheckable(True); km.setChecked(p["kbm"]); km.setVisible(ST["link_kbm"])
                km.setToolTip("Let this friend use a keyboard and mouse layout"); km.clicked.connect(lambda on, t=p["token"]: link.set_kbm(t, on))
                for x in (d, n): h.addWidget(x)
                h.addStretch(); h.addWidget(st_); h.addWidget(km); h.addWidget(k); s.pl.addWidget(r)
            s.empty.setVisible(not snap)
        # Show the real controller initialization result, not only whether the
        # ViGEmBus service entry exists. _mkpad() records import/device errors.
        ok = link.driver_ok()
        pad_error = getattr(link, "vg_err", "")
        if pad_error:
            s.drv.setText("⚠ ViGEmBus service was detected, but creating the Xbox controller failed: " + str(pad_error))
        elif ok:
            s.drv.setText("✓ ViGEmBus service found. A controller will be created when a phone joins.")
        else:
            s.drv.setText("⚠ The ViGEmBus driver wasn't detected. Phones can join and watch, but can't act as controllers until the driver is installed and Phone Link is restarted. " + (link.err or ""))
        cap_error = getattr(link, "err", "")
        if cap_error:
            s.drv.setText(s.drv.text() + "\\n⚠ " + str(cap_error))

# ---------------------------------------------------------------- splash
class Splash(QWidget):
    done = pyqtSignal()
    TOTAL = 2.3
    def __init__(s):
        super().__init__(None, Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.SplashScreen)
        s.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        s.resize(780, 480)
        sc = QApplication.primaryScreen().geometry()
        s.move(sc.center().x() - 390, sc.center().y() - 240)
        s.pot = ST["potato"]
        if s.pot:
            s.TOTAL = 1.3
        s.t = 0.0; s.last = time.perf_counter()
        s.rain = [[random.uniform(0, 840), random.uniform(-100, 520), random.uniform(420, 760),
                   random.uniform(50, 130)] for _ in range(14 if s.pot else 40)]
        s.timer = QTimer(s); s.timer.timeout.connect(s.tick); s.timer.start(33 if s.pot else 16)

    def tick(s):
        n = time.perf_counter(); dt = min(.05, n - s.last); s.last = n; s.t += dt
        for r in s.rain:
            r[1] += r[2] * dt; r[0] -= r[2] * dt * .27
            if r[1] - r[3] > 520:
                r[1] = -20; r[0] = random.uniform(0, 840)
        s.update()
        if s.t > s.TOTAL:
            s.timer.stop(); s.close(); s.done.emit()

    def paintEvent(s, e):
        t = s.t; p = QPainter(s)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        master = min(1, t / .25) * (1 - max(0, (t - (s.TOTAL - .3)) / .3))
        p.setOpacity(master)
        card = QRectF(24, 24, 732, 432)
        clip = QPainterPath(); clip.addRoundedRect(card, 30, 30)
        bg = QLinearGradient(0, 24, 0, 456)
        bg.setColorAt(0, QColor("#0a0414")); bg.setColorAt(1, QColor("#1a0734"))
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(bg); p.drawPath(clip)
        p.setClipPath(clip)
        pulse = math.sin(t * 5)
        gl = QRadialGradient(390, 195, 300 + 30 * pulse)
        gl.setColorAt(0, QColor(157, 78, 255, 120)); gl.setColorAt(1, QColor(157, 78, 255, 0))
        p.setBrush(gl); p.drawEllipse(QPointF(390, 195), 330, 330)
        for x, y, v, L in s.rain:                       # purple rain streaks
            tail, head = QPointF(x + L * .27, y - L), QPointF(x, y)
            lg = QLinearGradient(tail, head)
            lg.setColorAt(0, QColor(140, 70, 255, 0)); lg.setColorAt(1, QColor(175, 105, 255, 210))
            p.setPen(QPen(QBrush(lg), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(tail, head)
        p.setClipping(False)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for w, a in (((3, 255),) if s.pot else ((14, 25), (8, 55), (3, 255))):
            p.setPen(QPen(QColor(157, 78, 255, a), w)); p.drawRoundedRect(card, 30, 30)
        cx, cy = 390, 195                                # spinner ring
        p.setPen(QPen(QColor(157, 78, 255, 45), 2)); p.drawEllipse(QPointF(cx, cy), 118, 118)
        ang = -t * 420
        for w, a in (((3, 255),) if s.pot else ((12, 30), (6, 70), (3, 255))):
            pen = QPen(QColor(190, 125, 255, a), w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawArc(QRectF(cx - 118, cy - 118, 236, 236), int(ang * 16), 100 * 16)
            p.drawArc(QRectF(cx - 118, cy - 118, 236, 236), int((ang + 180) * 16), 55 * 16)
        k = min(1, t / .5); k = 1 + 2.7 * (k - 1) ** 3 + 1.7 * (k - 1) ** 2
        path = QPainterPath(); path.addText(0, 0, QFont("Segoe UI Black", 92), "H")
        br = path.boundingRect()
        p.save(); p.translate(cx, cy); p.scale(.3 + .7 * k, .3 + .7 * k); p.translate(-br.center().x(), -br.center().y())
        if not s.pot:
            for w, a in ((34, 16), (22, 30), (12, 60)):
                p.setPen(QPen(QColor(157, 78, 255, int(a * (1 + .4 * pulse))), w, Qt.PenStyle.SolidLine,
                              Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                p.setBrush(Qt.BrushStyle.NoBrush); p.drawPath(path)
        hg = QLinearGradient(0, br.top(), 0, br.bottom())
        hg.setColorAt(0, QColor("#e2c4ff")); hg.setColorAt(.5, QColor("#a855ff")); hg.setColorAt(1, QColor("#6d1fd6"))
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(hg); p.drawPath(path); p.restore()
        cf = QFont("Segoe UI Semibold", 9); cf.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 7)
        p.setFont(cf); p.setPen(QColor("#8b6cb8"))
        p.drawText(QRectF(24, 44, 732, 24), Qt.AlignmentFlag.AlignCenter, "HUMBLE LAUNCHER")
        ta = min(1, max(0, (t - .3) / .4)); p.setOpacity(master * ta)
        tf = QFont("Segoe UI Semibold", 17); tf.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 6); p.setFont(tf)
        txt = "GETTING READY FOR FUN"; w = QFontMetrics(tf).horizontalAdvance(txt); y = 372 + 10 * (1 - ta)
        p.setPen(QColor(157, 78, 255, 110)); p.drawText(QPointF(390 - w / 2, y + 2), txt)
        p.setPen(QColor("#f5ebff")); p.drawText(QPointF(390 - w / 2, y), txt)
        p.setPen(QColor("#b36bff")); p.drawText(QPointF(390 + w / 2 + 2, y), "." * (int(t * 4) % 4))
        p.setOpacity(master)
        prog = 1 - (1 - min(1, t / (s.TOTAL - .4))) ** 2
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(255, 255, 255, 28)); p.drawRoundedRect(QRectF(240, 408, 300, 6), 3, 3)
        if not s.pot:
            p.setBrush(QColor(157, 78, 255, 70)); p.drawRoundedRect(QRectF(236, 404, 300 * prog + 8, 14), 7, 7)
        p.setBrush(QColor("#b36bff")); p.drawRoundedRect(QRectF(240, 408, 300 * prog, 6), 3, 3)

# ---------------------------------------------------------------- main window
from PyQt6.QtWidgets import QStyledItemDelegate, QSizeGrip, QStyle, QButtonGroup
from PyQt6.QtGui import QCursor, QFontMetrics

QSS = """
QMainWindow{background:transparent;}
QWidget{background:transparent;color:#eadcff;font-family:'Segoe UI';}
QLineEdit{background:rgba(255,255,255,0.06);border:1px solid rgba(157,78,255,0.25);
  border-radius:18px;padding:9px 18px;font-size:13px;color:#fff;selection-background-color:#9d4eff;}
QLineEdit:focus{border:1px solid #b36bff;background:rgba(157,78,255,0.10);}
QPushButton#nav{text-align:left;padding:11px 16px;border:none;border-radius:12px;
  font-size:14px;font-weight:600;color:#a894c7;}
QPushButton#nav:hover{background:rgba(157,78,255,0.12);color:#fff;}
QPushButton#nav:checked{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,
  stop:0 rgba(157,78,255,0.40),stop:1 rgba(157,78,255,0.06));color:#fff;
  border-left:3px solid #b36bff;}
QPushButton#primary{background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #a855ff,stop:1 #6d28d9);
  border:none;border-radius:12px;padding:11px;font-weight:700;color:white;font-size:13px;}
QPushButton#primary:hover{background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #c084ff,stop:1 #8b3df0);}
QPushButton#ghost{background:rgba(255,255,255,0.05);border:none;border-radius:12px;
  padding:10px;font-weight:600;color:#cbb6ee;}
QPushButton#ghost:hover{background:rgba(255,255,255,0.10);}
QPushButton#win{border:none;border-radius:8px;font-size:13px;color:#a894c7;min-width:42px;min-height:28px;}
QPushButton#win:hover{background:rgba(255,255,255,0.10);color:white;}
QPushButton#close:hover{background:#e0245e;color:white;}
QListWidget{border:none;outline:none;}
QDialog{background:#0e0817;}
QTextEdit{background:rgba(255,255,255,0.06);border:1px solid rgba(157,78,255,0.25);border-radius:10px;padding:8px;color:#fff;}
QComboBox{background:rgba(255,255,255,0.06);border:1px solid rgba(157,78,255,0.25);border-radius:14px;padding:7px 14px;min-width:130px;color:#fff;}
QComboBox QAbstractItemView{background:#150c24;border:1px solid #3b1d66;selection-background-color:#7c33e8;color:#eadcff;outline:none;}
QPushButton#close{border:none;border-radius:8px;font-size:13px;color:#a894c7;min-width:42px;min-height:28px;}
QPushButton#chip{background:rgba(157,78,255,0.16);border:1px solid rgba(157,78,255,0.35);border-radius:15px;padding:6px 14px;font-size:12px;font-weight:600;color:#eadcff;}
QPushButton#chip:hover{background:rgba(157,78,255,0.38);}
QPushButton#rail{border:none;border-radius:16px;font-size:19px;color:#a894c7;min-width:46px;max-width:46px;min-height:46px;max-height:46px;background:rgba(255,255,255,0.05);}
QPushButton#rail:hover{background:rgba(255,255,255,0.14);color:white;}
QPushButton#rail:checked{background:rgba(255,255,255,0.20);color:white;}
QPushButton#pill{border:1px solid rgba(255,255,255,0.12);border-radius:16px;padding:7px 15px;font-size:12px;font-weight:600;color:#cbb6ee;background:rgba(255,255,255,0.05);}
QPushButton#pill:hover{background:rgba(255,255,255,0.12);}
QPushButton#pill:checked{background:rgba(157,78,255,0.55);border:1px solid #b36bff;color:white;}
QPushButton#playpill{background:white;color:#111;border:none;border-radius:23px;padding:0 34px;min-height:46px;font-size:14px;font-weight:800;}
QPushButton#playpill:hover{background:#e9d9ff;}
QPushButton#favpill{background:transparent;color:white;border:none;border-radius:23px;padding:0 18px;min-height:46px;font-size:12px;font-weight:700;}
QPushButton#favpill:hover{background:rgba(255,255,255,0.12);}
QPushButton#chev{border:1px solid rgba(255,255,255,0.25);border-radius:17px;min-width:34px;max-width:34px;min-height:34px;max-height:34px;color:white;font-size:16px;background:rgba(0,0,0,0.35);}
QScrollBar:horizontal{height:6px;background:transparent;}
QScrollBar::handle:horizontal{background:rgba(157,78,255,0.45);border-radius:3px;}
QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal{width:0;}
QMenu{background:#150c24;border:1px solid #3b1d66;border-radius:10px;padding:6px;}
QMenu::item{padding:8px 26px;border-radius:6px;}QMenu::item:selected{background:#7c33e8;}
QScrollBar:vertical{background:transparent;width:10px;margin:4px;}
QScrollBar::handle:vertical{background:rgba(157,78,255,0.45);border-radius:3px;min-height:40px;}
QScrollBar::handle:vertical:hover{background:#b36bff;}
QScrollBar::add-line,QScrollBar::sub-line,QScrollBar::add-page,QScrollBar::sub-page{height:0;background:none;}
"""

BADGE = {"steam": "STEAM", "epic": "EPIC", "gog": "GOG", "xbox": "XBOX", "ea": "EA", "ubi": "UBISOFT", "bnet": "BATTLE.NET",
         "rock": "ROCKSTAR", "amz": "AMAZON", "itch": "ITCH.IO", "manual": "CUSTOM"}
ALWAYS = {"all", "fav", "recent", "steam", "epic", "manual", "multi"}

def card_rect(r):
    return QRectF(r).adjusted(14, 14, -14, -14)

def star_center(r):
    c = card_rect(r)
    return QPointF(c.right() - 20, c.top() + 46)

def play_center(r):
    c = card_rect(r)
    return QPointF(c.center().x(), c.center().y() - 20)

class CardDelegate(QStyledItemDelegate):
    def sizeHint(s, o, i):
        return QSize(CW + 28, CH + 28)

    def paint(s, p, o, idx):
        g = idx.data(Qt.ItemDataRole.UserRole)
        hover = bool(o.state & QStyle.StateFlag.State_MouseOver)
        sel = bool(o.state & QStyle.StateFlag.State_Selected)
        p.save()
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        r = card_rect(o.rect)
        if (hover or sel) and not ST["potato"]:
            r = r.adjusted(-5, -5, 5, 5)
        path = QPainterPath(); path.addRoundedRect(r, 16, 16)
        if hover or sel:
            p.setBrush(Qt.BrushStyle.NoBrush)
            for w, a in (((5, 80),) if ST["potato"] else ((18, 16), (11, 34), (5, 80))):
                p.setPen(QPen(QColor(168, 85, 255, a), w)); p.drawPath(path)
        elif not ST["potato"]:
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(0, 0, 0, 90))
            p.drawRoundedRect(r.translated(0, 6), 16, 16)
        p.setClipPath(path)
        pm = idx.data(Qt.ItemDataRole.DecorationRole).pixmap(CW, CH)
        p.drawPixmap(r, pm, QRectF(pm.rect()))
        gr = QLinearGradient(0, r.bottom() - 120, 0, r.bottom())
        gr.setColorAt(0, QColor(9, 3, 18, 0)); gr.setColorAt(1, QColor(9, 3, 18, 245))
        p.fillRect(QRectF(r.left(), r.bottom() - 120, r.width(), 120), gr)
        if hover:
            p.fillRect(r, QColor(60, 10, 120, 70))
        p.setClipping(False)
        p.setPen(QPen(QColor(255, 255, 255, 40) if not (hover or sel) else QColor(190, 120, 255, 255), 1.5 if not (hover or sel) else 2))
        p.setBrush(Qt.BrushStyle.NoBrush); p.drawPath(path)
        # title
        f = QFont("Segoe UI", 10, QFont.Weight.Bold); p.setFont(f)
        p.setPen(QColor("#ffffff"))
        p.drawText(QRectF(r.left() + 12, r.bottom() - 86, r.width() - 24, 62),
                   Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap,
                   g["name"])
        pl = ST["plays"].get(key(g), {}); sec = pl.get("secs", 0)
        p.setFont(QFont("Segoe UI", 8)); p.setPen(QColor("#b99be0"))
        p.drawText(QRectF(r.left() + 12, r.bottom() - 23, r.width() - 24, 16),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   fmt_time(sec) + " played" if sec >= 60 else ("Launched" if pl else "Not played yet"))
        fav = key(g) in ST["favorites"]
        if fav or hover:
            c = star_center(o.rect); p.setFont(QFont("Segoe UI Symbol", 15))
            p.setPen(QColor("#ffd86b") if fav else QColor(255, 255, 255, 170))
            p.drawText(QRectF(c.x() - 14, c.y() - 14, 28, 28), Qt.AlignmentFlag.AlignCenter, "★" if fav else "☆")
        # badge
        bf = QFont("Segoe UI", 7, QFont.Weight.Bold); bf.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.2)
        p.setFont(bf); txt = BADGE.get(g["source"], "")
        w = QFontMetrics(bf).horizontalAdvance(txt) + 18
        br = QRectF(r.left() + 10, r.top() + 10, w, 20)
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(12, 5, 24, 200)); p.drawRoundedRect(br, 10, 10)
        p.setPen(QColor("#c9a0ff")); p.drawText(br, Qt.AlignmentFlag.AlignCenter, txt)
        if is_mp(g):
            mw = QFontMetrics(bf).horizontalAdvance("PARSEC") + 18
            mr = QRectF(r.right() - mw - 10, r.top() + 10, mw, 20)
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(124, 51, 232, 235)); p.drawRoundedRect(mr, 10, 10)
            p.setPen(QColor("white")); p.drawText(mr, Qt.AlignmentFlag.AlignCenter, "PARSEC")
        # play button
        if hover:
            c = play_center(o.rect)
            for rad, a in ((44, 30), (36, 60)):
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(168, 85, 255, a)); p.drawEllipse(c, rad, rad)
            rg = QLinearGradient(c.x() - 28, c.y() - 28, c.x() + 28, c.y() + 28)
            rg.setColorAt(0, QColor("#c084ff")); rg.setColorAt(1, QColor("#7c33e8"))
            p.setBrush(rg); p.drawEllipse(c, 28, 28)
            tri = QPainterPath()
            tri.moveTo(c.x() - 8, c.y() - 13); tri.lineTo(c.x() + 15, c.y()); tri.lineTo(c.x() - 8, c.y() + 13); tri.closeSubpath()
            p.setBrush(QColor("white")); p.drawPath(tri)
        p.restore()

class Backdrop(QWidget):
    def __init__(s, win=None):
        super().__init__(); s.win = win; s.movie = None; s.home = False
        s.art = s.art_old = None; s.fade = 1.0
        f = res("background.gif")
        if f.exists():
            s.movie = QMovie(str(f)); s.movie.frameChanged.connect(s.update)
        s.anim = QVariantAnimation(s); s.anim.setDuration(500); s.anim.valueChanged.connect(s._f)
        s.kb = QTimer(s); s.kb.setInterval(40); s.kb.timeout.connect(s.update); s.t0 = time.time()
        s.sync()

    def _f(s, v):
        s.fade = v; s.update()
    def set_home(s, on):
        s.home = on; s._kb(); s.update()
    def _kb(s):
        if s.home and s.art and ST["animated_bg"] and not ST["potato"]: s.kb.start()
        else: s.kb.stop()
    def set_art(s, pm):
        s.art_old, s.art = s.art, pm; s._kb(); s.anim.stop(); s.anim.setStartValue(0.0); s.anim.setEndValue(1.0); s.anim.start()

    def sync(s):
        s._kb()
        if s.movie:
            if ST["potato"] or not ST["animated_bg"]:
                s.movie.stop(); s.movie.jumpToFrame(0)
            else:
                s.movie.start()
        s.update()

    def resizeEvent(s, e):
        c = getattr(s.win, "console", None)
        if c is not None and c.isVisible():
            c.setGeometry(s.rect())

    def paintEvent(s, e):
        p = QPainter(s); pot = ST["potato"]
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        w_ = s.window(); r = 0 if (w_.isMaximized() or w_.isFullScreen()) else 26
        clip = QPainterPath(); clip.addRoundedRect(QRectF(s.rect()), r, r); p.setClipPath(clip)
        p.fillRect(s.rect(), QColor("#09050f")); W, H = s.width(), s.height()
        if s.home and s.art:
            for pm, a in ((s.art_old, 1.0), (s.art, s.fade)):
                if pm and not pm.isNull():
                    sc = fit_cover(pm, W, H); p.setOpacity(a); p.save()
                    if ST["animated_bg"] and not pot:
                        z = 1.0 + .05 * (0.5 - 0.5 * math.cos((time.time() - s.t0) * 2 * math.pi / 26))
                        p.translate(W * .62, H / 2); p.scale(z, z); p.translate(-W * .62, -H / 2)
                    p.drawPixmap(-int((sc.width() - W) * .62), -(sc.height() - H) // 2, sc); p.restore()
            p.setOpacity(1.0)
            g = QLinearGradient(0, 0, W * .62, 0)
            g.setColorAt(0, QColor(6, 4, 14, 240)); g.setColorAt(.55, QColor(6, 4, 14, 120)); g.setColorAt(1, QColor(6, 4, 14, 0))
            p.fillRect(s.rect(), g)
            g = QLinearGradient(0, H * .6, 0, H); g.setColorAt(0, QColor(6, 4, 14, 0)); g.setColorAt(1, QColor(6, 4, 14, 215))
            p.fillRect(s.rect(), g)
            g = QLinearGradient(0, 0, 0, 130); g.setColorAt(0, QColor(6, 4, 14, 170)); g.setColorAt(1, QColor(6, 4, 14, 0))
            p.fillRect(s.rect(), g)
        else:
            if s.movie and not pot:
                pm = s.movie.currentPixmap()
                if not pm.isNull():
                    if THEME_DELTA:
                        pm = QPixmap.fromImage(pm.toImage().convertToFormat(QImage.Format.Format_Grayscale8))
                    sc = fit_cover(pm, W, H) if False else pm.scaled(s.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.FastTransformation)
                    p.drawPixmap((W - sc.width()) // 2, (H - sc.height()) // 2, sc)
                    if THEME_DELTA:
                        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
                        p.fillRect(s.rect(), ACC)
                        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            p.fillRect(s.rect(), QColor(9, 5, 15, 130 if (s.movie and not pot) else 0))
            if not pot:
                for cx, cy, rr, a in ((0.12, 0.0, 700, 55), (1.0, 1.0, 650, 45)):
                    g = QRadialGradient(W * cx, H * cy, rr)
                    g.setColorAt(0, QColor(157, 78, 255, a)); g.setColorAt(1, QColor(157, 78, 255, 0))
                    p.fillRect(s.rect(), g)
        p.setClipping(False); p.setPen(QPen(QColor(255, 255, 255, 38), 1)); p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(s.rect()).adjusted(.5, .5, -.5, -.5), r, r)

class Switch(QCheckBox):
    def __init__(s, on=False):
        super().__init__(); s.setChecked(on); s.setFixedSize(46, 26)
        s.setCursor(Qt.CursorShape.PointingHandCursor)
    def hitButton(s, pos):
        return s.rect().contains(pos)
    def paintEvent(s, e):
        p = QPainter(s); p.setRenderHint(QPainter.RenderHint.Antialiasing); p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#9d4eff") if s.isChecked() else QColor(255, 255, 255, 45)); p.drawRoundedRect(s.rect(), 13, 13)
        p.setBrush(QColor("white")); p.drawEllipse(24 if s.isChecked() else 3, 3, 20, 20)

class TitleBar(QWidget):
    def __init__(s, win):
        super().__init__(); s.win = win; s.setFixedHeight(46)
        l = QHBoxLayout(s); l.setContentsMargins(18, 6, 10, 0)
        logo = QLabel("<span style='color:#b36bff;font-size:22px;font-weight:900'>H</span>"
                      "<span style='font-size:12px;font-weight:700;letter-spacing:4px;color:#d9c4f5'>&nbsp;UMBLE</span>")
        logo.setText(themed(logo.text())); l.addWidget(logo); l.addStretch()
        for t, fn, name in (("—", win.showMinimized, "win"), ("▢", s.toggle, "win"), ("✕", win.close, "close")):
            b = QPushButton(t); b.setObjectName("win"); b.clicked.connect(fn)
            if name == "close": b.setObjectName("win"); b.setStyleSheet("")
            l.addWidget(b)
            if name == "close": b.setProperty("class", "close"); b.setObjectName("close")
        s.setStyleSheet("")
    def toggle(s):
        s.win.showNormal() if s.win.isMaximized() else s.win.showMaximized()
    def mousePressEvent(s, e):
        if e.button() == Qt.MouseButton.LeftButton:
            s.win.windowHandle().startSystemMove()
    def mouseDoubleClickEvent(s, e):
        s.toggle()

class Main(QMainWindow):
    _jig = True
    PAGES = ["home", "library", "settings", "stats", "friends"]
    def __init__(s):
        super().__init__()
        s.setWindowFlag(Qt.WindowType.FramelessWindowHint); s.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        s.setAcceptDrops(True); s.setWindowTitle(APP); s.resize(1320, 820); s.setMinimumSize(980, 620)
        s.filter_src = "all"; s.games = []; s._hist = []; s._off = QPoint(0, 0); s.page = "home"
        s.console_on = False; s._auto_console = False; s._manual_off = False
        root = Backdrop(s); s.bg = root; s.setCentralWidget(root)
        outer = QVBoxLayout(root); outer.setContentsMargins(0, 0, 0, 0); outer.setSpacing(0)
        outer.addWidget(TitleBar(s))
        body = QHBoxLayout(); body.setContentsMargins(0, 0, 0, 0); body.setSpacing(0); outer.addLayout(body, 1)

        # slim icon rail
        rail = QWidget(); rail.setFixedWidth(78); rl = QVBoxLayout(rail); rl.setContentsMargins(16, 10, 16, 14); rl.setSpacing(10)
        s.rail = {}; rg = QButtonGroup(s)
        for k, ic, tip in (("home", "⌂", "Home"), ("library", "▦", "Library"), ("friends", "👥", "Friends — play with phones"), ("stats", "▤", "Stats"), ("settings", "⚙", "Settings")):
            b = QPushButton(ic); b.setObjectName("rail"); b.setCheckable(True); b.setToolTip(tip)
            b.clicked.connect(lambda _, k=k: s.go(k)); rg.addButton(b); rl.addWidget(b); s.rail[k] = b
        rl.addStretch()
        cb = QPushButton("🎮"); cb.setObjectName("rail"); cb.setToolTip("Controller / console mode (F11)"); cb.clicked.connect(lambda: s.toggle_console()); rl.addWidget(cb)
        ab = QPushButton("＋"); ab.setObjectName("rail"); ab.setToolTip("Add games")
        def add_menu():
            m = QMenu(s); a1 = m.addAction("＋  Add game (.exe)…"); a2 = m.addAction("📁  Add game folder…"); a3 = m.addAction("⟳  Refresh library")
            r = m.exec(ab.mapToGlobal(QPoint(ab.width() + 6, 0)))
            if r == a1: s.add_manual()
            elif r == a2: s.add_folder()
            elif r == a3: s.populate()
        ab.clicked.connect(add_menu); rl.addWidget(ab); body.addWidget(rail)

        s.stack = QStackedWidget(); s.home = Home(s); s.stack.addWidget(s.home)
        lib = QWidget(); main = QVBoxLayout(lib); main.setContentsMargins(6, 10, 26, 4)
        head = QHBoxLayout()
        tl = QVBoxLayout(); tl.setSpacing(0)
        s.title = QLabel("All Games"); s.title.setStyleSheet("font-size:30px;font-weight:800;color:white")
        s.sub = QLabel(""); s.sub.setStyleSheet("color:#8b6cb8;font-size:12px")
        tl.addWidget(s.title); tl.addWidget(s.sub); head.addLayout(tl); head.addStretch()
        s.sort = QComboBox(); s.sort.addItems(SORTS); s.sort.setCurrentText(ST["sort"]); s.sort.currentTextChanged.connect(s.set_sort); head.addWidget(s.sort)
        s.search = QLineEdit(); s.search.setPlaceholderText("🔍  Search your games…"); s.search.setFixedWidth(280)
        s.search.textChanged.connect(s.apply_filter); head.addWidget(s.search)
        main.addLayout(head)
        s.navs = {}; s.grp = QButtonGroup(s)
        sa = QScrollArea(); sa.setWidgetResizable(True); sa.setFrameShape(QFrame.Shape.NoFrame); sa.setFixedHeight(54)
        sa.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        nw = QWidget(); s.navl = QHBoxLayout(nw); s.navl.setContentsMargins(0, 8, 0, 8); s.navl.setSpacing(8); s.navl.addStretch()
        sa.setWidget(nw); main.addWidget(sa); s.rebuild_nav()
        s.chipbar = QWidget(); s.chipl = QHBoxLayout(s.chipbar); s.chipl.setContentsMargins(0, 2, 0, 2); s.chipl.setSpacing(8); main.addWidget(s.chipbar)
        s.list = QListWidget(); s.list.setViewMode(QListView.ViewMode.IconMode)
        s.list.setItemDelegate(CardDelegate(s.list)); s.list.setMouseTracking(True)
        s.list.setIconSize(QSize(CW, CH)); s.list.setGridSize(QSize(CW + 28, CH + 28))
        s.list.setResizeMode(QListView.ResizeMode.Adjust); s.list.setMovement(QListView.Movement.Static)
        s.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        s.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel); s.list.verticalScrollBar().setSingleStep(24)
        s.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu); s.list.customContextMenuRequested.connect(s.menu)
        s.list.itemActivated.connect(lambda it: s.launch(it.data(Qt.ItemDataRole.UserRole)))
        s.list.entered.connect(s.hover_tick); s.list.clicked.connect(s.on_click)
        for k_, fn in (("F", s.fav_current), ("I", s.details_current), ("P", s.parsec_current)):
            sc_ = QShortcut(QKeySequence(k_), s.list); sc_.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut); sc_.activated.connect(fn)
        main.addWidget(s.list, 1)
        s.stack.addWidget(lib); s.stack.addWidget(s.build_settings()); s.stats = Stats(s); s.stack.addWidget(s.stats); s.friends = FriendsPage(s); s.stack.addWidget(s.friends)
        body.addWidget(s.stack, 1)
        foot = QHBoxLayout(); foot.setContentsMargins(90, 0, 14, 8)
        s.status = QLabel("Drop a game .exe or a folder anywhere on this window to add it")
        s.status.setStyleSheet("color:#8d7ab0;font-size:11px"); foot.addWidget(s.status); foot.addStretch(); foot.addWidget(QSizeGrip(s)); outer.addLayout(foot)

        s.console = ConsoleView(s); s.toast = Toast(s.bg)
        QShortcut(QKeySequence("F11"), s).activated.connect(s.toggle_console)
        s._pt = QTimer(s); s._pt.setSingleShot(True); s._pt.setInterval(500); s._pt.timeout.connect(lambda: s.populate(False))
        bus.cover.connect(s._pt.start); bus.msg.connect(s.status.setText)
        bus.art.connect(s.home.on_art); bus.art.connect(s.console.on_art); bus.sync.connect(s.apply_sync); bus.link.connect(s.on_link)
        bus.meta.connect(lambda: (s.apply_filter(), s.refresh_chips(), s.home.refresh(), s.stats.refresh(), s.list.viewport().update()))
        s.ctl = Controllers(); s.pad_t = 0
        s._padt = QTimer(s); s._padt.timeout.connect(s.poll_pad); s._padt.start(25)
        s._ft = QTimer(s); s._ft.timeout.connect(start_friends); s._ft.start(120000); start_friends()
        s.tray = QSystemTrayIcon(QIcon(h_pixmap(64)), s); s.tray.setToolTip("Humble L")
        s.tray_menu = QMenu(); s.tray_menu.addAction("Open Humble Launcher", s.show_front); s.tray_menu.addAction("Quit", s.quit_app)
        s.tray.setContextMenu(s.tray_menu)
        s.tray.activated.connect(lambda r: s.show_front() if r == QSystemTrayIcon.ActivationReason.Trigger else None)
        s.tray.setVisible(ST["tray"]); QApplication.setQuitOnLastWindowClosed(not ST["tray"])
        s._jig = False; s._quit = False
        s.bg.sync(); s.populate(); s.go("home"); s.update_ctl_label()
        if ST["update_repo"]:
            check_update(False)
        s._st = QTimer(s); s._st.timeout.connect(lambda: ST["sync_folder"] and ST["sync_auto"] and sync_now(False)); s._st.start(300000)
        if ST["sync_folder"] and ST["sync_auto"]: sync_now(False)
        if ST["link_auto"]: s.friends.toggle()

    def go(s, k):
        s.page = k; s.stack.setCurrentIndex(s.PAGES.index(k)); s.rail[k].setChecked(True); s.bg.set_home(k == "home")
        if k == "home": s.home.refresh()
        if k == "stats": s.stats.refresh()
        if k == "friends": s.friends.fill_games(); s.friends.refresh()
        s.refresh_chips()

    # --- drag & drop
    def dragEnterEvent(s, e):
        if e.mimeData().hasUrls(): e.acceptProposedAction()
    def add_exe(s, exe, name):
        c = load_cfg(); m = c.setdefault("manual", [])
        if not any(x["id"] == exe for x in m): m.append(dict(source="manual", id=exe, name=clean_name(name) or name)); save_cfg(c)
    def set_cover_file(s, g, f):
        for old in COVERS.glob(key(g) + ".*"): old.unlink()
        shutil.copy(f, COVERS / (key(g) + Path(f).suffix.lower())); s.populate(False)
    def dropEvent(s, e):
        n = 0
        for u in e.mimeData().urls():
            f = u.toLocalFile()
            if not f: continue
            pth = Path(f)
            if pth.suffix.lower() in IMG_EXT:
                if s.page == "library":
                    it = s.list.itemAt(s.list.viewport().mapFrom(s, e.position().toPoint()))
                    if it: s.set_cover_file(it.data(Qt.ItemDataRole.UserRole), f); n += 1
                continue
            if pth.is_dir():
                subs = [c for c in pth.iterdir() if c.is_dir() and find_exe(c)]
                if len(subs) >= 2:
                    if f not in ST["folders"]: ST["folders"].append(f)
                else:
                    exe = find_exe(pth)
                    if not exe: continue
                    s.add_exe(exe, pth.name)
                n += 1
            elif pth.suffix.lower() == ".exe":
                s.add_exe(f, pth.stem); n += 1
        if n:
            save_settings(); s.populate(); s.status.setText(f"Added {n} item(s) — fetching Steam posters…")

    # --- console / controller mode
    def toggle_console(s):
        s.exit_console(True) if s.console_on else s.enter_console()
    def enter_console(s, auto=False):
        if s.console_on: return
        s.console_on = True; s._auto_console = auto; s._prev_geo = s.geometry()
        if not s.isVisible(): s.show_front()
        if ST["console_fs"]: s.showFullScreen()
        s.console.enter(); s.toast.raise_()
    def exit_console(s, manual=False):
        if not s.console_on: return
        s.console_on = False; s.console.leave()
        if s.isFullScreen():
            s.showNormal(); s.setGeometry(s._prev_geo)
        if manual: s._manual_off = True
    def update_ctl_label(s):
        if hasattr(s, "ctl_label"):
            s.ctl_label.setText("\n".join(f"•  {p['name']}   ({p['kind']})" for p in s.ctl.pads) or "No controllers detected. Plug one in or pair one over Bluetooth.")
    def on_ctl(s, ev):
        n = len(s.ctl.pads); s.update_ctl_label()
        if ev == "connect":
            s.toast.show_msg("Controller Mode is activated", s.ctl.pads[0]["name"] if n == 1 else f"{n} controllers connected")
            s._manual_off = False; s.ctl.rumble(.4, .4, 300)
            if ST["console_auto"]: s.enter_console(True)
        else:
            s.toast.show_msg("Controller disconnected", "Back to desktop layout" if n == 0 else f"{n} controller(s) still connected")
            if n == 0 and s.console_on and s._auto_console: s.exit_console()

    def poll_pad(s):
        if not ST["gamepad"]: return
        new, dx, dy, ev = s.ctl.poll()
        if ev: s.on_ctl(ev)
        if not s.isActiveWindow(): return
        if s.console_on and s.console.remap: s.console.capture(new); return
        rm = {k: ST["remap"].get(k, k) for k in BTN8}; inv = {v: k for k, v in rm.items()}
        new = {inv[n_] for n_ in new if n_ in inv}
        acts = []; now = time.time()
        if (dx or dy) and now - s.pad_t > (.11 if s.console_on else .17):
            s.pad_t = now; acts.append("right" if dx > 0 else "left" if dx < 0 else "down" if dy > 0 else "up")
        acts += [n_ for n_ in BTN8 if n_ in new]
        for a in acts:
            s.console.act(a) if s.console_on else s.pc_act(a)

    def pc_act(s, a):
        if a == "start": s.enter_console(); return
        if a in ("lb", "rb"):
            s.go(s.PAGES[(s.PAGES.index(s.page) + (1 if a == "rb" else -1)) % len(s.PAGES)]); return
        if s.page == "home":
            g = s.home.g
            if a in ("up", "left"): s.home.step(-1)
            elif a in ("down", "right"): s.home.step(1)
            elif a == "a" and g: s.launch(g)
            elif a == "x" and g: s.toggle_fav(g)
            elif a == "y" and g: s.details(g)
        elif s.page == "library":
            send = lambda k_: QApplication.sendEvent(s.list, QKeyEvent(QEvent.Type.KeyPress, k_, Qt.KeyboardModifier.NoModifier))
            if a in ("left", "right", "up", "down"):
                it = s.list.currentItem()
                if not it or it.isHidden():
                    for i in range(s.list.count()):
                        if not s.list.item(i).isHidden(): s.list.setCurrentRow(i); break
                else:
                    send({"left": Qt.Key.Key_Left, "right": Qt.Key.Key_Right, "up": Qt.Key.Key_Up, "down": Qt.Key.Key_Down}[a])
            elif a == "a": send(Qt.Key.Key_Return)
            elif a == "x": s.fav_current()
            elif a == "y": s.details_current()
            elif a == "b": s.search.clear(); s.navs["all"][0].click()

    # --- shake the window -> it jiggles
    def moveEvent(s, e):
        super().moveEvent(e)
        if s._jig or ST["potato"] or not ST["jiggle"]:
            return
        now = time.perf_counter(); p = e.pos()
        s._hist = [h for h in s._hist if now - h[0] < .8] + [(now, p.x(), p.y())]
        for ax in (1, 2):
            d = [v for v in (b[ax] - a[ax] for a, b in zip(s._hist, s._hist[1:])) if abs(v) >= 5]
            if sum(1 for a, b in zip(d, d[1:]) if a * b < 0) >= 2:
                s._hist = []; s.jiggle(); return

    def jiggle(s):
        s._jig = True; s._jt0 = time.perf_counter(); s._off = QPoint(0, 0)
        s._jtimer = QTimer(s); s._jtimer.timeout.connect(s._jstep); s._jtimer.start(10)

    def _jstep(s):
        t = time.perf_counter() - s._jt0; k = math.exp(-t * 2.4) * 52
        off = QPoint(int(math.sin(t * 46) * k), int(math.cos(t * 37) * k * .8))
        s.move(s.pos() - s._off + off); s._off = off
        if t > 1.9:
            s._jtimer.stop(); s.move(s.pos() - s._off); s._off = QPoint(0, 0); s._jig = False

    def parsec(s, g):
        s.launch(g); exe = parsec_exe()
        if exe:
            subprocess.Popen([exe]); s.status.setText(f"{g['name']} is starting — invite your friends from Parsec")
        else:
            webbrowser.open("https://parsec.app/downloads")
            s.status.setText("Parsec not found — opened its download page (or set the path in Settings)")

    def set_opt(s, k, on):
        ST[k] = on; save_settings(); s.bg.sync(); s.list.viewport().update()
        if k == "tray":
            s.tray.setVisible(on); QApplication.setQuitOnLastWindowClosed(not on)

    def build_settings(s):
        w = QWidget(); l = QVBoxLayout(w); l.setContentsMargins(10, 14, 28, 20); l.setSpacing(10)
        t = QLabel("Settings"); t.setStyleSheet("font-size:30px;font-weight:800;color:white"); l.addWidget(t)
        def sec(x):
            q = QLabel(x.upper()); q.setStyleSheet("color:#6f5a94;font-size:11px;font-weight:700;letter-spacing:3px;padding-top:12px"); l.addWidget(q)
        def card():
            f = QFrame(); f.setObjectName("card")
            f.setStyleSheet("#card{background:rgba(20,10,36,0.78);border:1px solid rgba(157,78,255,0.18);border-radius:14px;}")
            h = QHBoxLayout(f); h.setContentsMargins(18, 14, 18, 14); l.addWidget(f); return h
        def label(title, desc):
            v = QVBoxLayout(); v.setSpacing(2)
            a = QLabel(title); a.setStyleSheet("font-size:15px;font-weight:700")
            b = QLabel(desc); b.setStyleSheet("color:#9a80c4;font-size:12px"); b.setWordWrap(True)
            v.addWidget(a); v.addWidget(b); return v
        def toggle(k, title, desc, extra=None):
            h = card(); h.addLayout(label(title, desc), 1); sw = Switch(ST[k])
            sw.toggled.connect(lambda on, k=k: (s.set_opt(k, on), extra(on) if extra else None)); h.addWidget(sw)
        def btns(title, desc, items):
            h = card(); h.addLayout(label(title, desc), 1)
            for text, fn in items:
                b = QPushButton(text); b.setObjectName("ghost"); b.clicked.connect(lambda _, fn=fn: fn()); h.addWidget(b)
        sec("Performance")
        toggle("potato", "🥔  Potato mode", "For older PCs: turns off the animated background, glows, shadows, hover zoom and jiggle, and shortens the intro.")
        toggle("animated_bg", "Animated background", "Play the rain animation behind the launcher.")
        toggle("jiggle", "Window jiggle", "Shake the window by dragging it back and forth and it wobbles.")
        toggle("skip_intro", "Skip intro", "Go straight to your library without the loading screen.")
        sec("Library")
        toggle("auto_posters", "🖼  Auto Steam posters", "Finds Steam posters for games from other stores and folders.")
        btns("📁  Game folders", f"Watching {len(ST['folders'])} folder(s). Every game inside gets added and gets a Steam poster.",
             [("Add folder", s.add_folder), ("Clear", s.clear_folders)])
        btns("🙈  Hidden games", "Bring back games you hid.", [("Unhide all", s.unhide_all)])
        toggle("sounds", "🔊  Sound effects", "Soft sounds on hover and launch.")
        toggle("gamepad", "🎮  Controller support", "Xbox controller: D-pad/stick to move, A play, X favorite, Y details, B back.")
        sec("Controller")
        toggle("console_auto", "🎮  Auto Controller Mode", "When a controller connects, switch to the console-style layout and show “Controller Mode is activated”.")
        toggle("console_fs", "Fullscreen in Controller Mode", "Console layout fills the whole screen. Press F11 any time to switch by hand.")
        h = card(); h.addLayout(label("Button prompts", "Auto picks PlayStation or Xbox symbols from the controller you plug in."), 1)
        gc = QComboBox(); gc.addItems(["Auto", "PlayStation", "Xbox"]); gc.setCurrentText(ST["glyphs"])
        gc.currentTextChanged.connect(lambda x: (ST.__setitem__("glyphs", x), save_settings())); h.addWidget(gc)
        h = card(); s.ctl_label = QLabel(""); s.ctl_label.setStyleSheet("color:#cbb6ee;font-size:12px")
        v_ = QVBoxLayout(); a_ = QLabel("Connected controllers"); a_.setStyleSheet("font-size:15px;font-weight:700"); v_.addWidget(a_); v_.addWidget(s.ctl_label); h.addLayout(v_, 1)
        sec("System")
        toggle("tray", "Minimize to tray", "Closing the window keeps the launcher running in the system tray.")
        toggle("startup", "Start with Windows", "Opens quietly in the tray at sign-in (turn on tray too).", set_startup)
        h = card(); h.addLayout(label("🎨  Accent color", "Restart the launcher to apply."), 1)
        cb = QComboBox(); cb.addItems(list(THEMES)); cb.setCurrentText(ST["theme"])
        cb.currentTextChanged.connect(lambda x: (ST.__setitem__("theme", x), save_settings(), s.status.setText("Accent color saved — restart to apply.")))
        h.addWidget(cb)
        btns("Shortcut: “Humble L”", "Creates a shortcut with the H icon.",
             [("Desktop", lambda: s.shortcut("Desktop")), ("Start menu", lambda: s.shortcut("Programs"))])
        h = card(); h.addLayout(label("👥  Parsec location", "Optional. Leave empty to auto-detect parsecd.exe."), 1)
        pe = QLineEdit(ST["parsec_path"]); pe.setPlaceholderText("Auto-detect"); pe.setFixedWidth(240)
        pe.editingFinished.connect(lambda: (ST.__setitem__("parsec_path", pe.text().strip()), save_settings()))
        bb = QPushButton("Browse"); bb.setObjectName("ghost")
        def pick():
            f, _ = QFileDialog.getOpenFileName(s, "Find parsecd.exe", "", "Programs (*.exe)")
            if f:
                pe.setText(f); pe.editingFinished.emit()
        bb.clicked.connect(pick); h.addWidget(pe); h.addWidget(bb)
        sec("Sound & vibration")
        h = card(); h.addLayout(label("🔔  Sound pack", "Pick the style of the hover, select and launch sounds."), 1)
        sp = QComboBox(); sp.addItems(list(PACKS)); sp.setCurrentText(ST["sound_pack"])
        sp.currentTextChanged.connect(lambda x: (ST.__setitem__("sound_pack", x), save_settings(), play("launch.wav"))); h.addWidget(sp)
        toggle("rumble", "📳  Controller vibration", "A short rumble when a controller connects and when you launch a game.")
        btns("Remap controller buttons", "Choose which button does what. In Controller Mode, open the Settings tab to remap by pressing buttons.",
             [("Remap…", s.remap_dialog), ("Reset", s.reset_map)])
        sec("Profiles & sync")
        h = card(); h.addLayout(label("👤  Profile", "Each profile keeps its own favorites, playtime, collections and notes. Click your name on Home to switch."), 1)
        pc = QComboBox(); pc.addItems(profiles()); pc.setCurrentText(ST["profile"]); pc.activated.connect(lambda i: s.set_profile(pc.itemText(i)))
        nb = QPushButton("New"); nb.setObjectName("ghost"); nb.clicked.connect(s.new_profile); h.addWidget(pc); h.addWidget(nb)
        h = card(); h.addLayout(label("☁  Sync folder", "Choose a folder inside OneDrive, Dropbox or Google Drive. Favorites, playtime and covers then follow you to other PCs."), 1)
        se = QLineEdit(ST["sync_folder"]); se.setPlaceholderText("No folder chosen"); se.setReadOnly(True); se.setFixedWidth(190)
        def pick_sync():
            d_ = QFileDialog.getExistingDirectory(s, "Choose a sync folder")
            if d_: ST["sync_folder"] = d_; save_settings(); se.setText(d_); sync_now()
        sb_ = QPushButton("Choose"); sb_.setObjectName("ghost"); sb_.clicked.connect(pick_sync)
        sn = QPushButton("Sync now"); sn.setObjectName("ghost"); sn.clicked.connect(lambda: sync_now(True)); h.addWidget(se); h.addWidget(sb_); h.addWidget(sn)
        sec("Online features")
        def field(title, desc, k, ph, w_=230):
            h = card(); h.addLayout(label(title, desc), 1); e = QLineEdit(ST[k]); e.setPlaceholderText(ph); e.setFixedWidth(w_)
            e.editingFinished.connect(lambda: (ST.__setitem__(k, e.text().strip()), save_settings(), start_friends())); h.addWidget(e)
        field("Steam Web API key", "Optional. Shows your online Steam friends on the Home screen (profile must be public).", "steam_key", "API key")
        field("Your SteamID64", "The 17-digit number from your Steam profile URL.", "steam_id", "7656119…")
        field("SteamGridDB API key", "Optional. Finds extra posters and banners for games Steam doesn't have.", "sgdb_key", "API key")
        btns("Error log", "If something breaks, send me the file in this folder.", [("Open folder", lambda: os.startfile(DATA))])
        sec("Data")
        btns("Backup & restore", "Save or load your settings, favorites, collections, playtime and covers.",
             [("Backup", s.do_backup), ("Restore", s.do_restore)])
        h = card(); h.addLayout(label("Updates", f"Version {VERSION}. Enter a GitHub repo (user/name) to check for new releases."), 1)
        ue = QLineEdit(ST["update_repo"]); ue.setPlaceholderText("user/HumbleLauncher"); ue.setFixedWidth(200)
        ue.editingFinished.connect(lambda: (ST.__setitem__("update_repo", ue.text().strip()), save_settings()))
        ub = QPushButton("Check"); ub.setObjectName("ghost"); ub.clicked.connect(lambda: (ST.__setitem__("update_repo", ue.text().strip()), save_settings(), check_update(True)))
        h.addWidget(ue); h.addWidget(ub)
        l.addStretch(); sa = QScrollArea(); sa.setWidgetResizable(True); sa.setFrameShape(QFrame.Shape.NoFrame); sa.setWidget(w)
        return sa

    def on_click(s, idx):
        pos = s.list.viewport().mapFromGlobal(QCursor.pos()); rect = s.list.visualRect(idx)
        g = idx.data(Qt.ItemDataRole.UserRole)
        c = star_center(rect)
        if math.hypot(pos.x() - c.x(), pos.y() - c.y()) < 16:
            s.toggle_fav(g); return
        c = play_center(rect)
        if math.hypot(pos.x() - c.x(), pos.y() - c.y()) < 32:
            s.launch(g)

    def cur(s):
        it = s.list.currentItem()
        return it.data(Qt.ItemDataRole.UserRole) if it and not it.isHidden() else None
    def fav_current(s):
        g = s.cur(); g and s.toggle_fav(g)
    def details_current(s):
        g = s.cur(); g and s.details(g)
    def parsec_current(s):
        g = s.cur(); g and is_mp(g) and s.parsec(g)

    def toggle_fav(s, g):
        k = key(g); f = ST["favorites"]
        f.remove(k) if k in f else f.append(k)
        save_settings(); s.apply_filter(); s.list.viewport().update()

    def details(s, g):
        Detail(s, g).exec(); s.list.viewport().update(); s.refresh_chips()

    def hover_tick(s, idx):
        now = time.perf_counter()
        if now - getattr(s, "_ht", 0) > .08:
            s._ht = now; play("tick.wav")

    def set_sort(s, t):
        ST["sort"] = t; save_settings(); s.populate(False)

    # --- sidebar
    def rebuild_nav(s):
        for b, _ in list(s.navs.values()):
            s.grp.removeButton(b); s.navl.removeWidget(b); b.deleteLater()
        s.navs = {}
        items = [("all", "All"), ("fav", "★ Favorites"), ("recent", "Recently played"), ("steam", "Steam"), ("epic", "Epic"), ("gog", "GOG"),
                 ("xbox", "Xbox"), ("ea", "EA"), ("ubi", "Ubisoft"), ("bnet", "Battle.net"), ("rock", "Rockstar"), ("amz", "Amazon"),
                 ("itch", "itch.io"), ("manual", "Custom"), ("multi", "Multiplayer")] + [("col:" + n, "📁 " + n) for n in ST["collections"]]
        for i, (k, label) in enumerate(items):
            b = QPushButton(label); b.setObjectName("pill"); b.setCheckable(True)
            b.clicked.connect(lambda _, k=k: s.set_src(k)); s.grp.addButton(b); s.navl.insertWidget(i, b); s.navs[k] = (b, label)
            if k.startswith("col:"):
                b.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
                b.customContextMenuRequested.connect(lambda _, k=k: s.col_menu(k))
        if s.filter_src not in s.navs: s.filter_src = "all"
        s.navs[s.filter_src][0].setChecked(True)

    def col_menu(s, k):
        n = k[4:]; m = QMenu(s); pin = m.addAction("📌  Unpin from Home" if n in ST["pinned"] else "📌  Pin to Home"); d = m.addAction("🗑  Delete collection")
        r = m.exec(QCursor.pos())
        if r == pin:
            (ST["pinned"].remove(n) if n in ST["pinned"] else ST["pinned"].append(n)); save_settings(); s.home.refresh()
            if s.console_on: s.console.reload()
        elif r == d:
            ST["collections"].pop(n, None); ST["pinned"] = [x for x in ST["pinned"] if x != n]; save_settings()
            if s.filter_src == k: s.filter_src = "all"
            s.rebuild_nav(); s.apply_filter(); s.home.set_mode(None)

    def set_src(s, k):
        old = s.filter_src; s.filter_src = k; s.title.setText(s.navs[k][1] if k in s.navs else "All")
        if "recent" in (old, k): s.populate(False)
        else: s.apply_filter()
        s.refresh_chips()

    def populate(s, refresh=True):
        if refresh or not s.games:
            s.games = all_games()
        sb = s.list.verticalScrollBar().value(); s.list.clear()
        for g in sort_games(s.games, ST["sort"], s.filter_src):
            it = QListWidgetItem(make_icon(g), g["name"]); it.setData(Qt.ItemDataRole.UserRole, g); s.list.addItem(it)
        if refresh:
            fetch_mp(s.games)
        s.apply_filter(); s.refresh_chips()
        if hasattr(s, 'home'): s.home.refresh(); s.stats.refresh()
        if s.console_on: s.console.reload()
        QTimer.singleShot(0, lambda: s.list.verticalScrollBar().setValue(sb))

    def apply_filter(s, *_):
        txt = s.search.text().lower(); n = 0; f = s.filter_src
        counts = {k: 0 for k in s.navs}
        for i in range(s.list.count()):
            it = s.list.item(i); g = it.data(Qt.ItemDataRole.UserRole); k = key(g)
            flags = {"all": True, g["source"]: True, "multi": is_mp(g), "fav": k in ST["favorites"], "recent": k in ST["plays"]}
            for cn, ks in ST["collections"].items():
                flags["col:" + cn] = k in ks
            for fk, v in flags.items():
                if v and fk in counts:
                    counts[fk] += 1
            ok = txt in g["name"].lower() and (f == "settings" or flags.get(f, False))
            it.setHidden(not ok); n += ok
        for k, (b, label) in s.navs.items():
            if k != "settings":
                b.setText(f"{label}  {counts.get(k, 0)}")
                b.setVisible(counts.get(k, 0) > 0 or k in ALWAYS or k.startswith("col:"))
        s.sub.setText(f"{n} game{'s' if n != 1 else ''}")

    def refresh_chips(s):
        while s.chipl.count():
            w = s.chipl.takeAt(0).widget()
            if w:
                w.deleteLater()
        rec = sorted((g for g in s.games if ST["plays"].get(key(g), {}).get("last")),
                     key=lambda g: -ST["plays"][key(g)]["last"])[:5]
        s.chipbar.setVisible(bool(rec) and s.page == "library")
        if not rec:
            return
        lab = QLabel("CONTINUE PLAYING"); lab.setStyleSheet("color:#6f5a94;font-size:10px;font-weight:700;letter-spacing:2px")
        s.chipl.addWidget(lab)
        for g in rec:
            b = QPushButton("▶  " + g["name"][:26]); b.setObjectName("chip"); b.clicked.connect(lambda _, g=g: s.launch(g)); s.chipl.addWidget(b)
        s.chipl.addStretch()

    # --- launching
    def launch(s, g):
        try:
            o = ST["launch"].get(key(g), {}); args = o.get("args", "").strip()
            if g["source"] == "steam":
                os.startfile(f"steam://run/{g['id']}//{urllib.parse.quote(args, safe='-=')}/" if args else f"steam://rungameid/{g['id']}")
            elif g.get("uri"):
                os.startfile(g["uri"])
            else:
                exe = g.get("exe") or g["id"]; d = g.get("dir"); cwd = d if d and Path(d).is_dir() else str(Path(exe).parent)
                if o.get("admin"): ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, args, cwd, 1)
                else: subprocess.Popen([exe] + (shlex.split(args, posix=False) if args else []), cwd=cwd, env=clean_env())
            ST["plays"].setdefault(key(g), {"secs": 0})["last"] = time.time(); save_settings()
            for t in ST["tools"].get(key(g), []):
                try: os.startfile(t)
                except Exception: pass
            if getattr(s, "ctl", None): s.ctl.rumble(.6, .6, 220)
            track(g); play("launch.wav"); s.status.setText(f"Launching {g['name']}…"); s.refresh_chips()
        except Exception as ex:
            s.status.setText(f"Couldn't launch: {ex}")

    def launch_opts(s, g):
        d = QDialog(s); d.setWindowTitle("Launch options — " + g["name"]); d.setFixedWidth(520)
        l = QVBoxLayout(d); l.setContentsMargins(22, 20, 22, 20); l.setSpacing(12); o = ST["launch"].get(key(g), {})
        l.addWidget(QLabel("Launch arguments (e.g. -windowed -novid)")); ae = QLineEdit(o.get("args", "")); l.addWidget(ae)
        row = QHBoxLayout(); row.addWidget(QLabel("Run as administrator (not for Epic/Xbox/Ubisoft launches)")); row.addStretch()
        sw = Switch(o.get("admin", False)); row.addWidget(sw); l.addLayout(row)
        bb = QHBoxLayout(); bb.addStretch(); ok = QPushButton("Save"); ok.setObjectName("primary"); ca = QPushButton("Cancel"); ca.setObjectName("ghost")
        bb.addWidget(ca); bb.addWidget(ok); l.addLayout(bb); ok.clicked.connect(d.accept); ca.clicked.connect(d.reject)
        if d.exec():
            ST["launch"][key(g)] = {"args": ae.text().strip(), "admin": sw.isChecked()}; save_settings(); s.status.setText("Launch options saved.")

    def menu(s, pos):
        it = s.list.itemAt(pos)
        if not it:
            return
        g = it.data(Qt.ItemDataRole.UserRole); k = key(g); m = QMenu(s); A = {}
        def add(label, fn, parent=None):
            a = (parent or m).addAction(label); A[a] = fn
        add("▶  Play", lambda: s.launch(g))
        if is_mp(g):
            add("👥  Play with friends (Parsec)", lambda: s.parsec(g))
        add("ℹ  Details", lambda: s.details(g))
        add("⚙  Launch options…", lambda: s.launch_opts(g))
        add("📱  Play with phone friends…", lambda: s.friends_host(g))
        add("🧩  Attach a tool / mod manager…", lambda: s.attach_tool(g))
        if ST["tools"].get(k): add("🧩  Remove attached tools", lambda: s.clear_tools(g))
        add("☆  Remove favorite" if k in ST["favorites"] else "★  Add to favorites", lambda: s.toggle_fav(g))
        cm = m.addMenu("📁  Add to collection")
        for n in ST["collections"]:
            add(n, lambda n=n: s.to_collection(n, g), cm)
        add("＋  New collection…", lambda: s.new_collection(g), cm)
        if s.filter_src.startswith("col:"):
            add("Remove from this collection", lambda: s.from_collection(s.filter_src[4:], g))
        m.addSeparator()
        add("🖼  Set custom cover…", lambda: s.set_cover(g)); add("🔎  Find Steam poster", lambda: s.find_poster(g))
        add("↺  Reset cover", lambda: s.reset_cover(g))
        add("👥  Unmark as multiplayer" if is_mp(g) else "👥  Mark as multiplayer", lambda: s.toggle_mp(g))
        m.addSeparator()
        if g["source"] == "manual" and not g.get("folder"):
            add("🗑  Remove from launcher", lambda: s.remove_manual(g))
        add("🙈  Hide game", lambda: s.hide_game(g))
        r = m.exec(s.list.mapToGlobal(pos))
        if r in A:
            A[r]()

    def set_cover(s, g):
        f, _ = QFileDialog.getOpenFileName(s, "Choose cover", "", "Images (*.png *.jpg *.jpeg *.webp *.bmp)")
        if f:
            for old in COVERS.glob(key(g) + ".*"): old.unlink()
            shutil.copy(f, COVERS / (key(g) + Path(f).suffix.lower())); s.populate(False)
    def reset_cover(s, g):
        for old in COVERS.glob(key(g) + ".*"): old.unlink()
        s.populate(False)
    def find_poster(s, g):
        (CACHE / f"{key(g)}.jpg").unlink(missing_ok=True); _tried.discard(key(g)); MATCH.pop(g["name"].lower(), None)
        for old in COVERS.glob(key(g) + ".*"): old.unlink()
        request_poster(g, True); s.status.setText("Searching Steam for a poster…"); s.populate(False)
    def toggle_mp(s, g):
        ST["mp"][key(g)] = not is_mp(g); save_settings(); s.apply_filter(); s.list.viewport().update()
    def remove_manual(s, g):
        c = load_cfg(); c["manual"] = [x for x in c.get("manual", []) if x["id"] != g["id"]]; save_cfg(c); s.populate()
    def hide_game(s, g):
        ST["hidden"].append(key(g)); save_settings(); s.populate()
    def unhide_all(s):
        ST["hidden"].clear(); save_settings(); s.populate()
    def to_collection(s, n, g):
        l_ = ST["collections"].setdefault(n, [])
        if key(g) not in l_: l_.append(key(g))
        save_settings(); s.apply_filter()
    def from_collection(s, n, g):
        l_ = ST["collections"].get(n, [])
        if key(g) in l_: l_.remove(key(g))
        save_settings(); s.apply_filter()
    def new_collection(s, g):
        n, ok = QInputDialog.getText(s, "New collection", "Collection name:"); n = n.strip()
        if ok and n:
            ST["collections"].setdefault(n, []); s.to_collection(n, g); s.rebuild_nav(); s.apply_filter()

    def add_folder(s):
        d = QFileDialog.getExistingDirectory(s, "Choose a folder that contains your games")
        if d and d not in ST["folders"]:
            ST["folders"].append(d); save_settings(); s.status.setText("Scanning folder and fetching Steam posters…"); s.populate()
    def clear_folders(s):
        ST["folders"].clear(); save_settings(); s.populate()

    def shortcut(s, where):
        try:
            make_shortcut(where); s.status.setText(f"Created the “Humble L” shortcut ({'on your desktop' if where == 'Desktop' else 'in the Start menu'}).")
        except Exception as ex:
            s.status.setText(f"Couldn't create shortcut: {ex}")
    def do_backup(s):
        f, _ = QFileDialog.getSaveFileName(s, "Save backup", "HumbleLauncher-backup.zip", "Zip (*.zip)")
        if f: backup(f); s.status.setText("Backup saved.")
    def do_restore(s):
        f, _ = QFileDialog.getOpenFileName(s, "Restore backup", "", "Zip (*.zip)")
        if f: restore(f); s.rebuild_nav(); s.populate(); s.status.setText("Backup restored.")

    # --- tray + controller
    def show_front(s):
        s.show(); s.showNormal(); s.activateWindow()
    def quit_app(s):
        s._quit = True; QApplication.quit()
    def closeEvent(s, e):
        if ST["tray"] and not s._quit:
            e.ignore(); s.hide()
        else:
            link.stop(); e.accept()

    # --- phone link
    def on_link(s):
        while link.events:
            t, sub = link.events.pop(0); s.toast.show_msg(t, sub)
        s.friends.refresh()
    def friends_host(s, g):
        s.go("friends"); s.friends.fill_games(); s.friends.games.setCurrentText(("👥 " if is_mp(g) else "") + g["name"])
        s.status.setText("Press “Launch game and host” when you're ready — friends scan the QR code to join.")

    # --- tools, profiles, sync, remap, welcome
    def attach_tool(s, g):
        f, _ = QFileDialog.getOpenFileName(s, "Choose a tool, mod manager or script to start with this game", "", "Programs (*.exe *.bat *.cmd *.lnk)")
        if f: ST["tools"].setdefault(key(g), []).append(f); save_settings(); s.status.setText("Tool attached — it starts together with the game.")
    def clear_tools(s, g):
        ST["tools"].pop(key(g), None); save_settings(); s.status.setText("Attached tools removed.")
    def profile_menu(s):
        m = QMenu(s); A = {}
        for n in profiles():
            A[m.addAction(("✓  " if n == ST["profile"] else "      ") + n)] = lambda n=n: s.set_profile(n)
        m.addSeparator(); A[m.addAction("＋  New profile…")] = s.new_profile
        if len(profiles()) > 1: A[m.addAction("🗑  Delete this profile")] = s.del_profile
        r = m.exec(QCursor.pos())
        if r in A: A[r]()
    def set_profile(s, n):
        switch_profile(n); s.apply_profile()
    def apply_profile(s):
        s.rebuild_nav(); s.populate(); s.home.set_mode(None); s.status.setText(f"Profile: {ST['profile']}")
    def new_profile(s):
        n, ok = QInputDialog.getText(s, "New profile", "Profile name:"); n = n.strip()
        if ok and n: switch_profile(n); s.apply_profile()
    def del_profile(s):
        cur = ST["profile"]; others = [x for x in profiles() if x != cur]
        if others: switch_profile(others[0]); delete_profile(cur); s.apply_profile()
    def apply_sync(s):
        m = _SYNC.get("merged", {}).get(ST["profile"])
        if m:
            for k in PROFILE_KEYS:
                if k in m: ST[k] = m[k]
            save_settings(); s.populate(False); s.home.refresh()
    def reset_map(s):
        ST["remap"] = {}; save_settings(); s.status.setText("Button mapping reset.")
    def remap_dialog(s):
        d = QDialog(s); d.setWindowTitle("Remap controller buttons"); d.setFixedWidth(460); l = QVBoxLayout(d); l.setContentsMargins(22, 20, 22, 20); l.setSpacing(10)
        st = glyph_style(s); cbs = {}
        def refresh():
            rm = {k: ST["remap"].get(k, k) for k in BTN8}
            for lg, cb in cbs.items(): cb.blockSignals(True); cb.setCurrentIndex(BTN8.index(rm[lg])); cb.blockSignals(False)
        for lg, nm in ConsoleView.LOGICAL:
            r = QHBoxLayout(); r.addWidget(QLabel(nm)); r.addStretch(); cb = QComboBox()
            for ph in BTN8: cb.addItem(btn_name(ph, st), ph)
            cb.activated.connect(lambda i, lg=lg, cb=cb: (set_map(lg, cb.itemData(i)), refresh())); cbs[lg] = cb; r.addWidget(cb); l.addLayout(r)
        refresh(); ok = QPushButton("Done"); ok.setObjectName("primary"); ok.clicked.connect(d.accept); l.addWidget(ok); d.exec()
    def welcome(s):
        if ST["welcome_done"]: return
        d = QDialog(s); d.setWindowTitle("Welcome"); d.setFixedWidth(560); l = QVBoxLayout(d); l.setContentsMargins(26, 24, 26, 22); l.setSpacing(12)
        t = QLabel(themed("Welcome to <span style='color:#b36bff'>Humble Launcher</span>")); t.setStyleSheet("font-size:24px;font-weight:800;color:white")
        sub = QLabel("A few quick choices. You can change all of them later in Settings."); sub.setStyleSheet("color:#9a80c4"); l.addWidget(t); l.addWidget(sub)
        sw = {}
        for k, title in (("potato", "My PC is older (Potato mode)"), ("sounds", "Sound effects"), ("animated_bg", "Animated backgrounds"),
                         ("console_auto", "Switch to Controller Mode when a controller connects")):
            r = QHBoxLayout(); r.addWidget(QLabel(title)); r.addStretch(); w_ = Switch(ST[k]); sw[k] = w_; r.addWidget(w_); l.addLayout(r)
        r = QHBoxLayout(); r.addWidget(QLabel("Accent color (applies after a restart)")); r.addStretch(); cb = QComboBox(); cb.addItems(list(THEMES)); cb.setCurrentText(ST["theme"]); r.addWidget(cb); l.addLayout(r)
        fb = QPushButton("📁  Add a folder of games…"); fb.setObjectName("ghost"); fb.clicked.connect(s.add_folder); l.addWidget(fb)
        go = QPushButton("Let's go"); go.setObjectName("primary"); go.clicked.connect(d.accept); l.addWidget(go); d.exec()
        for k, w_ in sw.items(): ST[k] = w_.isChecked()
        ST["theme"] = cb.currentText(); ST["welcome_done"] = True; save_settings(); s.bg.sync()

    def add_manual(s):
        f, _ = QFileDialog.getOpenFileName(s, "Choose game .exe", "", "Programs (*.exe)")
        if f:
            c = load_cfg(); c.setdefault("manual", []).append(dict(source="manual", id=f, name=Path(f).stem))
            save_cfg(c); s.populate()

def main():
    app = QApplication(sys.argv)
    if "--make-icon" in sys.argv:
        make_ico(Path("HumbleLauncher.ico")); return
    app.setWindowIcon(QIcon(h_pixmap(256))); app.setStyleSheet(themed(QSS))
    make_sounds()
    win = Main()
    def show_main():
        win.setWindowOpacity(0); win.show(); QTimer.singleShot(900, win.welcome)
        win._fade = QPropertyAnimation(win, b"windowOpacity", win); win._fade.setDuration(300)
        win._fade.setStartValue(0); win._fade.setEndValue(1); win._fade.start()
    if "--minimized" in sys.argv and ST["tray"]:
        pass
    elif ST["skip_intro"]:
        win.show(); QTimer.singleShot(900, win.welcome)
    else:
        sp = Splash(); sp.done.connect(show_main); sp.show()
    sys.exit(app.exec())

if __name__ == "__main__":
    main()
