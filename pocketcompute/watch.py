"""PocketCompute Watch: a small desktop window that runs the server and shows what the phones add.

- Opening the window starts the PocketCompute server; quitting it (× or the menu) stops the server.
- Shows: server running, which phones are connected, CPU use of PC and phones, phone temperature,
  how much of the work the phones did, and the time saved.
- "Charts" opens the full dashboard in its own window (not a browser).
- Right-click: pin on top, send to back, language (日本語 / English), color theme, quit.

Start: double-click start.vbs (no console), or `python -m pocketcompute watch`.
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon, QWidget

from . import adb
from . import server as srv

STATUS_URL = f"http://127.0.0.1:{srv.HTTP_PORT}/api/status"

STATE_DIR = Path.home() / ".pocketcompute"
STATE = STATE_DIR / "watch_state.json"


def c(hex_: str, a: int = 255) -> QColor:
    q = QColor(hex_)
    q.setAlpha(a)
    return q


# ---- color themes (same family as llm-usage-watch) ----
# pc / phone: identity colors of the two kinds of device; ok / mid / high: temperature levels
THEMES = {
    "midnight": {
        "name": {"ja": "ミッドナイト", "en": "Midnight"}, "dark": True,
        "bg": c("#12141c", 238), "bg2": None, "edge": c("#ffffff", 30), "ink": c("#eceff5"), "ink2": c("#929aac"),
        "track": c("#ffffff", 24), "ok": c("#40d6b2"), "mid": c("#ffbe50"), "high": c("#ff5c5c"),
        "pc": c("#6ea0ff"), "phone": c("#ff7d46"),
        "radius": 14, "bar": 5, "glow": False, "font": "Yu Gothic UI",
    },
    "light": {
        "name": {"ja": "ライト", "en": "Light"}, "dark": False,
        "bg": c("#fbfbfd", 245), "bg2": None, "edge": c("#000000", 28), "ink": c("#1d2230"), "ink2": c("#6b7385"),
        "track": c("#000000", 18), "ok": c("#1f9d7a"), "mid": c("#d98a00"), "high": c("#d93a3a"),
        "pc": c("#3a6fd8"), "phone": c("#e2602a"),
        "radius": 14, "bar": 5, "glow": False, "font": "Yu Gothic UI",
    },
    "neon": {
        "name": {"ja": "ネオン", "en": "Neon"}, "dark": True,
        "bg": c("#0a0614", 245), "bg2": c("#1a0b2e", 245), "edge": c("#ff2bd6", 90), "ink": c("#f5f0ff"), "ink2": c("#a990c9"),
        "track": c("#ffffff", 20), "ok": c("#00f0ff"), "mid": c("#ffe600"), "high": c("#ff2b6e"),
        "pc": c("#00f0ff"), "phone": c("#ff2bd6"),
        "radius": 6, "bar": 4, "glow": True, "font": "Yu Gothic UI",
    },
    "forest": {
        "name": {"ja": "フォレスト", "en": "Forest"}, "dark": True,
        "bg": c("#13201a", 240), "bg2": c("#0d1712", 240), "edge": c("#a8d5ba", 40), "ink": c("#e8f2ea"), "ink2": c("#8fa99a"),
        "track": c("#ffffff", 22), "ok": c("#8fd694"), "mid": c("#e6c35c"), "high": c("#e8735a"),
        "pc": c("#7fb3d5"), "phone": c("#e0915a"),
        "radius": 18, "bar": 6, "glow": False, "font": "Yu Gothic UI",
    },
    "sakura": {
        "name": {"ja": "さくら", "en": "Sakura"}, "dark": False,
        "bg": c("#fff5f7", 245), "bg2": c("#ffe9ef", 245), "edge": c("#d16a8a", 50), "ink": c("#4a2633"), "ink2": c("#9a6b7a"),
        "track": c("#d16a8a", 28), "ok": c("#6fb37a"), "mid": c("#e39a3b"), "high": c("#c62f4f"),
        "pc": c("#8c7ae6"), "phone": c("#e0679a"),
        "radius": 20, "bar": 6, "glow": False, "font": "Yu Gothic UI",
    },
    "terminal": {
        "name": {"ja": "ターミナル", "en": "Terminal"}, "dark": True,
        "bg": c("#050805", 245), "bg2": None, "edge": c("#33ff66", 70), "ink": c("#b8ffc8"), "ink2": c("#4fa863"),
        "track": c("#33ff66", 26), "ok": c("#33ff66"), "mid": c("#e6ff33"), "high": c("#ff4f33"),
        "pc": c("#33ff66"), "phone": c("#b8ffc8"),
        "radius": 2, "bar": 4, "glow": True, "font": "Consolas",
    },
}

TEXT = {
    "ja": {
        "title": "PocketCompute", "running": "動作中", "starting": "起動中…", "remote": "別のサーバーを表示中",
        "failed": "サーバーを起動できません", "no_phone": "スマホ未接続・USB でつなぐと参加します",
        "phones": "スマホ {}台が参加中", "pc": "PC", "threads": "{}スレッド", "tasks": "{}件",
        "offline": "未接続", "effect": "効果", "share": "スマホの分担", "saved": "短縮した時間",
        "saved_sub": "PC だけで回した場合と比べて", "idle": "待機中", "job": "実行中 {} {}/{}", "total": "合計 {}件",
        "pin": "固定", "back": "裏へ", "graph": "グラフ",
        "m_front": "前に出す", "m_pin": "いつも手前に固定", "m_back": "いちばん裏へ送る", "m_min": "最小化",
        "m_graph": "グラフを開く", "m_lang": "言葉 / Language", "m_theme": "色のテーマ", "m_quit": "終了（サーバーも止める）",
        "charts": "PocketCompute グラフ",
        "h": "{}時間{}分", "m": "{}分{}秒", "s": "{:.1f}秒",
    },
    "en": {
        "title": "PocketCompute", "running": "running", "starting": "starting…", "remote": "watching another server",
        "failed": "server could not start", "no_phone": "no phone · plug one in via USB",
        "phones": "{} phone(s) helping", "pc": "PC", "threads": "{} threads", "tasks": "{} tasks",
        "offline": "not connected", "effect": "Impact", "share": "Done by phones", "saved": "Time saved",
        "saved_sub": "vs. the PC alone", "idle": "idle", "job": "running {} {}/{}", "total": "{} tasks total",
        "pin": "Pin", "back": "Back", "graph": "Charts",
        "m_front": "Bring to front", "m_pin": "Always on top", "m_back": "Send to back", "m_min": "Minimize",
        "m_graph": "Open charts", "m_lang": "言葉 / Language", "m_theme": "Theme", "m_quit": "Quit (stops the server)",
        "charts": "PocketCompute charts",
        "h": "{}h {}m", "m": "{}m {}s", "s": "{:.1f}s",
    },
}

user32 = ctypes.windll.user32 if os.name == "nt" else None
HWND_BOTTOM = 1
SWP_FLAGS = 0x0001 | 0x0002 | 0x0010


def load_json(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def draw_phone(p: QPainter, r: QRectF, body: QColor, screen: QColor) -> None:
    """A small rounded phone: the app's mark (icon and title)."""
    p.setPen(Qt.NoPen)
    p.setBrush(body)
    rad = r.width() * 0.22
    p.drawRoundedRect(r, rad, rad)
    inner = r.adjusted(r.width() * 0.16, r.height() * 0.12, -r.width() * 0.16, -r.height() * 0.2)
    p.setBrush(screen)
    p.drawRoundedRect(inner, rad * 0.45, rad * 0.45)
    p.setBrush(body.lighter(170) if body.lightness() < 128 else screen)
    d = r.width() * 0.14
    p.drawEllipse(QPointF(r.center().x(), r.bottom() - r.height() * 0.1), d / 2, d / 2)


