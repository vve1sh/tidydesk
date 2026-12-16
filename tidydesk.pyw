"""
TidyDesk - tidy, labelled boxes ("fences") for your Windows desktop. Pure Python + tkinter, no extra packages.

How it works
  * Each fence is a small window that lives on the desktop layer: it sits behind your normal windows and
    stays visible when you use Show Desktop (Win+D).
  * Items are NOT moved. A fence just shows files/folders that stay where they are (mostly on the Desktop),
    plus optional web links and game launchers.
  * While TidyDesk runs, the normal desktop icons are hidden (same as Desktop > View > Show desktop icons);
    quitting from the menu shows them again.
  * Anything new saved to the Desktop goes into a matching fence (by file type) or the Inbox fence.

Mouse
  * Double-click an item: open it.            * Right-click an item: open / file location / move to fence.
  * Drag an item onto another fence: move it. * Drag a fence's title bar: move the fence. Corner: resize.
  * Double-click a fence title: roll it up (hover to peek). Right-click a title: fence menu.
  * Double-click empty desktop: hide / show all fences.

Settings are kept in %USERPROFILE%\\.tidydesk\\config.json (moved from %APPDATA%\\TidyDesk in Dec 2026).
"""
import tkinter as tk
from tkinter import simpledialog, filedialog
import ctypes
from ctypes import wintypes
import base64
import json
import os
import queue
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid
import zlib

APP = "TidyDesk"
# Settings live in the user folder (C:\Users\<you>\.tidydesk), NOT AppData: apps started from inside a
# sandboxed/packaged app get their AppData writes silently redirected to a private
# copy, so the TidyDesk started by Windows at login never saw the saved layout and showed the defaults (Dec 2026).
OLD_CFG_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), APP)
CFG_DIR = os.path.join(os.path.expanduser("~"), ".tidydesk")
CFG_FILE = os.path.join(CFG_DIR, "config.json")
if not os.path.exists(CFG_FILE) and os.path.exists(os.path.join(OLD_CFG_DIR, "config.json")):
    try:
        import shutil
        os.makedirs(CFG_DIR, exist_ok=True)
        shutil.copy2(os.path.join(OLD_CFG_DIR, "config.json"), CFG_FILE)
    except Exception:
        pass
DESKTOP = os.path.join(os.path.expanduser("~"), "Desktop")
PUBLIC_DESKTOP = os.path.join(os.environ.get("PUBLIC", r"C:\Users\Public"), "Desktop")
INSTANCE_PORT = 47812
ICON = 32                       # default icon size in px
SIZES = {24: (66, 56), 32: (76, 66), 40: (86, 78)}   # icon px -> (tile width, tile height)
SIZE_NAMES = {24: "Small", 32: "Medium", 40: "Large"}
TITLE_H = 30
KEY = "#0a0e18"                 # colour made fully transparent on the icon layer (dark, so text/icon edges blend in)
KEY_RGB = (10, 14, 24)

C = {"bg": "#0b1120", "card": "#131c2e", "panel_title": "#1a2438", "tile_hi": "#2a3a55", "border": "#1f2b40", "text": "#e2e8f0", "muted": "#94a3b8",
     "dim": "#64748b", "accent": "#38bdf8", "green": "#4ade80", "amber": "#fcd34d", "rose": "#fb7185", "purple": "#c084fc",
     "orange": "#fb923c", "cyan": "#22d3ee", "sel": "#16324a"}
PALETTE = [("Sky", "#38bdf8"), ("Green", "#4ade80"), ("Amber", "#fcd34d"), ("Rose", "#fb7185"), ("Purple", "#c084fc"),
           ("Orange", "#fb923c"), ("Cyan", "#22d3ee"), ("Grey", "#94a3b8")]
FONT = "Segoe UI"

user32, shell32, gdi32, kernel32, ole32 = (ctypes.windll.user32, ctypes.windll.shell32, ctypes.windll.gdi32,
                                           ctypes.windll.kernel32, ctypes.windll.ole32)
LRESULT = ctypes.c_ssize_t
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.FindWindowW.restype = wintypes.HWND
user32.FindWindowExW.restype = wintypes.HWND
user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetParent.restype = wintypes.HWND
user32.GetParent.argtypes = [wintypes.HWND]
user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.SendMessageW.restype = LRESULT
user32.WindowFromPoint.restype = wintypes.HWND
user32.WindowFromPoint.argtypes = [wintypes.POINT]
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
user32.DestroyIcon.argtypes = [wintypes.HICON]


# =====================================================================================================
# Icons: ask the Windows shell for each item's real icon (or photo thumbnail) and turn it into a PNG for Tk
# =====================================================================================================
class GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort), ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]

    def __init__(self, s):
        h = s.replace("-", "")
        super().__init__(int(h[:8], 16), int(h[8:12], 16), int(h[12:16], 16), (ctypes.c_ubyte * 8)(*bytes.fromhex(h[16:])))


class SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class BITMAP(ctypes.Structure):
    _fields_ = [("bmType", ctypes.c_long), ("bmWidth", ctypes.c_long), ("bmHeight", ctypes.c_long), ("bmWidthBytes", ctypes.c_long),
                ("bmPlanes", ctypes.c_ushort), ("bmBitsPixel", ctypes.c_ushort), ("bmBits", ctypes.c_void_p)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long), ("biPlanes", ctypes.c_ushort),
                ("biBitCount", ctypes.c_ushort), ("biCompression", ctypes.c_uint32), ("biSizeImage", ctypes.c_uint32),
                ("biXPelsPerMeter", ctypes.c_long), ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", ctypes.c_uint32),
                ("biClrImportant", ctypes.c_uint32)]


class SHFILEINFOW(ctypes.Structure):
    _fields_ = [("hIcon", wintypes.HICON), ("iIcon", ctypes.c_int), ("dwAttributes", wintypes.DWORD),
                ("szDisplayName", ctypes.c_wchar * 260), ("szTypeName", ctypes.c_wchar * 80)]


IID_IShellItemImageFactory = GUID("bcc18b79-ba16-442f-80c4-8a59c30c463b")
shell32.SHCreateItemFromParsingName.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
shell32.SHGetFileInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(SHFILEINFOW), wintypes.UINT, wintypes.UINT]
shell32.SHGetFileInfoW.restype = ctypes.c_size_t


def _hex_rgb(h):
    return int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16)