def make_icon(color: QColor) -> QIcon:
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 256):
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        w = size * 0.62
        draw_phone(p, QRectF((size - w) / 2, size * 0.04, w, size * 0.92), color, QColor(255, 255, 255, 235))
        p.end()
        icon.addPixmap(pm)
    return icon


class ChartsWindow(QWidget):
    """The full dashboard (dashboard.html) in its own window, rendered by Qt WebEngine."""
    closed = Signal()

    def __init__(self, title: str, dark: bool):
        super().__init__()
        from PySide6.QtWebEngineWidgets import QWebEngineView  # loaded only when needed (heavy)
        from PySide6.QtWidgets import QVBoxLayout
        self.setWindowTitle(title)
        self.resize(1180, 860)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.view = QWebEngineView(self)
        lay.addWidget(self.view)
        self.view.load(QUrl(f"http://127.0.0.1:{srv.HTTP_PORT}/?theme={'dark' if dark else 'light'}"))

    def closeEvent(self, e):
        self.view.setUrl(QUrl("about:blank"))  # ends the live update stream
        self.closed.emit()
        super().closeEvent(e)


class Watch(QWidget):
    W = 276
    PAD = 14

    def __init__(self, server_proc: subprocess.Popen | None):
        super().__init__()
        # the server runs in its own process, so a busy window (e.g. opening charts) never stalls the work.
        # None = a server was already running; this window only shows it
        self.server_proc = server_proc
        self.state = load_json(STATE, {})
        self.state.setdefault("pinned", False)
        self.state.setdefault("lang", "ja")
        self.state.setdefault("theme", "midnight")
        self.snap: dict | None = None
        self.drag: QPoint | None = None
        self.buttons: dict[str, QRectF] = {}
        self.hover: str | None = None
        self.charts: subprocess.Popen | None = None  # the charts window process
        self.H = 200
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.apply_flags()
        self.resize(self.W, self.H)
        if self.state.get("pos"):
            self.move(*self.state["pos"])
        else:
            g = QApplication.primaryScreen().availableGeometry()
            self.move(g.right() - self.W - 20, g.bottom() - 320)
        self.tray = QSystemTrayIcon(self)
        self.tray.activated.connect(self.tray_clicked)
        self.tray.show()
        self.apply_look()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)
        self.refresh()

    # ---- theme and words ----
    @property
    def th(self):
        return THEMES.get(self.state["theme"], THEMES["midnight"])

    def t(self, key, *a):
        s = TEXT.get(self.state["lang"], TEXT["ja"])[key]
        return s.format(*a) if a else s

    def human(self, sec: float) -> str:
        if sec < 60:
            return self.t("s", sec)
        if sec < 3600:
            return self.t("m", int(sec // 60), int(sec % 60))
        return self.t("h", int(sec // 3600), int(sec % 3600 // 60))

    def temp_color(self, t: float | None) -> QColor:
        th = self.th
        if t is None:
            return th["ink2"]
        return th["ok"] if t < 45 else th["mid"] if t < 55 else th["high"]

    def apply_look(self):
        self.setWindowTitle(self.t("title"))
        self.tray.setToolTip(self.t("title"))
        self.tray.setContextMenu(self.build_menu())
        self.update_icons()
        self.update()

    def update_icons(self):
        phones = [d for d in (self.snap or {}).get("devices", []) if d["kind"] == "phone" and d["connected"]]
        icon = make_icon(self.th["phone"] if phones else self.th["ink2"])
        self.tray.setIcon(icon)
        self.setWindowIcon(icon)

    def set_lang(self, lang):
        self.state["lang"] = lang
        self.save_state()
        self.apply_look()

    def set_theme(self, key):
        self.state["theme"] = key
        self.save_state()
        self.apply_look()

    # ---- window behavior (same as a normal window, plus pin / send back) ----
    def apply_flags(self):
        f = Qt.Window | Qt.FramelessWindowHint
        if self.state.get("pinned"):
            f |= Qt.WindowStaysOnTopHint
        self.setWindowFlags(f)

    def allow_minimize(self):
        if not user32:
            return
        GWL_STYLE, WS_MINIMIZEBOX, WS_SYSMENU = -16, 0x00020000, 0x00080000
        h = int(self.winId())
        user32.SetWindowLongW(h, GWL_STYLE, user32.GetWindowLongW(h, GWL_STYLE) | WS_MINIMIZEBOX | WS_SYSMENU)

    def set_pinned(self, on):
        self.state["pinned"] = bool(on)
        self.save_state()
        self.apply_flags()
        self.show()
        self.allow_minimize()
        self.tray.setContextMenu(self.build_menu())

    def send_back(self):
        if self.state.get("pinned"):
            self.set_pinned(False)
        if user32:
            user32.SetWindowPos(int(self.winId()), HWND_BOTTOM, 0, 0, 0, 0, SWP_FLAGS)

    def show_again(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def tray_clicked(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.show_again()

    def build_menu(self):
        m = QMenu()
        for label, fn in ((self.t("m_front"), self.show_again), (self.t("m_graph"), self.toggle_charts)):
            a = QAction(label, m)
            a.triggered.connect(fn)
            m.addAction(a)
        pin = QAction(self.t("m_pin"), m, checkable=True, checked=bool(self.state.get("pinned")))
        pin.triggered.connect(self.set_pinned)
        m.addAction(pin)
        for label, fn in ((self.t("m_back"), self.send_back), (self.t("m_min"), self.showMinimized)):
            a = QAction(label, m)
            a.triggered.connect(fn)
            m.addAction(a)
        m.addSeparator()
        lang = m.addMenu(self.t("m_lang"))
        g = QActionGroup(lang)
        for key, label in (("ja", "日本語"), ("en", "English")):
            a = QAction(label, lang, checkable=True, checked=self.state["lang"] == key)
            a.triggered.connect(lambda _=False, k=key: self.set_lang(k))
            g.addAction(a)
            lang.addAction(a)
        theme = m.addMenu(self.t("m_theme"))
        g2 = QActionGroup(theme)
        for key, th in THEMES.items():
            a = QAction(th["name"][self.state["lang"]], theme, checkable=True, checked=self.state["theme"] == key)
            a.triggered.connect(lambda _=False, k=key: self.set_theme(k))
            g2.addAction(a)
            theme.addAction(a)
        m.addSeparator()
        q = QAction(self.t("m_quit"), m)
        q.triggered.connect(QApplication.quit)
        m.addAction(q)
        self._menu = m
        return m

    def contextMenuEvent(self, e):
        self.build_menu().exec(e.globalPos())

    def hit(self, pos):
        return next((k for k, r in self.buttons.items() if r.contains(QPointF(pos))), None)

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        b = self.hit(e.position())
        if b == "pin":
            self.set_pinned(not self.state.get("pinned"))
        elif b == "back":
            self.send_back()
        elif b == "min":
            self.showMinimized()
        elif b == "close":
            QApplication.quit()
        elif b == "graph":
            self.toggle_charts()
        else:
            self.drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self.drag is not None:
            self.move(e.globalPosition().toPoint() - self.drag)
        else:
            h = self.hit(e.position())
            if h != self.hover:
                self.hover = h
                self.setCursor(Qt.PointingHandCursor if h else Qt.ArrowCursor)
                self.update()

    def leaveEvent(self, _):
        self.hover = None
        self.update()

    def mouseReleaseEvent(self, e):
        if self.drag is not None:
            self.drag = None
            self.state["pos"] = [self.x(), self.y()]
            self.save_state()

    def toggle_charts(self):
        """Open the charts window right below the small window (above it if there is no room)."""
        # The charts run in their own process: starting the web view takes seconds and must not freeze this window.
        if self.charts_open():
            self.charts.terminate()
            self.charts = None
            self.update()
            return
        area = (QApplication.screenAt(self.frameGeometry().center()) or QApplication.primaryScreen()).availableGeometry()
        w, h = min(1180, area.width() - 40), min(860, area.height() - 40)
        x = min(max(self.x() + self.W - w, area.left()), area.right() - w)
        y = self.y() + self.H + 8
        if y + h > area.bottom():
            y = max(area.top(), self.y() - h - 40)
        self.charts = subprocess.Popen(
            [sys.executable, "-m", "pocketcompute.watch", "--charts", "--theme", "dark" if self.th["dark"] else "light",
             "--title", self.t("charts"), "--geometry", f"{x},{y},{w},{h}"],
            cwd=str(Path(__file__).resolve().parent.parent), **adb.NO_WINDOW)
        self.update()

    def charts_open(self) -> bool:
        return self.charts is not None and self.charts.poll() is None

    def save_state(self):
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(self.state, ensure_ascii=False), encoding="utf-8")

    # ---- data ----
    def refresh(self):
        try:
            with urllib.request.urlopen(STATUS_URL, timeout=2) as r:
                self.snap = json.loads(r.read())
        except Exception:
            self.snap = None
        self.update_icons()
        devs = (self.snap or {}).get("devices", [])
        h = 98 + 34 * max(len(devs), 1) + 26 + 34 + 34 + 26
        if h != self.H:
            self.H = h
            self.resize(self.W, self.H)
        self.update()

    # ---- drawing ----
    def paintEvent(self, _):
        th = self.th
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        W, P = self.W, self.PAD
        path = QPainterPath()
        path.addRoundedRect(QRectF(0.5, 0.5, W - 1, self.H - 1), th["radius"], th["radius"])
        if th["bg2"] is not None:
            g = QLinearGradient(0, 0, 0, self.H)
            g.setColorAt(0, th["bg"])
            g.setColorAt(1, th["bg2"])
            p.fillPath(path, g)
        else:
            p.fillPath(path, th["bg"])
        p.setPen(QPen(th["edge"], 1))
        p.drawPath(path)

        snap = self.snap or {}
        devs = snap.get("devices", [])
        phones = [d for d in devs if d["kind"] == "phone" and d["connected"]]

        # title row: phone mark, name, buttons
        y = 24
        draw_phone(p, QRectF(P, y - 13, 10, 16), th["phone"] if phones else th["ink2"], th["bg"])
        self.text(p, P + 16, y, self.t("title"), 10, th["ink"], bold=True)
        bx = W - P - 18
        self.button(p, "close", QRectF(bx, y - 14, 18, 18), "×")
        bx -= 4 + 18
        self.button(p, "min", QRectF(bx, y - 14, 18, 18), "－")
        bw = 36 if self.state["lang"] == "en" else 32
        bx -= 4 + bw
        self.button(p, "back", QRectF(bx, y - 14, bw, 18), self.t("back"))
        bx -= 4 + bw
        self.button(p, "pin", QRectF(bx, y - 14, bw, 18), self.t("pin"), active=bool(self.state.get("pinned")))

        # status line
        y = 48
        died = self.server_proc is not None and self.server_proc.poll() is not None
        if self.snap is None:
            msg = self.t("failed") if died else self.t("starting")
            dot = th["high"] if died else th["mid"]
        else:
            msg = (self.t("remote") + " · " if self.server_proc is None else self.t("running") + " · ") + \
                  (self.t("phones", len(phones)) if phones else self.t("no_phone"))
            dot = th["ok"]
        p.setPen(Qt.NoPen)
        p.setBrush(dot)
        p.drawEllipse(QPointF(P + 4, y - 4), 3.5, 3.5)
        self.text(p, P + 13, y, msg, 8, th["ink2"])

        # devices
        y = 78
        for d in devs or [{"name": "PC", "kind": "pc", "connected": False, "metrics": {}, "tasks": 0, "slots": {}}]:
            m = d.get("metrics") or {}
            col = th["pc"] if d["kind"] == "pc" else th["phone"]
            cpu = m.get("cpu_percent")
            if d["kind"] == "pc":
                label = self.t("pc")
                sub = self.t("tasks", f"{d['tasks']:,}")
                sub_col = None
            elif d["connected"]:
                label = d["name"]
                bits = []
                if m.get("max_zone_c") is not None:
                    bits.append(f"{m['max_zone_c']:.0f}°C")
                if m.get("mhz"):
                    bits.append(f"{max(m['mhz']) / 1000:.1f}GHz")
                bits.append(self.t("tasks", f"{d['tasks']:,}"))
                sub = " · ".join(bits)
                sub_col = self.temp_color(m.get("max_zone_c")) if (m.get("max_zone_c") or 0) >= 45 else None
            else:
                label, sub, sub_col, cpu = d["name"], self.t("offline"), None, None
                col = th["ink2"]
            right = f"{cpu:.0f}%" if cpu is not None else "–"
            self.bar_row(p, y, label, right, sub, cpu or 0, col, dot=col, sub_color=sub_col)
            y += 34

        p.setPen(QPen(th["edge"], 1))
        p.drawLine(P, y - 10, W - P, y - 10)

        # impact
        y += 10
        self.text(p, P, y, self.t("effect"), 10, th["ink"], bold=True)
        f = QFont(th["font"], 10)
        f.setBold(True)
        p.setFont(f)
        gx = P + p.fontMetrics().horizontalAdvance(self.t("effect")) + 8
        gw = 40 if self.state["lang"] == "ja" else 46
        self.button(p, "graph", QRectF(gx, y - 14, gw, 18), self.t("graph"),
                    active=self.charts_open())
        self.text(p, W - P, y, self.t("total", f"{snap.get('tasks', 0):,}"), 8, th["ink2"], align=Qt.AlignRight)
        y += 26
        share = 100 * snap.get("phone_share", 0)
        self.bar_row(p, y, self.t("share"), f"{share:.0f}%", "", share, th["phone"])
        y += 34
        saved = snap.get("saved_s", 0) or 0
        self.text(p, P, y, self.t("saved"), 9, th["ink"])
        self.text(p, W - P, y + 2, self.human(saved), 13, th["ok"] if saved > 0 else th["ink2"], bold=True,
                  align=Qt.AlignRight)
        self.text(p, P, y + 15, self.t("saved_sub"), 7, th["ink2"])
        y += 34
        running = snap.get("running") or []
        if running:
            r = running[0]
            msg = self.t("job", r["name"], r["done"], r["items"])
        else:
            msg = self.t("idle")
        self.text(p, P, y, msg, 8, th["ink2"])

    def text(self, p, x, y, s, size, color, bold=False, align=Qt.AlignLeft):
        f = QFont(self.th["font"], size)
        f.setBold(bold)
        p.setFont(f)
        p.setPen(color)
        w = p.fontMetrics().horizontalAdvance(s)
        xx = x - w if align == Qt.AlignRight else x - w / 2 if align == Qt.AlignHCenter else x
        p.drawText(QPointF(xx, y), s)

    def button(self, p, key, r: QRectF, label, active=False):
        th = self.th
        self.buttons[key] = r
        base = QColor(th["ink"])
        base.setAlpha(46 if self.hover == key else 22)
        if active:
            base = QColor(th["ok"])
            base.setAlpha(80 if self.hover == key else 55)
        if key == "close" and self.hover == key:
            base = QColor(th["high"])
            base.setAlpha(150)
        p.setPen(Qt.NoPen)
        p.setBrush(base)
        rad = min(9, th["radius"])
        p.drawRoundedRect(r, rad, rad)
        self.text(p, r.center().x(), r.center().y() + 4, label, 8, th["ink"], align=Qt.AlignHCenter)

    def bar_row(self, p, y, label, right, sub, pct, color, dot=None, sub_color=None):
        th = self.th
        W, P = self.W, self.PAD
        x0 = P
        if dot is not None:
            p.setPen(Qt.NoPen)
            p.setBrush(dot)
            p.drawEllipse(QPointF(P + 3, y - 4), 3, 3)
            x0 = P + 12
        self.text(p, x0, y, label, 9, th["ink"])
        p.setFont(QFont(th["font"], 9))
        sx = x0 + p.fontMetrics().horizontalAdvance(label) + 6
        if sub:
            self.text(p, sx, y, sub, 8, sub_color or th["ink2"])
        self.text(p, W - P, y, right, 10, th["ink"], bold=True, align=Qt.AlignRight)
        bh = th["bar"]
        bx, bw, by = P, W - 2 * P, y + 7
        rad = min(bh / 2, th["radius"] / 2)
        p.setPen(Qt.NoPen)
        p.setBrush(th["track"])
        p.drawRoundedRect(QRectF(bx, by, bw, bh), rad, rad)
        if pct > 0:
            fill = QRectF(bx, by, max(bw * min(pct, 100) / 100, bh), bh)
            if th["glow"]:
                for i, a in ((3, 40), (2, 70)):
                    gc = QColor(color)
                    gc.setAlpha(a)
                    p.setBrush(gc)
                    p.drawRoundedRect(fill.adjusted(-i, -i, i, i), rad + i, rad + i)
            p.setBrush(color)
            p.drawRoundedRect(fill, rad, rad)


def write_icon_file(dest: Path) -> None:
    """icon.ico for the desktop shortcut (PNG images packed into .ico, no extra library)."""
    import struct
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    sizes = (16, 24, 32, 48, 64, 256)
    icon = make_icon(THEMES["midnight"]["phone"])
    images = []
    for s in sizes:
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.WriteOnly)
        icon.pixmap(s, s).save(buf, "PNG")
        images.append(bytes(ba))
    out = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    for s, data in zip(sizes, images):
        out += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    dest.write_bytes(out + b"".join(images))


def main(argv=None) -> None:
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PocketCompute.Watch")
    except Exception:
        pass
    app = QApplication(sys.argv if argv is None else argv)
    app.setApplicationName("PocketCompute Watch")
    app.setQuitOnLastWindowClosed(False)
    if "--charts" in sys.argv:
        charts_main(sys.argv)
        return
    if "--make-icon" in sys.argv:
        dest = Path(__file__).resolve().parent.parent / "icon.ico"
        write_icon_file(dest)
        print(dest)
        return
    proc = None
    if not server_running():  # if a server is already running, this window just shows it
        try:
            adb.adb("start-server", timeout=30)  # before the job below, so quitting keeps the adb daemon
        except Exception:
            pass
        adb.kill_children_on_exit()  # if this window dies in any way, the server dies with it
        proc = start_server()
        app.aboutToQuit.connect(lambda: stop_server(proc))
    w = Watch(proc)
    w.show()
    w.allow_minimize()
    sys.exit(app.exec())


def charts_main(argv: list[str]) -> None:
    """Process for the charts window: --theme dark|light --title T --geometry x,y,w,h [--shot PNG]."""
    def arg(name, default=None):
        return argv[argv.index(name) + 1] if name in argv else default
    win = ChartsWindow(arg("--title", "PocketCompute"), arg("--theme", "dark") == "dark")
    win.setWindowIcon(make_icon(THEMES["midnight"]["phone"]))
    x, y, w, h = (int(v) for v in arg("--geometry", "100,100,1180,860").split(","))
    win.setGeometry(x, y, w, h)
    win.show()
    app = QApplication.instance()
    win.closed.connect(app.quit)
    if arg("--shot"):  # for testing: save a screenshot after the page has drawn a few updates
        QTimer.singleShot(8000, lambda: (win.grab().save(arg("--shot")), app.quit()))
    app.exec()


def server_running() -> bool:
    try:
        with urllib.request.urlopen(STATUS_URL, timeout=1):
            return True
    except Exception:
        return False


def start_server() -> subprocess.Popen:
    """Run `python -m pocketcompute serve` in the background; its output goes to ~/.pocketcompute/server.log."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    log = open(STATE_DIR / "server.log", "a", encoding="utf-8")
    log.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} start\n")
    log.flush()
    return subprocess.Popen([sys.executable, "-u", "-m", "pocketcompute", "serve"],
                            cwd=str(Path(__file__).resolve().parent.parent),
                            stdout=log, stderr=subprocess.STDOUT, **adb.NO_WINDOW)


def stop_server(proc: subprocess.Popen) -> None:
    """Ask the server to clean up (stop phone workers, restore phone settings), then make sure it is gone."""
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{srv.HTTP_PORT}/api/shutdown", data=b"", method="POST")
        urllib.request.urlopen(req, timeout=3).read()
        proc.wait(timeout=15)
    except Exception:
        proc.kill()


if __name__ == "__main__":
    main()