def _png(width, height, rgb_rows):
    raw = b"".join(b"\x00" + r for r in rgb_rows)
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def _bitmap_to_png(hbmp, size, bg):
    """32-bit HBITMAP (with alpha) -> PNG of size x size, blended onto the fence colour and centred."""
    bm = BITMAP()
    gdi32.GetObjectW(hbmp, ctypes.sizeof(bm), ctypes.byref(bm))
    w, h = bm.bmWidth, abs(bm.bmHeight)
    bih = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    buf = ctypes.create_string_buffer(w * h * 4)
    hdc = user32.GetDC(None)
    gdi32.GetDIBits(hdc, hbmp, 0, h, buf, ctypes.byref(bih), 0)
    user32.ReleaseDC(None, hdc)
    px = buf.raw
    premult = all(px[i] <= px[i + 3] and px[i + 1] <= px[i + 3] and px[i + 2] <= px[i + 3] for i in range(0, len(px), 4 * 7))
    has_alpha = any(px[i + 3] for i in range(3, len(px), 4))
    br, bgc, bb = bg
    scale = min(1.0, size / max(w, h))
    ow, oh = max(1, int(w * scale)), max(1, int(h * scale))
    ox, oy = (size - ow) // 2, (size - oh) // 2
    rows = []
    for y in range(size):
        row = bytearray()
        sy = int((y - oy) / scale) if oy <= y < oy + oh else -1
        for x in range(size):
            sx = int((x - ox) / scale) if ox <= x < ox + ow else -1
            if sy < 0 or sx < 0 or sy >= h or sx >= w:
                row += bytes((br, bgc, bb))
                continue
            i = (sy * w + sx) * 4
            b_, g_, r_, a = px[i], px[i + 1], px[i + 2], (px[i + 3] if has_alpha else 255)
            if premult:
                row += bytes((min(255, r_ + br * (255 - a) // 255), min(255, g_ + bgc * (255 - a) // 255), min(255, b_ + bb * (255 - a) // 255)))
            else:
                row += bytes(((r_ * a + br * (255 - a)) // 255, (g_ * a + bgc * (255 - a)) // 255, (b_ * a + bb * (255 - a)) // 255))
        rows.append(bytes(row))
    return _png(size, size, rows)


def shell_icon_png(path, size=ICON, bg=(19, 28, 46), thumbnails=True):
    """Best: IShellItemImageFactory (real icons, shortcut target icons, photo thumbnails). Fallback: SHGetFileInfo."""
    ptr = ctypes.c_void_p()
    try:
        if shell32.SHCreateItemFromParsingName(path, None, ctypes.byref(IID_IShellItemImageFactory), ctypes.byref(ptr)) == 0 and ptr:
            vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
            get_image = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, SIZE, ctypes.c_int, ctypes.POINTER(wintypes.HBITMAP))(vtbl[3])
            release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])
            hbmp = wintypes.HBITMAP()
            flags = 0x1 if thumbnails else 0x5          # BIGGERSIZEOK (+ ICONONLY)
            hr = get_image(ptr, SIZE(size * 2, size * 2), flags, ctypes.byref(hbmp))
            release(ptr)
            if hr == 0 and hbmp:
                try:
                    return _bitmap_to_png(hbmp, size, bg)
                finally:
                    gdi32.DeleteObject(hbmp)
    except Exception:
        pass
    return None


def ext_icon_png(ext, size=ICON, bg=(19, 28, 46)):
    """Generic icon for a file type (e.g. '.url') without a real file."""
    info = SHFILEINFOW()
    if shell32.SHGetFileInfoW(ext, 0x80, ctypes.byref(info), ctypes.sizeof(info), 0x100 | 0x0 | 0x10) and info.hIcon:
        hdc = user32.GetDC(None)
        mem = gdi32.CreateCompatibleDC(hdc)
        bih = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), 32, -32, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        dib = gdi32.CreateDIBSection(hdc, ctypes.byref(bih), 0, ctypes.byref(bits), None, 0)
        old = gdi32.SelectObject(mem, dib)
        user32.DrawIconEx(mem, 0, 0, info.hIcon, 32, 32, 0, None, 3)
        gdi32.SelectObject(mem, old)
        gdi32.DeleteDC(mem)
        user32.ReleaseDC(None, hdc)
        user32.DestroyIcon(info.hIcon)
        try:
            return _bitmap_to_png(dib, size, bg)
        finally:
            gdi32.DeleteObject(dib)
    return None


# =====================================================================================================
# The Windows desktop: find it, hide/show its icons, keep fences on the desktop layer
# =====================================================================================================
def desktop_windows():
    """(SHELLDLL_DefView, SysListView32) - the window that draws the normal desktop icons."""
    progman = user32.FindWindowW("Progman", None)
    dv = user32.FindWindowExW(progman, None, "SHELLDLL_DefView", None)
    if not dv:
        found = []
        EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def cb(hwnd, _):
            d = user32.FindWindowExW(hwnd, None, "SHELLDLL_DefView", None)
            if d:
                found.append(d)
                return False
            return True
        user32.EnumWindows(EnumProc(cb), 0)
        dv = found[0] if found else None
    lv = user32.FindWindowExW(dv, None, "SysListView32", None) if dv else None
    return dv, lv


def set_desktop_icons(visible):
    """Same as right-click desktop > View > Show desktop icons."""
    dv, lv = desktop_windows()
    if dv and lv and bool(user32.IsWindowVisible(lv)) != visible:
        user32.SendMessageW(dv, 0x0111, 0x7402, 0)


def window_class(hwnd):
    buf = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(hwnd, buf, 64)
    return buf.value


DESKTOP_CLASSES = {"WorkerW", "Progman", "SHELLDLL_DefView", "SysListView32"}


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
user32.MonitorFromPoint.restype = wintypes.HANDLE
user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]


def work_area(x, y):
    """(left, top, right, bottom) of the usable area (minus taskbar) of the screen containing x,y."""
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if user32.GetMonitorInfoW(user32.MonitorFromPoint(wintypes.POINT(int(x), int(y)), 2), ctypes.byref(mi)):
        r = mi.rcWork
        return r.left, r.top, r.right, r.bottom
    return 0, 0, 1920, 1080


class DesktopDoubleClick:
    """Low-level mouse hook: double-click on empty desktop -> callback (hide/show all fences)."""
    def __init__(self, callback):
        self.callback, self.last = callback, (0, 0, 0)
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

        class MSLL(ctypes.Structure):
            _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]
        user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        user32.CallNextHookEx.restype = LRESULT
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, ctypes.c_void_p, wintypes.DWORD]
        user32.SetWindowsHookExW.restype = ctypes.c_void_p
        kernel32.GetModuleHandleW.restype = ctypes.c_void_p
        dbl = user32.GetDoubleClickTime()

        def proc(n, w, l):
            if n == 0 and w == 0x0201:                           # WM_LBUTTONDOWN
                m = ctypes.cast(l, ctypes.POINTER(MSLL)).contents
                t, x, y = m.time, m.pt.x, m.pt.y
                lt, lx, ly = self.last
                if window_class(user32.WindowFromPoint(m.pt)) in DESKTOP_CLASSES:
                    if t - lt <= dbl and abs(x - lx) < 6 and abs(y - ly) < 6:
                        self.last = (0, 0, 0)
                        self.callback()
                    else:
                        self.last = (t, x, y)
                else:
                    self.last = (0, 0, 0)
            return user32.CallNextHookEx(None, n, w, l)

        self._proc = HOOKPROC(proc)
        self._hook = user32.SetWindowsHookExW(14, self._proc, kernel32.GetModuleHandleW(None), 0)
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))


# =====================================================================================================
# Settings
# =====================================================================================================
def new_id():
    return uuid.uuid4().hex[:8]


def steam_games():
    """Installed Steam games as launcher items (icon taken from the game's own .exe)."""
    root = r"C:\Program Files (x86)\Steam\steamapps"
    libs = [root]
    vdf = os.path.join(root, "libraryfolders.vdf")
    if os.path.exists(vdf):
        libs += [p.replace("\\\\", "\\") + r"\steamapps" for p in re.findall(r'"path"\s+"([^"]+)"', open(vdf, encoding="utf-8", errors="ignore").read())]
    games = []
    for lib in dict.fromkeys(libs):
        if not os.path.isdir(lib):
            continue
        for f in os.listdir(lib):
            if not f.startswith("appmanifest_"):
                continue
            txt = open(os.path.join(lib, f), encoding="utf-8", errors="ignore").read()
            name = re.search(r'"name"\s+"([^"]+)"', txt)
            inst = re.search(r'"installdir"\s+"([^"]+)"', txt)
            appid = re.search(r'"appid"\s+"(\d+)"', txt)
            if not (name and appid) or re.search(r"Redistributable|Proton|Steamworks|Runtime", name.group(1)):
                continue
            exe = ""
            d = os.path.join(lib, "common", inst.group(1)) if inst else ""
            if os.path.isdir(d):
                cands = []
                for base, dirs, files in os.walk(d):
                    if base.count(os.sep) - d.count(os.sep) > 2:
                        continue
                    for x in files:
                        if x.lower().endswith(".exe") and not re.search(r"(?i)crash|unins|setup|redist|launcher|helper|vc_|dxsetup|ue4prereq", x):
                            cands.append(os.path.join(base, x))
                if cands:
                    exe = max(cands, key=lambda p: os.path.getsize(p))
            games.append({"type": "link", "name": name.group(1), "target": f"steam://rungameid/{appid.group(1)}", "icon_from": exe})
    return sorted(games, key=lambda g: g["name"].lower())


PICS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".heic", ".mp4", ".mkv", ".mov", ".avi", ".mp3", ".wav"}
DOCS = {".pdf", ".docx", ".doc", ".xlsx", ".xls", ".csv", ".pptx", ".odt", ".txt", ".rtf", ".md"}
APPS = {".lnk", ".url", ".exe", ".appref-ms"}


def default_config():
    """First run: sort whatever is already on the desktop into a few fences. Nothing is moved on disk."""
    groups = {"Apps": [], "Games": [], "Folders": [], "Documents": [], "Pictures & media": []}
    seen = set()
    for base in (DESKTOP, PUBLIC_DESKTOP):
        try:
            names = sorted(os.listdir(base), key=str.lower)
        except OSError:
            continue
        for n in names:
            p = os.path.join(base, n)
            if n.lower() in ("desktop.ini", "thumbs.db") or n.startswith("~$") or n.lower() in seen:
                continue
            seen.add(n.lower())
            ext = os.path.splitext(n)[1].lower()
            if os.path.isdir(p):
                groups["Folders"].append(p)
            elif ext in APPS:
                groups["Apps"].append(p)
            elif ext in DOCS:
                groups["Documents"].append(p)
            elif ext in PICS:
                groups["Pictures & media"].append(p)
    launchers = [("Steam", r"C:\Program Files (x86)\Steam\steam.exe"),
                 ("Epic Games", r"C:\Program Files (x86)\Epic Games\Launcher\Portal\Binaries\Win32\EpicGamesLauncher.exe"),
                 ("Battle.net", r"C:\Program Files (x86)\Battle.net\Battle.net Launcher.exe"),
                 ("Ubisoft Connect", r"C:\Program Files (x86)\Ubisoft\Ubisoft Game Launcher\UbisoftConnect.exe")]
    games = steam_games() + [{"type": "path", "path": p, "name": n} for n, p in launchers if os.path.exists(p)]
    colours = {"Apps": "#38bdf8", "Games": "#4ade80", "Folders": "#fcd34d", "Documents": "#f472b6", "Pictures & media": "#a78bfa"}
    fences = []
    for name in ("Apps", "Games", "Folders", "Documents", "Pictures & media"):
        items = games if name == "Games" else [{"type": "path", "path": p} for p in groups[name]]
        if items:
            fences.append({"name": name, "color": colours[name], "items": items})
    fences.append({"name": "Inbox", "color": "#94a3b8", "items": [], "inbox": True})
    # lay the fences out in two columns from the top-left
    cw, ch = SIZES[ICON]
    for i, f in enumerate(fences):
        f.update({"id": new_id(), "rolled": False, "cols": 4, "x": 24 + (i % 2) * 386, "y": 54 + (i // 2) * 286})
        f["w"] = 12 + f["cols"] * cw
        rows = max(1, -(-len(f["items"]) // f["cols"]))
        f["h"] = TITLE_H + 12 + min(rows, 3) * ch
    have = {f["name"] for f in fences}
    pick = lambda want: want if want in have else "Inbox"
    return {"version": 3, "hide_desktop_icons": True, "opacity": 0.6, "icon_size": ICON, "fences": fences,
            "rules": [{"name": "Shortcuts & apps", "ext": sorted(APPS), "fence": pick("Apps")},
                      {"name": "Documents", "ext": sorted(DOCS), "fence": pick("Documents")},
                      {"name": "Pictures & media", "ext": sorted(PICS), "fence": pick("Pictures & media")}]}

def load_config():
    """The saved layout, or None if there has never been one.
    Straight after a boot (e.g. after a power cut) the file can be briefly unreadable; we used to fall back
    to the default layout then. Now we keep retrying for up to a minute, and if it still can't be read we
    use the last good copy (config.lastgood.json) instead of the defaults."""
    if not os.path.exists(CFG_FILE) and not os.path.exists(CFG_FILE + ".lastgood.json"):
        return None
    for attempt in range(40):
        for path in (CFG_FILE, CFG_FILE + ".lastgood.json") if attempt >= 20 else (CFG_FILE,):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
                if isinstance(cfg, dict) and cfg.get("fences"):
                    return cfg
            except Exception:
                pass
        time.sleep(1.5)
    return None


def save_config(cfg):
    os.makedirs(CFG_DIR, exist_ok=True)
    tmp = CFG_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, CFG_FILE)
    try:                                       # a second copy, used if config.json is ever unreadable at start-up
        with open(CFG_FILE + ".lastgood.json", "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
    except Exception:
        pass


def snap_size(d, cw, ch, raw_w=None, raw_h=None):
    """Round a box to whole icon cells: width = 12 + cols*cell, height = title + 12 + rows*cell."""
    cols = max(1, round(((raw_w if raw_w is not None else d["w"]) - 12) / cw))
    rows = max(1, round(((raw_h if raw_h is not None else d["h"]) - TITLE_H - 12) / ch))
    d["w"], d["h"] = 12 + cols * cw, TITLE_H + 12 + rows * ch


def item_name(it):
    if it.get("name"):
        return it["name"]
    base = os.path.basename(it.get("path", "")) or it.get("path", "?")
    return re.sub(r"\.(lnk|url)$", "", base, flags=re.I)


def item_key(it):
    return ("p:" + os.path.normcase(it["path"])) if it["type"] == "path" else ("l:" + it.get("target", "") + it.get("name", ""))


# =====================================================================================================
# A fence
# =====================================================================================================
class Fence:
    """Two stacked windows per fence:
         back - the see-through glass panel (window alpha = the "see-through" setting); also takes the mouse
         top  - icons and text, fully opaque; its background colour KEY is made 100% transparent (and click-through),
                so only the icons/text are drawn over the glass.
       Clicks that fall through the transparent parts reach `back`, which works out which item is under the mouse."""

    def __init__(self, app, data):
        self.app, self.d = app, data
        self.icon_px, self.cw, self.ch = app.sizes()
        self.peeking, self.scroll, self.mode, self.hover = False, 0, None, None
        self.live, self.labels = [], []

        self.back = tk.Toplevel(app.root)
        self.back.overrideredirect(True)
        self.back.attributes("-alpha", app.cfg.get("opacity", 0.6))
        self.cv = tk.Canvas(self.back, bg=C["card"], highlightthickness=0, bd=0)
        self.cv.pack(fill=tk.BOTH, expand=True)

        self.top = tk.Toplevel(app.root)
        self.top.overrideredirect(True)
        self.top.configure(bg=KEY)
        self.top.attributes("-transparentcolor", KEY)
        self.title_lbl = tk.Label(self.top, text="", font=(FONT, 9, "bold"), fg=C["text"], bg=KEY, cursor="fleur")
        self.count_lbl = tk.Label(self.top, text="", font=(FONT, 8), fg=C["muted"], bg=KEY)

        for w in (self.cv, self.title_lbl, self.count_lbl):
            self.bind_all_events(w)
        for w in (self.back, self.top):
            w.bind("<Enter>", self._enter, add="+")
            w.bind("<Leave>", self._leave, add="+")

        for w in (self.back, self.top):
            w.update_idletasks()
        self.hb = user32.GetParent(self.back.winfo_id())
        self.ht = user32.GetParent(self.top.winfo_id())
        for h in (self.hb, self.ht):
            ex = user32.GetWindowLongPtrW(h, -20)
            user32.SetWindowLongPtrW(h, -20, (ex | 0x80 | 0x08000000) & ~0x8)      # toolwindow + noactivate
        user32.SetWindowLongPtrW(self.ht, -8, self.hb)                               # icons layer is owned by the glass -> always just above it
        self.hwnds = (self.hb, self.ht)
        self.render()

    def items(self):
        return self.d["items"]

    # ---------------------------------------------------------------- geometry & drawing
    # d["x"], d["y"] = where the TITLE BAR sits. A box opening upwards keeps its title bar in place and unfolds above it.
    def is_open(self):
        return not self.d.get("rolled") or self.peeking

    def opens_up(self):
        mode = self.d.get("open_dir", "auto")
        if mode in ("up", "down"):
            return mode == "up"
        _, top, _, bottom = work_area(self.d["x"] + self.d["w"] // 2, self.d["y"] + TITLE_H // 2)
        return self.d["y"] + TITLE_H / 2 > (top + bottom) / 2       # lower half of its screen -> open upwards

    def up_now(self):
        return self.is_open() and self.opens_up()

    def height_now(self):
        return self.d["h"] if self.is_open() else TITLE_H + 2

    def win_y(self):
        return self.d["y"] - (self.d["h"] - TITLE_H) if self.up_now() else self.d["y"]

    def title_y(self):
        return self.d["h"] - TITLE_H if self.up_now() else 0

    def body_top(self):
        return 0 if self.up_now() else TITLE_H

    def body_bottom(self):
        return self.d["h"] - TITLE_H if self.up_now() else self.d["h"]

    def target_rect(self):
        return self.d["x"], self.win_y(), self.d["w"], self.height_now()

    def place(self):
        x, y, w, h = self.target_rect()
        g = f"{w}x{h}+{x}+{y}"
        self.back.geometry(g)
        self.top.geometry(g)
        # Tk sometimes changes the size but skips the move (a closed box then stays where the open box's top was),
        # so set the exact position/size through Windows too. NOZORDER | NOACTIVATE.
        for hw in self.hwnds:
            user32.SetWindowPos(hw, None, x, y, w, h, 0x0004 | 0x0010)
        self.draw_back()

    def fix_position(self):
        """Safety net: if a window isn't where it should be (and we're not mid-drag), put it back."""
        if self.mode or not self.back.winfo_viewable():
            return
        x, y, w, h = self.target_rect()
        r = wintypes.RECT()
        for hw in self.hwnds:
            user32.GetWindowRect(hw, ctypes.byref(r))
            if (r.left, r.top, r.right - r.left, r.bottom - r.top) != (x, y, w, h):
                self.place()
                return

    def cols(self):
        return max(1, (self.d["w"] - 12) // self.cw)

    def tile_xy(self, i):
        c = self.cols()
        return 6 + (i % c) * self.cw, self.body_top() + 6 + (i // c) * self.ch - self.scroll

    def draw_back(self):
        cv, w, h = self.cv, self.d["w"], self.height_now()
        ty = self.title_y() if self.is_open() else 0
        cv.delete("all")
        cv.create_rectangle(0, ty, w, ty + TITLE_H, fill=C["panel_title"], width=0)
        edge = (h - 3, h) if self.up_now() else (0, 3)                                    # coloured outer edge
        cv.create_rectangle(0, edge[0], w, edge[1], fill=self.d["color"], width=0)
        cv.create_rectangle(0, 0, w - 1, h - 1, outline=C["border"], width=1)
        if not self.is_open():
            return
        bt, bb = self.body_top(), self.body_bottom()
        if self.hover is not None and self.hover < len(self.live):
            x, y = self.tile_xy(self.hover)
            if y + self.ch > bt and y < bb:
                cv.create_rectangle(x + 2, max(bt + 2, y + 1), x + self.cw - 2, min(bb - 2, y + self.ch - 2), fill=C["tile_hi"], width=0)
        if self.up_now():
            cv.create_polygon(w - 2, 12, w - 2, 2, w - 12, 2, fill=C["dim"])              # resize grip, top-right
        else:
            cv.create_polygon(w - 2, h - 12, w - 2, h - 2, w - 12, h - 2, fill=C["dim"])  # resize grip, bottom-right

    def render(self):
        for l in self.labels:
            l.destroy()
        self.labels = []
        self.live = [it for it in self.d["items"] if it["type"] != "path" or os.path.exists(it["path"])]
        self.title_lbl.config(text=self.d["name"])
        self.count_lbl.config(text=str(len(self.live)) if self.live else "empty")
        font = (FONT, 7 if self.icon_px <= 24 else 8)
        for i, it in enumerate(self.live):
            name = item_name(it)
            name = name if len(name) <= 24 else name[:22] + "…"
            img = self.app.icon_for(it, self.icon_px)
            l = tk.Label(self.top, image=img, text=name, compound="top", font=font, fg=C["text"], bg=KEY,
                         wraplength=self.cw - 6, justify=tk.CENTER, cursor="hand2", bd=0, padx=0, pady=2)
            l.image = img
            self.bind_all_events(l)
            self.labels.append(l)
        if not self.live:
            hint = "New desktop files that don't match a fence land here" if self.d.get("inbox") else "Drag items here"
            l = tk.Label(self.top, text=hint, font=(FONT, 8), fg=C["muted"], bg=KEY, wraplength=self.d["w"] - 24, justify=tk.LEFT)
            self.bind_all_events(l)
            self.labels.append(l)
        self.layout()

    def layout(self):
        self.scroll = max(0, min(self.scroll, self.max_scroll()))
        ty = self.title_y() if self.is_open() else 0
        self.title_lbl.place(x=10, y=ty + 6)
        self.count_lbl.place(relx=1.0, x=-10, y=ty + 7, anchor="ne")
        bt, bb = self.body_top(), self.body_bottom()
        if not self.is_open():
            for l in self.labels:
                l.place_forget()
        elif not self.live and self.labels:
            self.labels[0].place(x=12, y=bt + 10)
        else:
            for i, l in enumerate(self.labels):
                x, y = self.tile_xy(i)
                if y + self.ch <= bt + 2 or y >= bb - 2:
                    l.place_forget()                                  # scrolled out of view
                else:
                    y0 = max(y, bt + 2)
                    l.place(x=x, y=y0, width=self.cw, height=min(self.ch, bb - y0 - 2))
        self.place()

    def max_scroll(self):
        rows = -(-len(self.live) // self.cols()) if self.live else 0
        return max(0, 12 + rows * self.ch - (self.body_bottom() - self.body_top()))

    # ---------------------------------------------------------------- mouse handling (shared by both layers)
    def bind_all_events(self, w):
        w.bind("<ButtonPress-1>", self.on_press)
        w.bind("<B1-Motion>", self.on_drag)
        w.bind("<ButtonRelease-1>", self.on_release)
        w.bind("<Double-Button-1>", self.on_double)
        w.bind("<Button-3>", self.on_right)
        w.bind("<Motion>", self.on_motion)
        w.bind("<MouseWheel>", self.on_wheel)

    def local(self, e):
        return e.x_root - self.d["x"], e.y_root - self.win_y()

    def hit(self, e):
        """('title'|'grip'|'item'|'empty', item index)"""
        lx, ly = self.local(e)
        if not self.is_open():
            return "title", None
        ty = self.title_y()
        if ty <= ly < ty + TITLE_H:
            return "title", None
        if lx > self.d["w"] - 16 and ((ly < 16) if self.up_now() else (ly > self.height_now() - 16)):
            return "grip", None
        bt, bb = self.body_top(), self.body_bottom()
        if not (bt <= ly < bb):
            return "empty", None
        c = self.cols()
        col, row = (lx - 6) // self.cw, (ly - bt - 6 + self.scroll) // self.ch
        idx = row * c + col
        if 0 <= col < c and row >= 0 and idx < len(self.live):
            return "item", idx
        return "empty", None

    def on_press(self, e):
        kind, idx = self.hit(e)
        self.mode = kind
        if kind == "title":
            self._off = (e.x_root - self.d["x"], e.y_root - self.d["y"])
        elif kind == "grip":
            self._rs = (e.x_root, e.y_root, self.d["w"], self.d["h"])
        elif kind == "item":
            self.app.drag_start(e, self, self.live[idx])

    def on_drag(self, e):
        if self.mode == "title":
            x, y = e.x_root - self._off[0], e.y_root - self._off[1]
            self.d["x"], self.d["y"] = round(x / 10) * 10, round(y / 10) * 10          # gentle 10px snap
            self.layout()                                                                # may flip up/down as it crosses mid-screen
        elif self.mode == "grip":
            x0, y0, w0, h0 = self._rs
            dy = e.y_root - y0
            old = (self.d["w"], self.d["h"])
            snap_size(self.d, self.cw, self.ch, raw_w=w0 + e.x_root - x0, raw_h=(h0 - dy if self.up_now() else h0 + dy))
            if (self.d["w"], self.d["h"]) != old:              # only redraw when it crosses into a new row/column
                self.layout()
        elif self.mode == "item":
            self.app.drag_move(e)

    def on_release(self, e):
        mode, self.mode = self.mode, None
        if mode in ("title", "grip"):
            self.app.save()
        elif mode == "item":
            self.app.drag_end(e)

    def on_double(self, e):
        kind, idx = self.hit(e)
        if kind == "title":
            self.toggle_roll()
        elif kind == "item":
            self.app.open_item(self.live[idx])

    def on_right(self, e):
        kind, idx = self.hit(e)
        if kind == "item":
            self.item_menu(e, self.live[idx])
        else:
            self.fence_menu(e)

    def on_motion(self, e):
        kind, idx = self.hit(e)
        new = idx if kind == "item" else None
        if new != self.hover:
            self.hover = new
            self.draw_back()

    def on_wheel(self, e):
        if self.max_scroll():
            self.scroll += -int(e.delta / 120) * (self.ch // 2)
            self.layout()

    # ---------------------------------------------------------------- roll up / peek (one box open at a time)
    def toggle_roll(self):
        self.d["rolled"] = not self.d.get("rolled")
        self.peeking = False
        if not self.d["rolled"]:
            self.app.close_peeks(except_fence=self)
            self.app.raise_fence(self)
        self.layout()
        self.app.save()

    def _enter(self, _):
        if self.d.get("rolled") and not self.peeking and not self.app.blocks_peek(self):
            self.peeking = True
            self.app.raise_fence(self)
            self.layout()

    def _leave(self, _):
        x, y = self.back.winfo_pointerxy()
        if not self.contains(x, y):
            if self.hover is not None:
                self.hover = None
                self.draw_back()
            if self.peeking:
                self.peeking = False
                self.layout()

    def set_open_dir(self, mode):
        self.d["open_dir"] = mode
        self.layout()
        self.app.save()

    # ---------------------------------------------------------------- menus
    def menu(self):
        return tk.Menu(self.back, tearoff=0, bg=C["card"], fg=C["text"], activebackground=C["sel"], activeforeground=C["accent"], bd=1)

    def item_menu(self, e, it):
        m = self.menu()
        m.add_command(label="Open", command=lambda: self.app.open_item(it))
        if it["type"] == "path":
            m.add_command(label="Open file location", command=lambda: subprocess.Popen(["explorer", "/select,", it["path"]]))
            m.add_command(label="Copy path", command=lambda: (self.app.root.clipboard_clear(), self.app.root.clipboard_append(it["path"])))
        mv = self.menu()
        for f in self.app.fences:
            if f is not self:
                mv.add_command(label=f.d["name"], command=lambda f=f: self.app.move_item(it, self, f))
        m.add_cascade(label="Move to fence", menu=mv)
        m.add_separator()
        if it["type"] == "path" and os.path.dirname(os.path.normcase(it["path"])) in (os.path.normcase(DESKTOP), os.path.normcase(PUBLIC_DESKTOP)):
            m.add_command(label="Send to Inbox", command=lambda: self.app.move_item(it, self, self.app.inbox()))
        else:
            m.add_command(label="Remove from fence", command=lambda: self.app.remove_item(it, self))
        m.tk_popup(e.x_root, e.y_root)

    def fence_menu(self, e):
        m = self.menu()
        m.add_command(label="Rename fence…", command=self.rename)
        col = self.menu()
        for n, h in PALETTE:
            col.add_command(label=f"● {n}", foreground=h, command=lambda h=h: (self.d.update(color=h), self.draw_back(), self.app.save()))
        m.add_cascade(label="Colour", menu=col)
        m.add_command(label="Roll up" if not self.d.get("rolled") else "Unroll", command=self.toggle_roll)
        od = self.menu()
        cur = self.d.get("open_dir", "auto")
        for key, label in (("auto", "Automatic (upwards in the lower half of the screen)"), ("down", "Downwards"), ("up", "Upwards")):
            od.add_command(label=("✓ " if cur == key else "   ") + label, command=lambda k=key: self.set_open_dir(k))
        m.add_cascade(label="Open direction", menu=od)
        m.add_command(label="Sort A → Z", command=self.sort)
        m.add_command(label="Fit size to contents", command=self.fit)
        m.add_separator()
        m.add_command(label="Add a file or program…", command=self.add_file)
        m.add_command(label="Add a folder…", command=self.add_folder)
        m.add_command(label="Add a web link…", command=self.add_link)
        m.add_separator()
        m.add_command(label="New fence", command=lambda: self.app.new_fence(e.x_root + 20, e.y_root + 20))
        if not self.d.get("inbox"):
            m.add_command(label="Delete this fence (items go to Inbox)", command=lambda: self.app.delete_fence(self))
        m.add_separator()
        self.app.global_menu_items(m)
        m.tk_popup(e.x_root, e.y_root)

    def fit(self):
        cols = self.cols()
        rows = max(1, -(-len(self.live) // cols))
        self.d["w"] = 12 + cols * self.cw
        self.d["h"] = TITLE_H + 12 + rows * self.ch
        self.scroll = 0
        self.layout()
        self.app.save()

    def rename(self):
        n = simpledialog.askstring(APP, "Fence name:", initialvalue=self.d["name"], parent=self.app.root)
        if n and n.strip():
            self.d["name"] = n.strip()[:40]
            self.render()
            self.app.save()

    def sort(self):
        self.d["items"].sort(key=lambda it: item_name(it).lower())
        self.render()
        self.app.save()

    def add_file(self):
        p = filedialog.askopenfilename(parent=self.app.root, title="Pick a file or program to show in this fence")
        if p:
            self.app.add_item({"type": "path", "path": os.path.normpath(p)}, self)

    def add_folder(self):
        p = filedialog.askdirectory(parent=self.app.root, title="Pick a folder to show in this fence")
        if p:
            self.app.add_item({"type": "path", "path": os.path.normpath(p)}, self)

    def add_link(self):
        u = simpledialog.askstring(APP, "Web address (e.g. https://example.com):", parent=self.app.root)
        if not u:
            return
        n = simpledialog.askstring(APP, "Label:", initialvalue=re.sub(r"^https?://", "", u).split("/")[0], parent=self.app.root)
        if n:
            self.app.add_item({"type": "link", "name": n.strip(), "target": u.strip(), "icon_from": ".url"}, self)

    def show(self, visible):
        for w in (self.back, self.top):
            w.deiconify() if visible else w.withdraw()

    def contains(self, x, y):
        wy = self.win_y()
        return self.d["x"] <= x < self.d["x"] + self.d["w"] and wy <= y < wy + self.height_now()

    def destroy(self):
        self.top.destroy()
        self.back.destroy()


# =====================================================================================================
# The app
# =====================================================================================================
class TidyDesk:
    def __init__(self, root):
        self.root = root
        root.withdraw()
        ole32.CoInitialize(None)
        self.cfg = load_config()
        first_run = self.cfg is None
        if first_run:
            if os.path.exists(CFG_FILE):       # never silently replace a saved layout: keep a copy first
                try:
                    import shutil
                    shutil.copy2(CFG_FILE, CFG_FILE + f".unreadable-{time.strftime('%Y%m%d-%H%M%S')}.json")
                except Exception:
                    pass
            self.cfg = default_config()
            save_config(self.cfg)
        elif self.cfg.get("version", 1) < 2:                 # v1 settings: 40px icons, whole-window fade -> glass + medium icons
            self.cfg["version"], self.cfg["opacity"] = 2, 0.6
            self.cfg["icon_size"] = 40
            self.resize_all(ICON, rebuild=False)
            save_config(self.cfg)
        if self.cfg.get("version", 1) < 3:                    # v3: d["y"] is the title bar; boxes in the lower half open upwards
            for d in self.cfg["fences"]:
                _, top, _, bottom = work_area(d["x"] + d["w"] // 2, d["y"] + d["h"] // 2)
                if not d.get("rolled") and d["y"] + d["h"] / 2 > (top + bottom) / 2:
                    d["y"] = min(d["y"] + d["h"] - TITLE_H, bottom - TITLE_H)   # title bar goes where the box's bottom edge was
            self.cfg["version"] = 3
            save_config(self.cfg)
        _, cw, ch = self.sizes()
        for d in self.cfg["fences"]:                          # every box is a whole number of icon cells,
            snap_size(d, cw, ch)                              # and sits on the same 10px grid used when dragging
            d["x"], d["y"] = round(d["x"] / 10) * 10, round(d["y"] / 10) * 10
        self.icons, self.fences, self.hidden, self.on_top = {}, [], False, None
        self.q, self.drag = queue.Queue(), None
        for d in self.cfg["fences"]:
            self.fences.append(Fence(self, d))
        if self.cfg.get("hide_desktop_icons", True):
            set_desktop_icons(False)
        self.sync_desktop(initial=True)
        DesktopDoubleClick(lambda: self.q.put(self.toggle_all))
        self.root.after(250, self.tick_layer)
        self.root.after(3000, self.tick_watch)
        self.root.after(100, self.pump)
        root.protocol("WM_DELETE_WINDOW", self.quit)

    # ---- plumbing
    def pump(self):
        while True:
            try:
                self.q.get_nowait()()
            except queue.Empty:
                break
            except Exception as e:
                print("ui:", e)
        self.root.after(100, self.pump)

    def save(self):
        self.cfg["fences"] = [f.d for f in self.fences]
        save_config(self.cfg)

    def inbox(self):
        f = next((f for f in self.fences if f.d.get("inbox")), None)
        if not f:
            _, cw, ch = self.sizes()
            d = {"id": new_id(), "name": "Inbox", "color": "#94a3b8", "x": 410, "y": 520, "w": 12 + 4 * cw,
                 "h": TITLE_H + 12 + ch, "items": [], "rolled": False, "inbox": True, "cols": 4}
            self.cfg["fences"].append(d)
            f = Fence(self, d)
            self.fences.append(f)
        return f

    # ---- icons
    def sizes(self):
        px = self.cfg.get("icon_size", ICON)
        px = px if px in SIZES else ICON
        return (px,) + SIZES[px]

    def icon_for(self, it, size=None):
        size = size or self.sizes()[0]
        key = (it.get("icon_from") or it.get("path") or it.get("target"), size)
        if key in self.icons:
            return self.icons[key]
        png = None
        src = it.get("icon_from") or it.get("path")
        if src and src.startswith("."):
            png = ext_icon_png(src, size, KEY_RGB)
        elif src and os.path.exists(src):
            png = shell_icon_png(src, size, KEY_RGB, thumbnails=not src.lower().endswith((".exe", ".lnk")))
        if not png:
            png = ext_icon_png(".url" if it["type"] == "link" else ".txt", size, KEY_RGB)
        img = tk.PhotoImage(data=base64.b64encode(png).decode()) if png else tk.PhotoImage(width=size, height=size)
        self.icons[key] = img
        return img

    def resize_all(self, new_px, rebuild=True):
        """Change icon size: every fence keeps its number of columns and shrinks/grows to fit."""
        old_px = self.cfg.get("icon_size", ICON)
        ocw, och = SIZES.get(old_px, SIZES[40])
        ncw, nch = SIZES[new_px]
        for d in self.cfg["fences"]:
            cols = max(1, round((d["w"] - 12) / ocw))
            rows = max(1, round((d["h"] - TITLE_H - 12) / och))
            d["w"], d["h"] = 12 + cols * ncw, TITLE_H + 12 + rows * nch
        self.cfg["icon_size"] = new_px
        if rebuild:
            for f in self.fences:
                f.destroy()
            self.fences = [Fence(self, d) for d in self.cfg["fences"]]
            self.on_top = None
            self.save()

    # ---- desktop sync: every desktop item lives in exactly one fence
    def desktop_items(self):
        out = []
        for d in (DESKTOP, PUBLIC_DESKTOP):
            try:
                for n in os.listdir(d):
                    if n.lower() in ("desktop.ini", "thumbs.db") or n.startswith("~$"):
                        continue
                    out.append(os.path.join(d, n))
            except OSError:
                pass
        return out

    def sync_desktop(self, initial=False):
        known = {item_key(it) for f in self.fences for it in f.items()}
        added = []
        for p in self.desktop_items():
            if "p:" + os.path.normcase(p) in known:
                continue
            ext = os.path.splitext(p)[1].lower()
            target = None
            for r in self.cfg.get("rules", []):
                if ext in r.get("ext", []):
                    target = next((f for f in self.fences if f.d["name"].lower() == r["fence"].lower()), None)
                    if target:
                        break
            target = target or self.inbox()
            target.d["items"].append({"type": "path", "path": p})
            added.append(target)
        changed = set(added)
        for f in self.fences:                       # drop items whose file was deleted from the desktop
            before = len(f.d["items"])
            f.d["items"] = [it for it in f.items() if not (it["type"] == "path" and not os.path.exists(it["path"])
                                                           and os.path.dirname(os.path.normcase(it["path"])) in
                                                           (os.path.normcase(DESKTOP), os.path.normcase(PUBLIC_DESKTOP)))]
            if len(f.d["items"]) != before:
                changed.add(f)
        for f in changed:
            f.render()
        if changed or initial:
            self.save()

    def tick_watch(self):
        try:
            self.sync_desktop()
        except Exception as e:
            print("sync:", e)
        self.root.after(3000, self.tick_watch)

    # ---- keep fences on the desktop layer (behind windows, but above the desktop when you Show Desktop)
    def tick_layer(self):
        for f in self.fences:
            try:
                f.fix_position()
            except Exception as e:
                print("fix:", e)
        try:
            fg = user32.GetForegroundWindow()
            on_desktop = window_class(fg) in ("WorkerW", "Progman")
            if on_desktop != self.on_top:
                self.on_top = on_desktop
                flags = 0x0001 | 0x0002 | 0x0010                    # no size / no move / no activate
                for f in self.fences:
                    if on_desktop:
                        for h in f.hwnds:                           # glass first, then icons above it
                            user32.SetWindowPos(h, wintypes.HWND(-1), 0, 0, 0, 0, flags)
                    else:
                        for h in f.hwnds:
                            user32.SetWindowPos(h, wintypes.HWND(-2), 0, 0, 0, 0, flags)
                        user32.SetWindowPos(f.hb, wintypes.HWND(1), 0, 0, 0, 0, flags)
                        user32.SetWindowPos(f.ht, wintypes.HWND(1), 0, 0, 0, 0, flags)
                        user32.SetWindowPos(f.hb, f.ht, 0, 0, 0, 0, flags)   # glass directly below its icons
        except Exception as e:
            print("layer:", e)
        self.root.after(250, self.tick_layer)

    # ---- actions
    def open_item(self, it):
        try:
            os.startfile(it["path"] if it["type"] == "path" else it["target"])
        except OSError as e:
            print("open:", e)

    def move_item(self, it, src, dst):
        if it in src.d["items"]:
            src.d["items"].remove(it)
        dst.d["items"].append(it)
        src.render()
        dst.render()
        self.save()

    def remove_item(self, it, f):
        f.d["items"].remove(it)
        f.render()
        self.save()

    def add_item(self, it, f):
        if item_key(it) in {item_key(x) for g in self.fences for x in g.items()}:
            return
        f.d["items"].append(it)
        f.render()
        self.save()

    def new_fence(self, x, y):
        n = simpledialog.askstring(APP, "Name for the new fence:", parent=self.root)
        if not n:
            return
        _, cw, ch = self.sizes()
        d = {"id": new_id(), "name": n.strip()[:40], "color": PALETTE[len(self.fences) % len(PALETTE)][1], "x": x, "y": y,
             "w": 12 + 3 * cw, "h": TITLE_H + 12 + ch, "items": [], "rolled": False, "cols": 3}
        self.cfg["fences"].append(d)
        self.fences.append(Fence(self, d))
        self.on_top = None
        self.save()

    def delete_fence(self, f):
        inbox = self.inbox()
        inbox.d["items"] += [it for it in f.items() if it["type"] == "path"]
        self.fences.remove(f)
        f.destroy()
        inbox.render()
        self.save()

    # ---- one box open at a time
    def blocks_peek(self, me):
        """Hovering `me` should NOT open it if another box is already peeking, or the mouse is really over another open box."""
        x, y = self.root.winfo_pointerxy()
        for g in self.fences:
            if g is me:
                continue
            if g.peeking or (g.is_open() and g.contains(x, y)):
                return True
        return False

    def close_peeks(self, except_fence=None):
        for g in self.fences:
            if g is not except_fence and g.peeking:
                g.peeking = False
                g.layout()

    def raise_fence(self, f):
        """Put an opened box above the other boxes (still behind normal app windows)."""
        flags = 0x0001 | 0x0002 | 0x0010
        if self.on_top:                                            # Show Desktop mode: bring it to the front of the fences
            for h in f.hwnds:
                user32.SetWindowPos(h, wintypes.HWND(-1), 0, 0, 0, 0, flags)
        else:                                                      # normal: push every other box to the very back
            for g in self.fences:
                if g is not f:
                    user32.SetWindowPos(g.ht, wintypes.HWND(1), 0, 0, 0, 0, flags)   # icons to the back...
                    user32.SetWindowPos(g.hb, wintypes.HWND(1), 0, 0, 0, 0, flags)   # ...then its glass behind them

    def toggle_all(self):
        self.hidden = not self.hidden
        for f in self.fences:
            f.show(not self.hidden)
        self.on_top = None

    def set_hide_icons(self, hide):
        self.cfg["hide_desktop_icons"] = hide
        set_desktop_icons(not hide)
        self.save()

    def set_opacity(self, a):
        self.cfg["opacity"] = a
        for f in self.fences:
            f.back.attributes("-alpha", a)                      # only the glass fades; icons stay solid
        self.save()

    def global_menu_items(self, m):
        hide = tk.BooleanVar(value=self.cfg.get("hide_desktop_icons", True))
        m.add_checkbutton(label="Hide the normal desktop icons", variable=hide, command=lambda: self.set_hide_icons(hide.get()))
        op = tk.Menu(m, tearoff=0, bg=C["card"], fg=C["text"], activebackground=C["sel"])
        cur = self.cfg.get("opacity", 0.6)
        for label, a in (("Solid", 1.0), ("Light glass (85%)", 0.85), ("Glass (70%)", 0.7), ("See-through (60%)", 0.6),
                         ("Very see-through (45%)", 0.45), ("Almost clear (30%)", 0.3)):
            op.add_command(label=("✓ " if abs(cur - a) < 0.01 else "   ") + label, command=lambda a=a: self.set_opacity(a))
        m.add_cascade(label="Background see-through", menu=op)
        sz = tk.Menu(m, tearoff=0, bg=C["card"], fg=C["text"], activebackground=C["sel"])
        for px, name in SIZE_NAMES.items():
            sz.add_command(label=("✓ " if self.sizes()[0] == px else "   ") + f"{name} icons", command=lambda px=px: self.resize_all(px))
        m.add_cascade(label="Icon size", menu=sz)
        m.add_command(label="Hide all fences  (or double-click the desktop)", command=self.toggle_all)
        m.add_separator()
        m.add_command(label="Quit TidyDesk (shows desktop icons again)", command=self.quit)

    # ---- dragging items between fences
    def drag_start(self, e, fence, it):
        self.drag = {"from": fence, "item": it, "x": e.x_root, "y": e.y_root, "ghost": None}

    def drag_move(self, e):
        d = self.drag
        if not d:
            return
        if not d["ghost"] and (abs(e.x_root - d["x"]) > 8 or abs(e.y_root - d["y"]) > 8):
            g = tk.Toplevel(self.root)
            g.overrideredirect(True)
            g.attributes("-alpha", 0.8)
            g.attributes("-topmost", True)
            tk.Label(g, image=self.icon_for(d["item"]), text=item_name(d["item"])[:20], compound="top", font=(FONT, 8),
                     fg=C["text"], bg=C["tile_hi"], padx=6, pady=4).pack()
            d["ghost"] = g
        if d["ghost"]:
            d["ghost"].geometry(f"+{e.x_root + 8}+{e.y_root + 8}")

    def drag_end(self, e):
        d, self.drag = self.drag, None
        if not d or not d["ghost"]:
            return
        d["ghost"].destroy()
        for f in self.fences:
            if f is d["from"]:
                continue
            if f.contains(e.x_root, e.y_root):
                self.move_item(d["item"], d["from"], f)
                return

    def show(self):
        if self.hidden:
            self.toggle_all()

    def quit(self):
        try:
            self.save()
        finally:
            set_desktop_icons(True)
            self.root.destroy()


def claim_single_instance(on_show):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.settimeout(None)
    try:
        srv.bind(("127.0.0.1", INSTANCE_PORT))
    except OSError:
        try:
            with socket.create_connection(("127.0.0.1", INSTANCE_PORT), timeout=2) as c:
                c.sendall(b"show")
        except OSError:
            pass
        return False
    srv.listen(2)
    _KEEP.append(srv)

    def serve():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            try:
                with conn:
                    conn.settimeout(2)
                    if conn.recv(8).startswith(b"show"):
                        on_show()
            except OSError:
                continue
    threading.Thread(target=serve, daemon=True).start()
    return True


_KEEP = []

if __name__ == "__main__":
    holder = {}
    if not claim_single_instance(lambda: holder["app"].q.put(holder["app"].show) if "app" in holder else None):
        sys.exit(0)
    root = tk.Tk()
    try:
        holder["app"] = TidyDesk(root)
        root.mainloop()
    finally:
        set_desktop_icons(True)          # never leave the desktop without icons if something goes wrong
