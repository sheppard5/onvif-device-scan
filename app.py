# -*- coding: utf-8 -*-
"""
ONVIF Device Scan — an app for discovering and managing IP video-surveillance
cameras on the local network. Dark interface.

Run:  python app.py
Dependencies: standard library. Pillow is optional (snapshots / live preview),
OpenCV is optional (USB cameras; the app offers to install it on demand).
"""

import csv
import io
import math
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import webbrowser
from datetime import datetime, timezone

import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import onvif_client as oc
import store
import webscan

try:
    from PIL import Image, ImageTk  # optional
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

APP_TITLE = "ONVIF Device Scan"
PTZ_SPEED = 0.5

# Common factory default logins/passwords for IP cameras (publicly known
# vendor values). For accessing your own / client equipment only. The factory
# password should be changed right after setting the camera up.
DEFAULT_CREDENTIALS = [
    ("Hikvision (new)",       "admin", ""),          # password is set at activation
    ("Hikvision (old)",       "admin", "12345"),
    ("Dahua",                 "admin", "admin"),
    ("Dahua (new)",           "admin", "admin123"),
    ("Axis",                  "root",  "pass"),
    ("Reolink",               "admin", ""),
    ("Uniview",               "admin", "123456"),
    ("TP-Link / Tapo",        "admin", "admin"),
    ("Foscam",                "admin", ""),
    ("Vivotek",               "root",  ""),
    ("Amcrest",               "admin", "admin"),
    ("Hanwha / Wisenet",      "admin", "4321"),
    ("Bosch",                 "service", "service"),
    ("ONVIF (common 1)",      "admin", "admin"),
    ("ONVIF (common 2)",      "admin", "123456"),
]

# ----------------------------------------------------------------- palette --
def _shade(hexc, factor):
    """Lighten (factor > 1) or darken (factor < 1) a #rrggbb colour."""
    try:
        h = hexc.lstrip("#")
        r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
        clamp = lambda v: max(0, min(255, int(v * factor)))
        return "#%02x%02x%02x" % (clamp(r), clamp(g), clamp(b))
    except Exception:
        return hexc


def _ideal_fg(hexc):
    """Pick black or white text for best contrast on the given background."""
    try:
        h = hexc.lstrip("#")
        r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
        return "#000000" if (0.299 * r + 0.587 * g + 0.114 * b) > 150 else "#ffffff"
    except Exception:
        return "#ffffff"


def _build_palette():
    """Build a Fluent-style palette that follows the current Windows theme
    (light/dark) and the system accent colour. Falls back to light off Windows."""
    mode, accent = store.windows_theme()
    if mode == "dark":
        p = {
            "bg":     "#202020",   # window background (Mica dark)
            "panel":  "#2b2b2b",   # panels / cards
            "panel2": "#333333",   # fields / inner cards
            "border": "#3d3d3d",
            "accent": accent or "#4cc2ff",
            "text":   "#f2f2f2",
            "muted":  "#a6a6a6",
            "ok":     "#6ccb5f",
            "black":  "#000000",   # video area
        }
        p["accent2"] = _shade(p["accent"], 1.15)   # hover: lighter
    else:
        p = {
            "bg":     "#f3f3f3",   # window background (Mica light)
            "panel":  "#ffffff",   # panels / cards
            "panel2": "#eef0f2",   # fields / inner cards
            "border": "#e2e2e2",
            "accent": accent or "#005fb8",
            "text":   "#1b1b1b",
            "muted":  "#5d5d5d",
            "ok":     "#0f7b0f",
            "black":  "#000000",   # video area
        }
        p["accent2"] = _shade(p["accent"], 0.88)   # hover: darker
    p["accent_fg"] = _ideal_fg(p["accent"])
    p["mode"] = mode
    return p


C = _build_palette()
FONT = ("Segoe UI", 10)
FONT_B = ("Segoe UI", 10, "bold")
FONT_H = ("Segoe UI", 15, "bold")


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("1220x780")
        self.minsize(980, 640)
        self.configure(bg=C["bg"])

        self.devices = {}
        self.dev_rows = {}            # key -> (row, labels) in the left list
        self.profiles = []
        self.profile_tokens = []
        self.current_key = None
        self.ui_queue = queue.Queue()
        self._snapshot_img = None
        self._last_jpeg = None
        self._snap_uri_cache = {}
        self.live_on = False
        self._live_busy = False
        self._live_errors = 0
        self._live_gen = 0        # generation of the "Live" loop; bump invalidates old
        self.var_user = tk.StringVar(value="admin")
        self.var_pass = tk.StringVar()
        self.var_autostart = tk.BooleanVar(value=False)

        self.order = []           # ordered list of device keys (display order)
        self.cam_creds = {}       # key -> (username, password), saved per camera
        self.cam_hidden = set()   # keys hidden from the All-cameras grid
        self._grid_uris = {}      # key -> snapshot URI cache (for the grid/fullscreen)
        self._range_win = None    # the "Scan IP range" dialog, when open
        self.config = store.load()

        self._setup_style()
        self._set_window_icon()
        self._build_ui()
        self._install_clipboard_fix()
        self._load_saved_cameras()
        self._apply_saved_geometry()
        self.var_autostart.set(store.get_autostart())
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._drain_queue)

    def _install_clipboard_fix(self):
        """Make Ctrl+C/V/X/A work in all entry fields regardless of the
        active keyboard layout. On non-Latin layouts (Ukrainian, Russian…)
        the key under 'V' no longer produces keysym 'v', so Tk's default
        <Control-v> binding never fires. We bind the generic
        <Control-KeyPress> and dispatch on the physical keycode instead."""
        def handler(event):
            w = event.widget
            kc = event.keycode
            if kc == 86:                      # V — paste
                try:
                    text = w.clipboard_get()
                except tk.TclError:
                    return "break"
                try:
                    w.delete("sel.first", "sel.last")
                except tk.TclError:
                    pass
                try:
                    w.insert("insert", text)
                except tk.TclError:
                    pass
                return "break"
            if kc == 67:                      # C — copy
                try:
                    sel = w.selection_get()
                    w.clipboard_clear()
                    w.clipboard_append(sel)
                except tk.TclError:
                    pass
                return "break"
            if kc == 88:                      # X — cut
                try:
                    sel = w.selection_get()
                    w.clipboard_clear()
                    w.clipboard_append(sel)
                    w.delete("sel.first", "sel.last")
                except tk.TclError:
                    pass
                return "break"
            if kc == 65:                      # A — select all
                try:
                    w.select_range(0, "end")
                    w.icursor("end")
                except tk.TclError:
                    pass
                return "break"
            return None
        for cls in ("TEntry", "Entry", "TCombobox"):
            self.bind_class(cls, "<Control-KeyPress>", handler)

    def _set_window_icon(self):
        try:
            ico = self._icon_path()
            if ico:
                self.iconbitmap(ico)
        except Exception:
            pass

    def _icon_path(self):
        base = getattr(sys, "_MEIPASS",
                       os.path.dirname(os.path.abspath(sys.argv[0] or __file__)))
        ico = os.path.join(base, "icon.ico")
        if not os.path.exists(ico):
            ico = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.ico")
        return ico if os.path.exists(ico) else None

    def _apply_saved_geometry(self):
        geo = self.config.get("geometry")
        if geo:
            try:
                self.geometry(geo)
            except Exception:
                pass

    def _on_close(self):
        try:
            self.config["geometry"] = self.geometry()
            store.save(self.config)
        except Exception:
            pass
        self.destroy()

    # ------------------------------------------------------------ autostart --
    def _autostart_cmd(self):
        if getattr(sys, "frozen", False):          # running as the built .exe
            return '"%s"' % sys.executable
        pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        if not os.path.exists(pyw):
            pyw = sys.executable
        return '"%s" "%s"' % (pyw, os.path.abspath(sys.argv[0]))

    def _toggle_autostart(self):
        on = self.var_autostart.get()
        if store.set_autostart(on, self._autostart_cmd()):
            self.config["autostart"] = on
            store.save(self.config)
            self.log("Start with Windows: %s" % ("enabled" if on else "disabled"))
        else:
            self.var_autostart.set(not on)
            self.log("Could not change the Windows startup setting")

    # ------------------------------------------------------------- style --
    def _setup_style(self):
        self.option_add("*Font", FONT)
        self.option_add("*TCombobox*Listbox.background", C["panel2"])
        self.option_add("*TCombobox*Listbox.foreground", C["text"])
        self.option_add("*TCombobox*Listbox.selectBackground", C["accent"])
        st = ttk.Style(self)
        st.theme_use("clam")
        st.configure(".", background=C["bg"], foreground=C["text"],
                     fieldbackground=C["panel2"], bordercolor=C["border"],
                     lightcolor=C["panel"], darkcolor=C["panel"], font=FONT)
        st.configure("TFrame", background=C["bg"])
        st.configure("Panel.TFrame", background=C["panel"])
        st.configure("TLabel", background=C["bg"], foreground=C["text"])
        st.configure("Panel.TLabel", background=C["panel"])
        st.configure("Muted.TLabel", background=C["panel"], foreground=C["muted"])
        st.configure("H1.TLabel", background=C["panel"], font=FONT_H)

        st.configure("TButton", background=C["panel2"], foreground=C["text"],
                     borderwidth=1, focusthickness=0, padding=(12, 7),
                     bordercolor=C["border"], lightcolor=C["panel2"],
                     darkcolor=C["panel2"])
        st.map("TButton", background=[("active", C["border"])])
        st.configure("Accent.TButton", background=C["accent"],
                     foreground=C["accent_fg"], borderwidth=0)
        st.map("Accent.TButton", background=[("active", C["accent2"])],
               foreground=[("active", C["accent_fg"])])
        st.configure("PTZ.TButton", padding=(10, 10), font=("Segoe UI", 12))

        st.configure("TNotebook", background=C["panel"], borderwidth=0)
        st.configure("TNotebook.Tab", background=C["panel"], foreground=C["muted"],
                     padding=(16, 9), borderwidth=0, font=FONT)
        st.map("TNotebook.Tab",
               background=[("selected", C["panel2"])],
               foreground=[("selected", C["text"])])

        st.configure("TEntry", insertcolor=C["text"], padding=6,
                     fieldbackground=C["panel2"], foreground=C["text"],
                     bordercolor=C["border"], lightcolor=C["border"],
                     darkcolor=C["border"])
        st.configure("TCombobox", arrowcolor=C["text"], padding=5,
                     fieldbackground=C["panel2"], foreground=C["text"],
                     bordercolor=C["border"])
        st.map("TCombobox", fieldbackground=[("readonly", C["panel2"])],
               foreground=[("readonly", C["text"])])

        st.configure("Treeview", background=C["panel2"], foreground=C["text"],
                     fieldbackground=C["panel2"], borderwidth=0, rowheight=26)
        st.configure("Treeview.Heading", background=C["panel"],
                     foreground=C["muted"], borderwidth=0)
        st.map("Treeview", background=[("selected", C["accent"])],
               foreground=[("selected", C["accent_fg"])])
        st.configure("Vertical.TScrollbar", background=C["border"],
                     troughcolor=C["panel"], borderwidth=0, arrowcolor=C["muted"])

    # ---------------------------------------------------------------- UI --
    def _build_ui(self):
        # ── top bar ──────────────────────────────────────────────────────
        top = tk.Frame(self, bg=C["bg"])
        top.pack(fill="x", padx=12, pady=(10, 8))
        tk.Label(top, text="◈", bg=C["bg"], fg=C["accent"],
                 font=("Segoe UI", 16, "bold")).pack(side="left")
        tk.Label(top, text=APP_TITLE, bg=C["bg"], fg=C["text"],
                 font=("Segoe UI", 13, "bold")).pack(side="left", padx=(6, 18))
        ttk.Button(top, text="🔍  Scan network", style="Accent.TButton",
                   command=self.scan).pack(side="left")
        self.btn_scan_ref = top.winfo_children()[-1]
        ttk.Button(top, text="🌐  Scan range", style="Accent.TButton",
                   command=self.open_range_scan).pack(side="left", padx=8)
        ttk.Button(top, text="＋  Add by IP",
                   command=self.add_manual).pack(side="left")
        ttk.Button(top, text="▦  All cameras", style="Accent.TButton",
                   command=self.open_grid).pack(side="left", padx=(8, 0))
        ttk.Button(top, text="🗎  Export CSV",
                   command=self.export_csv).pack(side="right")
        tk.Checkbutton(top, text="Start with Windows", variable=self.var_autostart,
                       command=self._toggle_autostart, bg=C["bg"], fg=C["muted"],
                       activebackground=C["bg"], activeforeground=C["text"],
                       selectcolor=C["panel2"]).pack(side="right", padx=10)

        # ── main area ────────────────────────────────────────────────────
        body = tk.Frame(self, bg=C["bg"])
        body.pack(fill="both", expand=True, padx=12)

        # left sidebar: devices
        side = tk.Frame(body, bg=C["panel"], width=280)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        dhdr = tk.Frame(side, bg=C["panel"])
        dhdr.pack(fill="x", padx=14, pady=(12, 6))
        tk.Label(dhdr, text="Devices", bg=C["panel"], fg=C["text"],
                 font=FONT_B).pack(side="left")
        ttk.Button(dhdr, text="🗑", width=2,
                   command=self._remove_all_devices).pack(side="left", padx=(8, 0))
        ttk.Button(dhdr, text="▼", width=2,
                   command=lambda: self.move_selected(1)).pack(side="right")
        ttk.Button(dhdr, text="▲", width=2,
                   command=lambda: self.move_selected(-1)).pack(side="right", padx=(0, 2))
        tk.Label(dhdr, text="order", bg=C["panel"], fg=C["muted"],
                 font=("Segoe UI", 8)).pack(side="right", padx=4)
        sf = tk.Frame(side, bg=C["panel"])
        sf.pack(fill="x", padx=10)
        self.var_search = tk.StringVar()
        self.var_search.trace_add("write", lambda *a: self._filter_devices())
        tk.Entry(sf, textvariable=self.var_search, bg=C["panel2"],
                 fg=C["text"], insertbackground=C["text"],
                 relief="flat", font=FONT).pack(fill="x", ipady=6)
        tk.Label(sf, text="Search by name or IP", bg=C["panel"],
                 fg=C["muted"], font=("Segoe UI", 8)).pack(anchor="w")

        wrap = tk.Frame(side, bg=C["panel"])
        wrap.pack(fill="both", expand=True, pady=(6, 10))
        self.dev_canvas = tk.Canvas(wrap, bg=C["panel"], highlightthickness=0)
        vsb = ttk.Scrollbar(wrap, orient="vertical", command=self.dev_canvas.yview)
        self.dev_canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self.dev_canvas.pack(side="left", fill="both", expand=True)
        self.dev_inner = tk.Frame(self.dev_canvas, bg=C["panel"])
        self._dev_win = self.dev_canvas.create_window((0, 0), window=self.dev_inner, anchor="nw")
        self.dev_inner.bind("<Configure>", lambda e: self.dev_canvas.configure(
            scrollregion=self.dev_canvas.bbox("all")))
        self.dev_canvas.bind("<Configure>", lambda e: self.dev_canvas.itemconfigure(
            self._dev_win, width=e.width))
        # empty placeholder under the device list
        self.dev_empty = tk.Frame(self.dev_inner, bg=C["panel"])
        tk.Label(self.dev_empty, text="🎥", bg=C["panel"], fg=C["muted"],
                 font=("Segoe UI", 30)).pack(pady=(40, 6))
        tk.Label(self.dev_empty, text="No devices yet", bg=C["panel"],
                 fg=C["muted"]).pack()
        self.dev_empty.pack(fill="x")

        # right panel
        right = tk.Frame(body, bg=C["panel"])
        right.pack(side="left", fill="both", expand=True, padx=(10, 0))

        head = tk.Frame(right, bg=C["panel"])
        head.pack(fill="x", padx=16, pady=(12, 2))
        tk.Label(head, text="📷", bg=C["panel"], fg=C["muted"],
                 font=("Segoe UI", 16)).pack(side="left")
        self.lbl_devname = tk.Label(head, text="Select a device", bg=C["panel"],
                                    fg=C["text"], font=FONT_H)
        self.lbl_devname.pack(side="left", padx=(8, 14))
        self.lbl_devip = tk.Label(head, text="", bg=C["panel"], fg=C["muted"])
        self.lbl_devip.pack(side="left")

        # camera-access bar — right in the window (login/password + known passwords)
        acc = tk.Frame(right, bg=C["panel"])
        acc.pack(fill="x", padx=16, pady=(0, 6))
        tk.Label(acc, text="🔑", bg=C["panel"], fg=C["muted"]).pack(side="left")
        tk.Label(acc, text="Login", bg=C["panel"], fg=C["muted"]).pack(side="left", padx=(6, 3))
        tk.Entry(acc, textvariable=self.var_user, bg=C["panel2"], fg=C["text"],
                 insertbackground=C["text"], relief="flat", width=14).pack(
                     side="left", ipady=4)
        tk.Label(acc, text="Password", bg=C["panel"], fg=C["muted"]).pack(side="left", padx=(10, 3))
        self.ent_pass = tk.Entry(acc, textvariable=self.var_pass, show="•",
                                 bg=C["panel2"], fg=C["text"], insertbackground=C["text"],
                                 relief="flat", width=14)
        self.ent_pass.pack(side="left", ipady=4)
        self.ent_pass.bind("<Return>", lambda e: self.load_device())
        self.var_showpass = tk.BooleanVar(value=False)
        tk.Checkbutton(acc, text="show", variable=self.var_showpass,
                       bg=C["panel"], fg=C["muted"], activebackground=C["panel"],
                       activeforeground=C["text"], selectcolor=C["panel2"],
                       command=lambda: self.ent_pass.configure(
                           show="" if self.var_showpass.get() else "•")
                       ).pack(side="left", padx=(6, 10))
        ttk.Button(acc, text="Connect", style="Accent.TButton",
                   command=self.load_device).pack(side="left")

        tk.Label(acc, text="Known passwords:", bg=C["panel"],
                 fg=C["muted"]).pack(side="left", padx=(16, 3))
        self.var_defcred = tk.StringVar()
        cmb = ttk.Combobox(acc, textvariable=self.var_defcred, state="readonly",
                           width=20, values=[c[0] for c in DEFAULT_CREDENTIALS])
        cmb.pack(side="left")
        cmb.bind("<<ComboboxSelected>>", lambda e: self._apply_default_cred())

        self.nb = ttk.Notebook(right)
        self.nb.pack(fill="both", expand=True, padx=10, pady=(4, 10))

        self._build_tab_info()
        self._build_tab_media()
        self._build_tab_sys()
        # "Scan IP range" is a top-bar action (self.open_range_scan), not a
        # per-camera tab. USB-camera tab is hidden; run from source to restore.

        # ── log (collapsible) ────────────────────────────────────────────
        logbar = tk.Frame(self, bg=C["panel"])
        logbar.pack(fill="x", padx=12, pady=(6, 10))
        hdr = tk.Frame(logbar, bg=C["panel"], cursor="hand2")
        hdr.pack(fill="x")
        self.log_arrow = tk.Label(hdr, text="▸", bg=C["panel"], fg=C["muted"])
        self.log_arrow.pack(side="left", padx=(10, 4), pady=6)
        tk.Label(hdr, text="Log", bg=C["panel"], fg=C["text"],
                 font=FONT_B).pack(side="left", pady=6)
        self.status = tk.Label(hdr, text="Ready", bg=C["panel"], fg=C["muted"])
        self.status.pack(side="left", padx=16)
        for w in (hdr, self.log_arrow):
            w.bind("<Button-1>", lambda e: self._toggle_log())
        self.log_text = tk.Text(logbar, height=7, state="disabled",
                                bg=C["panel2"], fg=C["text"], relief="flat",
                                font=("Consolas", 9), insertbackground=C["text"])
        self._log_visible = False

    def _build_tab_info(self):
        tab = tk.Frame(self.nb, bg=C["panel2"])
        self.nb.add(tab, text="Info")
        # placeholder shown until a device is loaded
        self.info_empty = tk.Frame(tab, bg=C["panel2"])
        self.info_empty.pack(fill="both", expand=True)
        box = tk.Frame(self.info_empty, bg=C["panel2"])
        box.place(relx=0.5, rely=0.42, anchor="center")
        tk.Label(box, text="📷", bg=C["panel2"], fg=C["muted"],
                 font=("Segoe UI", 44)).pack()
        tk.Label(box, text="Connect a camera", bg=C["panel2"], fg=C["text"],
                 font=("Segoe UI", 16, "bold")).pack(pady=(10, 4))
        tk.Label(box, text="Scan the network or add a device by IP.",
                 bg=C["panel2"], fg=C["muted"]).pack()
        pbtn = tk.Frame(box, bg=C["panel2"])
        pbtn.pack(pady=14)
        ttk.Button(pbtn, text="🔍  Scan network", style="Accent.TButton",
                   command=self.scan).pack(side="left", padx=6)
        ttk.Button(pbtn, text="＋  Add by IP",
                   command=self.add_manual).pack(side="left", padx=6)
        # real info text (hidden until a device loads)
        self.info_text = tk.Text(tab, wrap="word", state="disabled",
                                 bg=C["panel2"], fg=C["text"], relief="flat",
                                 font=FONT, padx=14, pady=12,
                                 insertbackground=C["text"])

    def _build_tab_media(self):
        tab = tk.Frame(self.nb, bg=C["panel2"])
        self.nb.add(tab, text="Video & snapshots")

        left = tk.Frame(tab, bg=C["panel2"])
        left.pack(side="left", fill="both", expand=True, padx=12, pady=10)

        row = tk.Frame(left, bg=C["panel2"])
        row.pack(fill="x")
        self.var_profile = tk.StringVar()
        self.cmb_profile = ttk.Combobox(row, textvariable=self.var_profile,
                                        state="readonly", width=24)
        self.cmb_profile.pack(side="left")
        self.cmb_profile.bind("<<ComboboxSelected>>", lambda e: self._update_stream_info())
        self.lbl_stream = tk.Label(row, text="", bg=C["panel2"], fg=C["muted"])
        self.lbl_stream.pack(side="left", padx=14)

        self.preview = tk.Frame(left, bg=C["black"])
        self.preview.pack(fill="both", expand=True, pady=8)
        # the preview area's size is driven by window layout, not by its content —
        # otherwise each new frame grows the label and the window keeps expanding
        self.preview.pack_propagate(False)
        self.snapshot_label = tk.Label(self.preview, bg=C["black"], fg=C["muted"],
                                       text="Press «Snapshot» or «Live»")
        self.snapshot_label.pack(fill="both", expand=True)
        self.live_badge = tk.Label(self.preview, text=" ● Live ", bg="#20262e",
                                   fg=C["ok"], font=("Segoe UI", 9, "bold"))

        btns = tk.Frame(left, bg=C["panel2"])
        btns.pack(fill="x")
        ttk.Button(btns, text="📷  Snapshot", command=self.take_snapshot).pack(side="left")
        self.btn_live = ttk.Button(btns, text="●  Live", command=self.toggle_live)
        self.btn_live.pack(side="left", padx=8)
        ttk.Button(btns, text="🔗  Copy RTSP", command=self.copy_rtsp).pack(side="left")
        ttk.Button(btns, text="▶  Open in player",
                   command=self.open_player).pack(side="left", padx=8)
        ttk.Button(btns, text="⛶", width=3, command=self.fullscreen).pack(side="right")

        # PTZ on the right
        ptz = tk.Frame(tab, bg=C["panel"], width=220)
        ptz.pack(side="left", fill="y", padx=(0, 12), pady=10)
        ptz.pack_propagate(False)
        tk.Label(ptz, text="PTZ control", bg=C["panel"], fg=C["text"],
                 font=FONT_B).pack(pady=(12, 8))
        grid = tk.Frame(ptz, bg=C["panel"])
        grid.pack()
        moves = {
            "↖": (-PTZ_SPEED, PTZ_SPEED), "↑": (0, PTZ_SPEED), "↗": (PTZ_SPEED, PTZ_SPEED),
            "←": (-PTZ_SPEED, 0),                               "→": (PTZ_SPEED, 0),
            "↙": (-PTZ_SPEED, -PTZ_SPEED), "↓": (0, -PTZ_SPEED), "↘": (PTZ_SPEED, -PTZ_SPEED),
        }
        layout = ["↖↑↗", "←■→", "↙↓↘"]
        for r, rowtxt in enumerate(layout):
            for cidx, ch in enumerate(rowtxt):
                b = ttk.Button(grid, text=ch, width=3, style="PTZ.TButton")
                b.grid(row=r, column=cidx, padx=3, pady=3)
                if ch == "■":
                    b.configure(command=self.ptz_stop)
                else:
                    pan, tilt = moves[ch]
                    b.bind("<ButtonPress-1>", lambda e, p=pan, t=tilt: self.ptz_start(p, t, 0))
                    b.bind("<ButtonRelease-1>", lambda e: self.ptz_stop())
        tk.Label(ptz, text="Zoom", bg=C["panel"], fg=C["muted"]).pack(pady=(14, 4))
        zrow = tk.Frame(ptz, bg=C["panel"])
        zrow.pack()
        for label, z in (("−", -PTZ_SPEED), ("＋", PTZ_SPEED)):
            b = ttk.Button(zrow, text=label, width=4, style="PTZ.TButton")
            b.pack(side="left", padx=4)
            b.bind("<ButtonPress-1>", lambda e, zz=z: self.ptz_start(0, 0, zz))
            b.bind("<ButtonRelease-1>", lambda e: self.ptz_stop())
        tk.Label(ptz, text="Hold a button to move.\nRelease to stop.",
                 bg=C["panel"], fg=C["muted"], justify="center",
                 font=("Segoe UI", 9)).pack(side="bottom", pady=12)

    def _build_tab_sys(self):
        tab = tk.Frame(self.nb, bg=C["panel2"])
        self.nb.add(tab, text="Maintenance")

        cols = tk.Frame(tab, bg=C["panel2"])
        cols.pack(fill="both", expand=True, padx=16, pady=12)
        inner = tk.Frame(cols, bg=C["panel2"])          # left column
        inner.pack(side="left", anchor="nw")
        netcol = tk.Frame(cols, bg=C["panel2"])         # right column: network
        netcol.pack(side="left", anchor="nw", padx=(40, 0))

        # ── left column: time, reboot, firmware ──────────────────────────
        self.time_label = tk.Label(inner, text="Device time: —",
                                   bg=C["panel2"], fg=C["text"],
                                   wraplength=360, justify="left")
        self.time_label.pack(anchor="w", pady=(0, 8))
        ttk.Button(inner, text="🕒  Check time",
                   command=self.check_time).pack(anchor="w", pady=3)
        ttk.Button(inner, text="⏱  Sync time with this PC",
                   command=self.sync_time).pack(anchor="w", pady=3)
        tk.Frame(inner, bg=C["border"], height=1).pack(fill="x", pady=12)
        ttk.Button(inner, text="🔄  Reboot device",
                   command=self.reboot).pack(anchor="w", pady=3)

        tk.Frame(inner, bg=C["border"], height=1).pack(fill="x", pady=12)
        tk.Label(inner, text="Firmware", bg=C["panel2"], fg=C["text"],
                 font=FONT_B).pack(anchor="w")
        self.fw_label = tk.Label(inner, text="Current version: — (select a device)",
                                 bg=C["panel2"], fg=C["muted"])
        self.fw_label.pack(anchor="w", pady=(2, 8))
        ttk.Button(inner, text="🔎  Find firmware online",
                   command=self.firmware_search).pack(anchor="w", pady=3)
        ttk.Button(inner, text="⬆  Update firmware from file…",
                   command=self.firmware_update).pack(anchor="w", pady=3)
        tk.Label(inner,
                 text="Firmware update over ONVIF is not supported by every camera.\n"
                      "If the camera refuses it, update via its web interface. Take the\n"
                      "file only from the vendor's site and exactly for your model.",
                 bg=C["panel2"], fg=C["muted"], justify="left",
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(8, 0))

        # ── right column: network & web access ───────────────────────────
        tk.Label(netcol, text="Network", bg=C["panel2"], fg=C["text"],
                 font=FONT_B).grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Button(netcol, text="📥  Read network settings",
                   command=self.net_read).grid(row=1, column=0, columnspan=2,
                                               sticky="we", pady=(6, 10))

        def lab(r, text):
            tk.Label(netcol, text=text, bg=C["panel2"],
                     fg=C["muted"]).grid(row=r, column=0, sticky="w", pady=3)

        def ent(r, var, width=22):
            e = tk.Entry(netcol, textvariable=var, bg=C["panel"], fg=C["text"],
                         insertbackground=C["text"], relief="flat", width=width)
            e.grid(row=r, column=1, sticky="we", pady=3, ipady=4, padx=(10, 0))
            return e

        lab(2, "Interface")
        self.var_net_iface = tk.StringVar()
        self.cmb_net_iface = ttk.Combobox(netcol, textvariable=self.var_net_iface,
                                          state="readonly", width=20)
        self.cmb_net_iface.grid(row=2, column=1, sticky="we", pady=3, padx=(10, 0))
        self.cmb_net_iface.bind("<<ComboboxSelected>>", lambda e: self._net_fill_fields())
        lab(3, "MAC")
        self.lbl_net_mac = tk.Label(netcol, text="—", bg=C["panel2"], fg=C["text"])
        self.lbl_net_mac.grid(row=3, column=1, sticky="w", padx=(10, 0))

        self.var_net_dhcp = tk.BooleanVar()
        chk = tk.Checkbutton(netcol, text="Obtain IP automatically (DHCP)",
                             variable=self.var_net_dhcp, bg=C["panel2"],
                             fg=C["text"], activebackground=C["panel2"],
                             activeforeground=C["text"], selectcolor=C["panel"],
                             command=self._net_dhcp_toggled)
        chk.grid(row=4, column=0, columnspan=2, sticky="w", pady=(6, 2))

        self.var_net_ip = tk.StringVar()
        self.var_net_prefix = tk.StringVar()
        self.var_net_gw = tk.StringVar()
        self.var_net_dns = tk.StringVar()
        lab(5, "IP address")
        self.ent_net_ip = ent(5, self.var_net_ip)
        lab(6, "Mask prefix")
        self.ent_net_prefix = ent(6, self.var_net_prefix)
        tk.Label(netcol, text="(24 = 255.255.255.0)", bg=C["panel2"], fg=C["muted"],
                 font=("Segoe UI", 8)).grid(row=7, column=1, sticky="w", padx=(10, 0))
        lab(8, "Gateway")
        ent(8, self.var_net_gw)
        lab(9, "DNS (comma-separated)")
        ent(9, self.var_net_dns)

        ttk.Button(netcol, text="💾  Apply network settings",
                   style="Accent.TButton", command=self.net_apply
                   ).grid(row=10, column=0, columnspan=2, sticky="we", pady=(10, 4))

        tk.Frame(netcol, bg=C["border"], height=1).grid(
            row=11, column=0, columnspan=2, sticky="we", pady=10)
        ttk.Button(netcol, text="🌍  Open web interface in browser",
                   command=self.open_web_ui).grid(row=12, column=0, columnspan=2,
                                                  sticky="we", pady=3)
        ttk.Button(netcol, text="🧭  Open in Internet Explorer",
                   command=self.open_ie).grid(row=13, column=0, columnspan=2,
                                              sticky="we", pady=3)
        tk.Label(netcol,
                 text="IE is needed by old cameras with an ActiveX player.\n"
                      "On Windows 11 it opens via the system IE COM object.",
                 bg=C["panel2"], fg=C["muted"], justify="left",
                 font=("Segoe UI", 9)).grid(row=14, column=0, columnspan=2,
                                            sticky="w", pady=(6, 0))
        netcol.columnconfigure(1, weight=1)
        self.net_ifaces = []

    def open_range_scan(self):
        # single instance — raise the existing dialog if already open
        win = getattr(self, "_range_win", None)
        if win is not None and win.winfo_exists():
            win.deiconify()
            win.lift()
            win.focus_force()
            return
        win = tk.Toplevel(self)
        self._range_win = win
        win.title("Scan IP range — %s" % APP_TITLE)
        win.configure(bg=C["panel2"])
        win.geometry("880x520")
        try:
            win.iconbitmap(self._icon_path())
        except Exception:
            pass
        win.transient(self)

        wtop = tk.Frame(win, bg=C["panel2"])
        wtop.pack(fill="x", padx=12, pady=10)
        tk.Label(wtop, text="Range:", bg=C["panel2"], fg=C["text"]).pack(side="left")
        prefixes = webscan.local_prefixes()
        self.var_prefix = tk.StringVar(value=prefixes[0] if prefixes else "192.168.1.")
        ttk.Combobox(wtop, textvariable=self.var_prefix, values=prefixes,
                     width=28).pack(side="left", padx=6)
        self.btn_webscan = ttk.Button(wtop, text="🌐  Scan range",
                                      style="Accent.TButton", command=self.web_scan)
        self.btn_webscan.pack(side="left", padx=8)
        self.var_confirm_onvif = tk.BooleanVar(value=True)
        tk.Checkbutton(wtop, text="Confirm ONVIF", variable=self.var_confirm_onvif,
                       bg=C["panel2"], fg=C["text"], activebackground=C["panel2"],
                       activeforeground=C["text"], selectcolor=C["panel"]).pack(side="left")
        self.web_progress = tk.Label(wtop, text="", bg=C["panel2"], fg=C["muted"])
        self.web_progress.pack(side="left", padx=6)

        tk.Label(win,
                 text="Examples:   192.168.1.   ·   192.168.1.50   ·   "
                      "192.168.1.10-60   ·   192.168.1.10-192.168.1.60",
                 bg=C["panel2"], fg=C["muted"], font=("Segoe UI", 9)
                 ).pack(anchor="w", padx=14, pady=(0, 6))

        wcols = ("ports", "hint", "server")
        self.web_tree = ttk.Treeview(win, columns=wcols, show="tree headings", height=12)
        self.web_tree.heading("#0", text="IP")
        self.web_tree.heading("ports", text="Ports")
        self.web_tree.heading("hint", text="Match")
        self.web_tree.heading("server", text="Server / title")
        self.web_tree.column("#0", width=150)
        self.web_tree.column("ports", width=110)
        self.web_tree.column("hint", width=200)
        self.web_tree.column("server", width=300)
        self.web_tree.pack(fill="both", expand=True, padx=12, pady=(0, 6))
        wbtns = tk.Frame(win, bg=C["panel2"])
        wbtns.pack(fill="x", padx=12, pady=(0, 12))
        ttk.Button(wbtns, text="🌍  Open in browser",
                   command=self.web_open_browser).pack(side="left")
        ttk.Button(wbtns, text="➕  Try as ONVIF",
                   command=self.web_try_onvif).pack(side="left", padx=8)
        ttk.Button(wbtns, text="➕  Add all found", style="Accent.TButton",
                   command=self.web_add_all).pack(side="left")
        ttk.Button(wbtns, text="Close", command=win.destroy).pack(side="right")

        def _on_close():
            self._range_win = None
            win.destroy()
        win.protocol("WM_DELETE_WINDOW", _on_close)

    def _build_tab_usb(self):
        tab = tk.Frame(self.nb, bg=C["panel2"])
        self.nb.add(tab, text="USB cameras")
        utop = tk.Frame(tab, bg=C["panel2"])
        utop.pack(fill="x", padx=12, pady=10)
        ttk.Button(utop, text="🔌  Find USB cameras",
                   command=self.usb_refresh).pack(side="left")
        ttk.Button(utop, text="📷  Frame from selected",
                   command=self.usb_snapshot).pack(side="left", padx=8)
        self.usb_list = tk.Listbox(tab, height=4, bg=C["panel"], fg=C["text"],
                                   selectbackground=C["accent"], relief="flat",
                                   highlightthickness=0, font=FONT)
        self.usb_list.pack(fill="x", padx=12, pady=(0, 8))
        self.usb_label = tk.Label(
            tab, anchor="center", bg=C["black"], fg=C["muted"],
            text="USB cameras are found by probing indices (OpenCV required — "
                 "the app will offer to install it)")
        self.usb_label.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self._usb_img = None
        self._usb_indices = []

    # --------------------------------------------------------------- helpers --
    def log(self, msg):
        ts = datetime.now().strftime("%H:%M:%S")
        self.ui_queue.put(("log", "[%s] %s" % (ts, msg)))

    def set_status(self, msg):
        self.ui_queue.put(("status", msg))

    def _drain_queue(self):
        try:
            while True:
                kind, payload = self.ui_queue.get_nowait()
                if kind == "log":
                    self.log_text.configure(state="normal")
                    self.log_text.insert("end", payload + "\n")
                    self.log_text.see("end")
                    self.log_text.configure(state="disabled")
                elif kind == "status":
                    self.status.configure(text=payload)
                elif kind == "call":
                    payload()
        except queue.Empty:
            pass
        self.after(100, self._drain_queue)

    def ui(self, fn):
        self.ui_queue.put(("call", fn))

    def run_bg(self, fn, name):
        threading.Thread(target=fn, name=name, daemon=True).start()

    def client(self):
        dev = self.devices.get(self.current_key)
        if not dev:
            return None
        return oc.OnvifClient(dev, self.var_user.get().strip(), self.var_pass.get(),
                              logger=self.log)

    def _toggle_log(self):
        self._log_visible = not self._log_visible
        if self._log_visible:
            self.log_text.pack(fill="x", padx=8, pady=(0, 8))
            self.log_arrow.configure(text="▾")
        else:
            self.log_text.pack_forget()
            self.log_arrow.configure(text="▸")

    # ------------------------------------------------------- device list --
    def _add_device(self, dev):
        key = dev.epr or dev.xaddr
        if key in self.devices:
            return
        self.devices[key] = dev
        self.order.append(key)
        self.dev_empty.pack_forget()
        row = tk.Frame(self.dev_inner, bg=C["panel"], cursor="hand2")
        row.pack(fill="x")
        icon = tk.Label(row, text="📷", bg=C["panel"], fg=C["muted"])
        icon.grid(row=0, column=0, rowspan=2, padx=(14, 8), pady=8)
        name = tk.Label(row, text=dev.display_name, bg=C["panel"], fg=C["text"],
                        font=FONT_B, anchor="w")
        name.grid(row=0, column=1, sticky="w", pady=(7, 0))
        ip = tk.Label(row, text=dev.host, bg=C["panel"], fg=C["muted"],
                      font=("Segoe UI", 9), anchor="w")
        ip.grid(row=1, column=1, sticky="w", pady=(0, 7))
        row.columnconfigure(1, weight=1)
        widgets = (row, icon, name, ip)
        for w in widgets:
            w.bind("<Button-1>", lambda e, k=key: self.select_device(k))
            w.bind("<Button-3>", lambda e, k=key: self._row_menu(e, k))
        self.dev_rows[key] = widgets
        self._paint_hidden(key)

    def _paint_row(self, key, selected):
        row, icon, name, ip = self.dev_rows[key]
        bg = C["accent"] if selected else C["panel"]
        for w in (row, icon, name, ip):
            w.configure(bg=bg)
        name.configure(fg=C["accent_fg"] if selected else C["text"])
        ip.configure(fg=C["accent_fg"] if selected else C["muted"])
        icon.configure(fg=C["accent_fg"] if selected else C["muted"])

    def _filter_devices(self):
        q = self.var_search.get().strip().lower()
        for key, (row, *_rest) in self.dev_rows.items():
            dev = self.devices[key]
            show = (not q) or q in dev.display_name.lower() or q in dev.host
            if show:
                row.pack(fill="x")
            else:
                row.pack_forget()

    def select_device(self, key):
        self._stop_live()
        self.current_key = key
        for k in self.dev_rows:
            self._paint_row(k, k == key)
        dev = self.devices[key]
        # fill saved credentials for this camera, if any
        if key in self.cam_creds:
            u, p = self.cam_creds[key]
            self.var_user.set(u)
            self.var_pass.set(p)
        self.lbl_devname.configure(text=dev.display_name)
        self.lbl_devip.configure(text=dev.host)
        # drop the previous camera's frame and profiles so nothing foreign shows
        self.profiles = []
        self.profile_tokens = []
        self.cmb_profile.configure(values=[])
        self.var_profile.set("")
        self.lbl_stream.configure(text="")
        self._last_jpeg = None
        self._snapshot_img = None
        self.snapshot_label.configure(image="", text="Connecting to %s…" % dev.host)
        self.load_device()

    def _stop_live(self):
        """Stop the "Live" mode and kill the current refresh loop."""
        self.live_on = False
        self._live_gen += 1
        self._refresh_live_ui()

    # ------------------------------------------------ saved cameras / order --
    def _load_saved_cameras(self):
        for cam in self.config.get("cameras", []):
            xaddr = cam.get("xaddr", "")
            if not xaddr:
                continue
            dev = oc.Device(xaddr=xaddr, epr=cam.get("epr", ""), name=cam.get("name", ""))
            self._add_device(dev)
            key = dev.epr or dev.xaddr
            u = cam.get("username", "")
            p = store.decrypt_pw(cam.get("password", ""))
            if u or p:
                self.cam_creds[key] = (u, p)
            if cam.get("hidden"):
                self.cam_hidden.add(key)
                self._paint_hidden(key)
        if self.devices:
            self.log("Loaded %d saved camera(s)" % len(self.devices))

    def _save_config(self):
        cams = []
        for key in self.order:
            dev = self.devices.get(key)
            if not dev:
                continue
            u, p = self.cam_creds.get(key, ("", ""))
            cams.append({
                "key": key, "xaddr": dev.xaddr, "epr": dev.epr,
                "name": dev.display_name,
                "username": u,
                "password": store.encrypt_pw(p) if p else "",
                "hidden": key in self.cam_hidden,
            })
        self.config = {"cameras": cams}
        store.save(self.config)

    def move_selected(self, delta):
        key = self.current_key
        if key not in self.order:
            return
        i = self.order.index(key)
        j = i + delta
        if j < 0 or j >= len(self.order):
            return
        self.order[i], self.order[j] = self.order[j], self.order[i]
        self._repack_rows()
        self._save_config()

    def _repack_rows(self):
        for key in self.order:
            w = self.dev_rows.get(key)
            if w:
                w[0].pack_forget()
        for key in self.order:
            w = self.dev_rows.get(key)
            if w:
                w[0].pack(fill="x")

    def _remove_device(self, key):
        dev = self.devices.get(key)
        if not dev:
            return
        if not messagebox.askyesno(APP_TITLE, "Remove %s from the list?" % dev.display_name):
            return
        w = self.dev_rows.pop(key, None)
        if w:
            w[0].destroy()
        self.devices.pop(key, None)
        self.cam_creds.pop(key, None)
        self._grid_uris.pop(key, None)
        if key in self.order:
            self.order.remove(key)
        if self.current_key == key:
            self.current_key = None
        self._save_config()
        if not self.devices:
            self.dev_empty.pack(fill="x")

    def _remove_all_devices(self):
        if not self.devices:
            return
        if not messagebox.askyesno(
                APP_TITLE,
                "Remove ALL %d cameras from the list?\n\n"
                "This clears the saved list and credentials." % len(self.devices)):
            return
        for key in list(self.dev_rows):
            w = self.dev_rows.pop(key, None)
            if w:
                w[0].destroy()
        self.devices.clear()
        self.cam_creds.clear()
        self.cam_hidden.clear()
        self._grid_uris.clear()
        self.order.clear()
        self.current_key = None
        self.live_on = False
        self._save_config()
        self.dev_empty.pack(fill="x")
        try:
            self.lbl_devname.configure(text="Select a device")
            self.lbl_devip.configure(text="")
        except Exception:
            pass

    def _row_menu(self, event, key):
        self.select_device(key)
        m = tk.Menu(self, tearoff=0, bg=C["panel2"], fg=C["text"],
                    activebackground=C["accent"], activeforeground=C["accent_fg"],
                    bd=0)
        m.add_command(label="▲   Move up", command=lambda: self.move_selected(-1))
        m.add_command(label="▼   Move down", command=lambda: self.move_selected(1))
        m.add_separator()
        if key in self.cam_hidden:
            m.add_command(label="👁   Show in All-cameras",
                          command=lambda: self._toggle_hidden(key))
        else:
            m.add_command(label="🚫   Hide from All-cameras",
                          command=lambda: self._toggle_hidden(key))
        m.add_separator()
        m.add_command(label="🗑   Remove from list",
                      command=lambda: self._remove_device(key))
        try:
            m.tk_popup(event.x_root, event.y_root)
        finally:
            m.grab_release()

    def _toggle_hidden(self, key):
        if key in self.cam_hidden:
            self.cam_hidden.discard(key)
        else:
            self.cam_hidden.add(key)
        self._paint_hidden(key)
        self._save_config()

    def _paint_hidden(self, key):
        w = self.dev_rows.get(key)
        if w:
            w[1].configure(text="⊘" if key in self.cam_hidden else "📷")

    # --------------------------------------------------- multi-camera grid --
    def _snap_client(self, key):
        dev = self.devices.get(key)
        if not dev:
            return None
        u, p = self.cam_creds.get(key, (self.var_user.get().strip(), self.var_pass.get()))
        return oc.OnvifClient(dev, u, p, logger=lambda m: None)

    def _grab_snapshot(self, key):
        """Fetch one JPEG snapshot for a camera, resolving its URI once."""
        cl = self._snap_client(key)
        if not cl:
            raise oc.OnvifError("no device")
        if key not in self._grid_uris:
            cl.sync_time_offset()
            try:
                cl.get_capabilities()
            except oc.OnvifError:
                pass
            profs = cl.get_profiles()
            if not profs:
                raise oc.OnvifError("no profiles")
            self._grid_uris[key] = cl.get_snapshot_uri(profs[0]["token"])
        return cl.fetch_snapshot(self._grid_uris[key])

    def open_grid(self):
        keys = [k for k in self.order if k in self.devices and k not in self.cam_hidden]
        if not keys:
            messagebox.showinfo(APP_TITLE,
                "No visible cameras — scan/add some, or un-hide them (right-click a camera).")
            return
        if not HAS_PIL:
            messagebox.showinfo(APP_TITLE,
                "The multi-camera grid needs Pillow:\npip install pillow")
            return
        win = tk.Toplevel(self)
        win.title("All cameras — %s" % APP_TITLE)
        win.configure(bg=C["black"])
        win.geometry("1280x820")
        state = {"on": True, "imgs": {}, "cells": {}}

        def stop():
            state["on"] = False

        cols = max(1, math.ceil(math.sqrt(len(keys))))
        rows = math.ceil(len(keys) / cols)
        for r in range(rows):
            win.grid_rowconfigure(r, weight=1)
        for c in range(cols):
            win.grid_columnconfigure(c, weight=1)
        for i, key in enumerate(keys):
            r, c = divmod(i, cols)
            dev = self.devices[key]
            cell = tk.Frame(win, bg=C["black"], highlightbackground=C["border"],
                            highlightthickness=1)
            cell.grid(row=r, column=c, sticky="nsew")
            img = tk.Label(cell, bg=C["black"], fg=C["muted"], text="connecting…")
            img.pack(fill="both", expand=True)
            tk.Label(cell, text=" %s · %s " % (dev.display_name, dev.host),
                     bg="#10131a", fg=C["text"], font=("Segoe UI", 9)).place(x=0, y=0)
            for w in (cell, img):
                w.bind("<Double-Button-1>", lambda e, k=key: self.open_fullscreen(k, keys))
            state["cells"][key] = img

        tk.Label(win, text="  Double-click a camera to enlarge · Esc to close  ",
                 bg="#10131a", fg=C["muted"]).place(relx=0.5, rely=1.0, anchor="s")
        win.bind("<Escape>", lambda e: (stop(), win.destroy()))
        win.protocol("WM_DELETE_WINDOW", lambda: (stop(), win.destroy()))
        for key in keys:
            self._grid_poll(win, key, state)

    def _grid_poll(self, win, key, state):
        if not state["on"] or not win.winfo_exists():
            return

        def worker():
            try:
                data = self._grab_snapshot(key)
                self.ui(lambda: self._grid_set(win, key, state, data))
            except Exception as e:
                msg = str(e)
                self.ui(lambda m=msg: self._grid_err(key, state, m))
        self.run_bg(worker, "grid")
        win.after(2000, lambda: self._grid_poll(win, key, state))

    def _grid_set(self, win, key, state, data):
        if not state["on"] or not win.winfo_exists():
            return
        lbl = state["cells"].get(key)
        if not lbl or not lbl.winfo_exists():
            return
        try:
            img = Image.open(io.BytesIO(data))
            img.thumbnail((max(lbl.winfo_width(), 160), max(lbl.winfo_height(), 120)))
            photo = ImageTk.PhotoImage(img)
            state["imgs"][key] = photo
            lbl.configure(image=photo, text="")
        except Exception:
            pass

    def _grid_err(self, key, state, msg):
        lbl = state["cells"].get(key)
        if lbl and lbl.winfo_exists() and key not in state["imgs"]:
            low = msg.lower()
            if "denied" in low or "locked" in low or "auth" in low:
                short = "no access (auth / locked)"
            elif "502" in low or "non-xml" in low or "no profiles" in low:
                short = "no snapshot (not a camera?)"
            else:
                short = "no signal"
            lbl.configure(text=short + "\n(right-click → Hide from All-cameras)")

    def open_fullscreen(self, key, keys):
        if not HAS_PIL:
            return
        win = tk.Toplevel(self)
        win.configure(bg="black")
        win.attributes("-fullscreen", True)
        state = {"on": True, "idx": keys.index(key), "img": None, "keys": list(keys)}
        lbl = tk.Label(win, bg="black", fg=C["muted"], text="…")
        lbl.pack(fill="both", expand=True)
        cap = tk.Label(win, bg="#10131a", fg=C["text"], font=("Segoe UI", 12))
        cap.place(x=14, y=12)
        tk.Label(win, text="  ← →  switch camera      Esc  close  ",
                 bg="#10131a", fg=C["muted"]).place(relx=0.5, rely=1.0, anchor="s")

        def close():
            state["on"] = False
            win.destroy()

        def set_cap():
            dev = self.devices[state["keys"][state["idx"]]]
            cap.configure(text=" %s · %s " % (dev.display_name, dev.host))

        def nav(d):
            state["idx"] = (state["idx"] + d) % len(state["keys"])
            lbl.configure(image="", text="…")
            set_cap()

        win.bind("<Escape>", lambda e: close())
        win.bind("<Left>", lambda e: nav(-1))
        win.bind("<Right>", lambda e: nav(1))
        win.protocol("WM_DELETE_WINDOW", close)
        set_cap()
        win.focus_set()

        def show(data, k):
            if not state["on"] or not win.winfo_exists():
                return
            if state["keys"][state["idx"]] != k:
                return
            try:
                img = Image.open(io.BytesIO(data))
                sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
                # scale to fill the screen (preserving aspect ratio), upscaling if needed
                scale = min(sw / img.width, sh / img.height)
                size = (max(1, int(img.width * scale)), max(1, int(img.height * scale)))
                img = img.resize(size, Image.LANCZOS)
                photo = ImageTk.PhotoImage(img)
                state["img"] = photo
                lbl.configure(image=photo, text="")
            except Exception:
                pass

        def poll():
            if not state["on"] or not win.winfo_exists():
                return
            k = state["keys"][state["idx"]]

            def worker():
                try:
                    data = self._grab_snapshot(k)
                    self.ui(lambda: show(data, k))
                except Exception:
                    pass
            self.run_bg(worker, "fs")
            win.after(1000, poll)
        poll()

    # --------------------------------------------------------------- actions --
    def scan(self):
        self.btn_scan_ref.configure(state="disabled")
        self.set_status("Scanning network (WS-Discovery)…")
        self.log("Scan: multicast probe to %s:%s" % (oc.MULTICAST_ADDR, oc.MULTICAST_PORT))

        def worker():
            def on_found(dev):
                self.ui(lambda d=dev: self._add_device(d))
            try:
                found = oc.discover(timeout=4.0, on_found=on_found)
                self.set_status("Scan complete · Found %d devices" % len(found))
                self.log("Scan complete, found: %d" % len(found))
                self.ui(self._save_config)
            finally:
                self.ui(lambda: self.btn_scan_ref.configure(state="normal"))
        self.run_bg(worker, "discover")

    def add_manual(self):
        host = simpledialog.askstring("Add device",
                                      "IP address or full ONVIF service address:",
                                      parent=self)
        if not host:
            return
        dev = oc.Device(xaddr=oc.xaddr_from_host(host))
        dev.name = host
        self._add_device(dev)
        self._save_config()
        self.log("Added manually: %s" % dev.xaddr)

    def _apply_default_cred(self):
        name = self.var_defcred.get()
        for n, user, pwd in DEFAULT_CREDENTIALS:
            if n == name:
                self.var_user.set(user)
                self.var_pass.set(pwd)
                self.log("Filled default credentials: %s (%s / %s)"
                         % (n, user, pwd or "empty password"))
                break

    def load_device(self):
        cl = self.client()
        if not cl:
            return
        self.set_status("Querying %s…" % cl.dev.host)

        def worker():
            try:
                offset = cl.sync_time_offset()
                if abs(offset) > 120:
                    self.log("WARNING: camera clock is off by %.0f s — digest auth "
                             "may fail. Maintenance → sync time." % offset)
                info = cl.get_device_information()
                caps = cl.get_capabilities()
                profiles = cl.get_profiles()
                self.ui(lambda: self._show_device(info, caps, profiles))
                self.set_status("Device %s loaded" % cl.dev.display_name)
            except oc.OnvifError as e:
                self.log("Error: %s" % e)
                self.set_status(str(e))
        self.run_bg(worker, "load")

    def _show_device(self, info, caps, profiles):
        dev = self.devices[self.current_key]
        _row, _i, name_lbl, ip_lbl = self.dev_rows[self.current_key]
        name_lbl.configure(text=dev.display_name)
        ip_lbl.configure(text=dev.host)
        self.lbl_devname.configure(text=dev.display_name)
        self.lbl_devip.configure(text=dev.host)

        lines = ["%s: %s" % (k, v) for k, v in info.items() if v]
        lines += ["", "Service address: %s" % dev.xaddr]
        if dev.location:
            lines.append("Location (scope): %s" % dev.location)
        lines += ["", "ONVIF services:"]
        for k, v in caps.items():
            lines.append("  • %s — %s" % (k, v or "—"))
        # swap the placeholder for the real info text
        self.info_empty.pack_forget()
        self.info_text.pack(fill="both", expand=True)
        self.info_text.configure(state="normal")
        self.info_text.delete("1.0", "end")
        self.info_text.insert("1.0", "\n".join(lines))
        self.info_text.configure(state="disabled")
        self.fw_label.configure(text="Current version: %s   ·   %s %s" % (
            dev.firmware or "—", dev.manufacturer or "", dev.model or ""))

        self.profiles = profiles
        self.profile_tokens = [p["token"] for p in profiles]
        self._snap_uri_cache.clear()
        names = [p["name"] or p["token"] for p in profiles]
        self.cmb_profile.configure(values=names)
        if names:
            self.cmb_profile.current(0)
        else:
            self.var_profile.set("")
        self._update_stream_info()

        # remember the working credentials for this camera and persist
        self.cam_creds[self.current_key] = (self.var_user.get().strip(), self.var_pass.get())
        self._save_config()

    def _update_stream_info(self):
        i = self.cmb_profile.current()
        if i < 0 or i >= len(self.profiles):
            self.lbl_stream.configure(text="")
            return
        p = self.profiles[i]
        parts = [x for x in (p["codec"], p["resolution"],
                             ("%s fps" % p["fps"]) if p["fps"] else "") if x]
        self.lbl_stream.configure(text="  ·  ".join(parts))

    def _selected_profile(self):
        i = self.cmb_profile.current()
        if 0 <= i < len(self.profile_tokens):
            return self.profile_tokens[i]
        if self.profile_tokens:
            return self.profile_tokens[0]
        messagebox.showinfo(APP_TITLE, "Select a device first — profiles are not loaded.")
        return None

    # ------------------------------------------------------------- media --
    def copy_rtsp(self):
        cl, tok = self.client(), self._selected_profile()
        if not cl or not tok:
            return

        def worker():
            try:
                uri = cl.rtsp_with_credentials(cl.get_stream_uri(tok))
                def done():
                    self.clipboard_clear()
                    self.clipboard_append(uri)
                self.ui(done)
                self.log("RTSP copied to clipboard")
                self.set_status("RTSP address copied")
            except oc.OnvifError as e:
                self.log("Error: %s" % e)
        self.run_bg(worker, "rtsp")

    def open_player(self):
        cl, tok = self.client(), self._selected_profile()
        if not cl or not tok:
            return

        def worker():
            try:
                uri = cl.rtsp_with_credentials(cl.get_stream_uri(tok))
                player = shutil.which("ffplay")
                if player:
                    subprocess.Popen([player, "-rtsp_transport", "tcp", "-loglevel", "quiet", uri])
                    self.log("Opened in ffplay")
                    return
                vlc = shutil.which("vlc") or self._find_vlc_windows()
                if vlc:
                    subprocess.Popen([vlc, uri])
                    self.log("Opened in VLC")
                    return
                self.log("ffplay/VLC not found — RTSP address copied to clipboard")
                def fallback():
                    self.clipboard_clear()
                    self.clipboard_append(uri)
                    messagebox.showinfo(APP_TITLE,
                        "ffplay or VLC not found.\nRTSP address copied — paste it into your player.")
                self.ui(fallback)
            except oc.OnvifError as e:
                self.log("Error: %s" % e)
        self.run_bg(worker, "player")

    @staticmethod
    def _find_vlc_windows():
        for p in (r"C:\Program Files\VideoLAN\VLC\vlc.exe",
                  r"C:\Program Files (x86)\VideoLAN\VLC\vlc.exe"):
            if os.path.exists(p):
                return p
        return None

    def _snapshot_uri(self, cl, tok):
        key = (self.current_key, tok)
        if key not in self._snap_uri_cache:
            self._snap_uri_cache[key] = cl.get_snapshot_uri(tok)
        return self._snap_uri_cache[key]

    def take_snapshot(self):
        cl, tok = self.client(), self._selected_profile()
        if not cl or not tok:
            return
        key = self.current_key

        def worker():
            try:
                data = cl.fetch_snapshot(self._snapshot_uri(cl, tok))
                self.ui(lambda: self._show_snapshot(data, key))
                self.log("Snapshot received (%d bytes)" % len(data))
            except oc.OnvifError as e:
                self.log("Error: %s" % e)
        self.run_bg(worker, "snapshot")

    def _show_snapshot(self, data, key=None):
        # a frame requested for another (previous) camera — ignore it
        if key is not None and key != self.current_key:
            return
        self._last_jpeg = data
        if HAS_PIL:
            img = Image.open(io.BytesIO(data))
            # measure the fixed preview area, not the label holding the old frame
            w, h = self.preview.winfo_width() - 4, self.preview.winfo_height() - 4
            if w < 50 or h < 50:
                w, h = 640, 360
            img.thumbnail((w, h))
            self._snapshot_img = ImageTk.PhotoImage(img)
            self.snapshot_label.configure(image=self._snapshot_img, text="")
        else:
            path = os.path.join(tempfile.gettempdir(),
                                "onvif_snapshot_%s.jpg" % datetime.now().strftime("%H%M%S"))
            with open(path, "wb") as f:
                f.write(data)
            self.snapshot_label.configure(
                text="Pillow is not installed (pip install pillow).\nSnapshot saved: %s" % path)
            webbrowser.open(path)

    # "Live": periodic snapshots
    def toggle_live(self):
        if not HAS_PIL:
            self.log("Live mode needs Pillow: pip install pillow")
            messagebox.showinfo(APP_TITLE,
                "Live mode needs the Pillow library:\npip install pillow")
            return
        if self.live_on:
            self._stop_live()
            self.log("Live mode off")
            return
        if not self._selected_profile():
            return
        self._live_gen += 1
        self.live_on = True
        self._live_errors = 0
        self._refresh_live_ui()
        self.log("Live mode on (snapshots every second)")
        self._live_tick(self._live_gen)

    def _refresh_live_ui(self):
        if self.live_on:
            self.live_badge.place(x=10, y=10)
            self.btn_live.configure(text="■  Stop")
        else:
            self.live_badge.place_forget()
            self.btn_live.configure(text="●  Live")

    def _live_tick(self, gen):
        # stale loop (camera switched or Live turned off) — bail out
        if not self.live_on or gen != self._live_gen:
            return
        if not self._live_busy:
            key = self.current_key
            cl, tok = self.client(), self._selected_profile()
            if cl and tok:
                self._live_busy = True

                def worker():
                    try:
                        data = cl.fetch_snapshot(self._snapshot_uri(cl, tok))
                        self._live_errors = 0
                        self.ui(lambda: self._show_snapshot(data, key))
                    except oc.OnvifError as e:
                        self._live_errors += 1
                        if self._live_errors >= 3 and gen == self._live_gen:
                            self.live_on = False
                            self.log("Live stopped: %s" % e)
                            self.ui(self._refresh_live_ui)
                    finally:
                        self._live_busy = False
                self.run_bg(worker, "live")
        self.after(1000, lambda: self._live_tick(gen))

    def fullscreen(self):
        if not self._last_jpeg or not HAS_PIL:
            self.log("No frame to show fullscreen (Pillow required)")
            return
        win = tk.Toplevel(self)
        win.configure(bg="black")
        win.attributes("-fullscreen", True)
        img = Image.open(io.BytesIO(self._last_jpeg))
        img.thumbnail((win.winfo_screenwidth(), win.winfo_screenheight()))
        photo = ImageTk.PhotoImage(img)
        lbl = tk.Label(win, image=photo, bg="black")
        lbl.image = photo
        lbl.pack(fill="both", expand=True)
        tk.Label(win, text="Esc — exit", bg="black", fg="#888").place(x=12, y=12)
        win.bind("<Escape>", lambda e: win.destroy())
        lbl.bind("<Button-1>", lambda e: win.destroy())

    # --------------------------------------------------------------- PTZ --
    def ptz_start(self, pan, tilt, zoom):
        cl, tok = self.client(), self._selected_profile()
        if not cl or not tok:
            return
        self.run_bg(lambda: self._safe(lambda: cl.ptz_continuous_move(tok, pan, tilt, zoom)), "ptz")

    def ptz_stop(self):
        cl, tok = self.client(), self._selected_profile()
        if not cl or not tok:
            return
        self.run_bg(lambda: self._safe(lambda: cl.ptz_stop(tok)), "ptz-stop")

    # ------------------------------------------------------- maintenance --
    def check_time(self):
        cl = self.client()
        if not cl:
            return

        def worker():
            try:
                dev_time = cl.get_device_time()
                now = datetime.now(timezone.utc)
                diff = (dev_time - now).total_seconds()
                txt = ("Device time (UTC): %s   |   This PC (UTC): %s   |   Diff: %+.0f s"
                       % (dev_time.strftime("%Y-%m-%d %H:%M:%S"),
                          now.strftime("%Y-%m-%d %H:%M:%S"), diff))
                self.ui(lambda: self.time_label.configure(text=txt))
                self.log(txt)
            except oc.OnvifError as e:
                self.log("Error: %s" % e)
        self.run_bg(worker, "time")

    def sync_time(self):
        cl = self.client()
        if not cl:
            return
        if not messagebox.askyesno(APP_TITLE, "Set the device to this PC's current UTC time?"):
            return
        self.run_bg(lambda: self._safe(lambda: (cl.set_device_time_to_now(),
                                                self.log("Time synced"))), "sync")

    def reboot(self):
        cl = self.client()
        if not cl:
            return
        if not messagebox.askyesno(APP_TITLE,
                                   "Reboot device %s?\nThe camera will be unavailable for 1–2 minutes."
                                   % cl.dev.display_name):
            return
        self.run_bg(lambda: self._safe(lambda: self.log(cl.system_reboot())), "reboot")

    # -------------------------------------------------------------- network --
    def net_read(self):
        cl = self.client()
        if not cl:
            messagebox.showinfo(APP_TITLE, "Select a device first.")
            return
        self.set_status("Reading network settings of %s…" % cl.dev.host)

        def worker():
            try:
                ifaces = cl.get_network_interfaces()
                try:
                    gw = cl.get_network_default_gateway()
                except oc.OnvifError:
                    gw = ""
                try:
                    dns = cl.get_dns()
                except oc.OnvifError:
                    dns = {"servers": [], "from_dhcp": False}

                def done():
                    self.net_ifaces = ifaces
                    names = ["%s (%s)" % (i["name"] or i["token"], i["mac"])
                             for i in ifaces]
                    self.cmb_net_iface.configure(values=names)
                    if names:
                        self.cmb_net_iface.current(0)
                    self.var_net_gw.set(gw)
                    self.var_net_dns.set(", ".join(dns["servers"]))
                    self._net_fill_fields()
                self.ui(done)
                self.log("Network: %d interface(s), gateway %s, DNS %s"
                         % (len(ifaces), gw or "—", ", ".join(dns["servers"]) or "—"))
                self.set_status("Network settings read")
            except oc.OnvifError as e:
                self.log("Error: %s" % e)
                self.set_status(str(e))
        self.run_bg(worker, "net-read")

    def _net_fill_fields(self):
        i = self.cmb_net_iface.current()
        if i < 0 or i >= len(self.net_ifaces):
            return
        iface = self.net_ifaces[i]
        self.lbl_net_mac.configure(text=iface["mac"] or "—")
        self.var_net_dhcp.set(iface["dhcp"])
        self.var_net_ip.set(iface["ip"])
        self.var_net_prefix.set(iface["prefix"])
        self._net_dhcp_toggled()

    def _net_dhcp_toggled(self):
        state = "disabled" if self.var_net_dhcp.get() else "normal"
        self.ent_net_ip.configure(state=state)
        self.ent_net_prefix.configure(state=state)

    def net_apply(self):
        cl = self.client()
        if not cl:
            messagebox.showinfo(APP_TITLE, "Select a device first.")
            return
        i = self.cmb_net_iface.current()
        if i < 0 or i >= len(self.net_ifaces):
            messagebox.showinfo(APP_TITLE, "Press «Read network settings» first.")
            return
        iface = self.net_ifaces[i]
        dhcp = self.var_net_dhcp.get()
        new_ip = self.var_net_ip.get().strip()
        prefix = self.var_net_prefix.get().strip()
        gw = self.var_net_gw.get().strip()
        dns = [s.strip() for s in self.var_net_dns.get().split(",") if s.strip()]
        old_ip = cl.dev.host

        if not dhcp and not oc.valid_ipv4(new_ip):
            messagebox.showwarning(APP_TITLE, "Invalid IP address: %s" % new_ip)
            return
        summary = ("DHCP: %s\nIP: %s/%s\nGateway: %s\nDNS: %s"
                   % ("yes" if dhcp else "no",
                      new_ip if not dhcp else "auto", prefix if not dhcp else "auto",
                      gw or "unchanged", ", ".join(dns) or "unchanged"))
        if not messagebox.askyesno(
                APP_TITLE,
                "Apply to %s (%s)?\n\n%s\n\n"
                "WARNING: after the address changes the camera becomes unreachable\n"
                "at its old address, and this connection will drop."
                % (cl.dev.display_name, old_ip, summary)):
            return
        self.set_status("Applying network settings…")

        def worker():
            try:
                reboot_needed = cl.set_network_interface(
                    iface["token"], dhcp, new_ip, prefix)
                self.log("Interface %s updated%s" % (
                    iface["token"],
                    " (reboot required)" if reboot_needed else ""))
                if gw:
                    try:
                        cl.set_network_default_gateway(gw)
                        self.log("Gateway: %s" % gw)
                    except oc.OnvifError as e:
                        self.log("Gateway not changed: %s" % e)
                if dns:
                    try:
                        cl.set_dns(dns)
                        self.log("DNS: %s" % ", ".join(dns))
                    except oc.OnvifError as e:
                        self.log("DNS not changed: %s" % e)

                changed_ip = (not dhcp) and new_ip and new_ip != old_ip

                def after():
                    if reboot_needed and messagebox.askyesno(
                            APP_TITLE,
                            "The device requests a reboot to apply the network\n"
                            "changes. Reboot now?"):
                        self.run_bg(lambda: self._safe(
                            lambda: self.log(cl.system_reboot())), "reboot")
                    if changed_ip and messagebox.askyesno(
                            APP_TITLE,
                            "Address changed to %s.\nAdd the device to the list at the new address?"
                            % new_ip):
                        dev = oc.Device(xaddr=oc.xaddr_from_host(new_ip))
                        dev.name = self.devices[self.current_key].display_name
                        self._add_device(dev)
                self.ui(after)
                self.set_status("Network settings applied")
            except oc.OnvifError as e:
                self.log("Error: %s" % e)
                self.set_status(str(e))
                self.ui(lambda: messagebox.showwarning(APP_TITLE, str(e)))
        self.run_bg(worker, "net-apply")

    # ------------------------------------------------- camera web interface --
    def _device_web_url(self):
        dev = self.devices.get(self.current_key)
        if not dev or not dev.host:
            messagebox.showinfo(APP_TITLE, "Select a device first.")
            return None
        return "http://%s/" % dev.host

    def open_web_ui(self):
        url = self._device_web_url()
        if not url:
            return
        webbrowser.open(url)
        self.log("Opened web interface: %s" % url)

    def open_ie(self):
        url = self._device_web_url()
        if not url:
            return
        if not sys.platform.startswith("win"):
            self.log("Internet Explorer is available on Windows only")
            return

        def worker():
            # InternetExplorer.Application COM object (same as IE.vbs): works even
            # on Windows 11, where iexplore.exe redirects to Edge.
            vbs = ('Set ie = CreateObject("InternetExplorer.Application")\r\n'
                   'ie.Visible = True\r\n'
                   'ie.Navigate "%s"\r\n' % url.replace('"', '""'))
            try:
                fd, path = tempfile.mkstemp(suffix=".vbs")
                with os.fdopen(fd, "w", encoding="ascii", errors="replace") as f:
                    f.write(vbs)
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                subprocess.Popen(["wscript.exe", path], creationflags=flags)
                self.log("IE launched via COM object (IE.vbs): %s" % url)
                self.log("If no IE window appeared, Windows removed IE completely; "
                         "open the page in Edge in IE mode "
                         "(Edge Settings → Default browser → "
                         "Allow reloading in Internet Explorer mode).")
            except OSError as e:
                self.log("Could not launch IE: %s" % e)
        self.run_bg(worker, "ie")

    # ------------------------------------------------------------ firmware --
    def firmware_search(self):
        dev = self.devices.get(self.current_key)
        if not dev or not (dev.model or dev.manufacturer):
            messagebox.showinfo(APP_TITLE,
                "Select a device and wait for its data to load first —\n"
                "the search is built from the manufacturer and model.")
            return
        query = " ".join(x for x in (dev.manufacturer, dev.model, "firmware download") if x)
        url = "https://www.google.com/search?q=" + urllib.parse.quote_plus(query)
        webbrowser.open(url)
        self.log("Firmware search: %s" % query)

    def firmware_update(self):
        cl = self.client()
        dev = self.devices.get(self.current_key)
        if not cl or not dev:
            messagebox.showinfo(APP_TITLE, "Select a device first.")
            return
        if not messagebox.askyesno(
                APP_TITLE,
                "WARNING! A wrong or corrupted firmware can brick the camera\n"
                "beyond recovery.\n\n"
                "Make sure the file is exactly for the model:\n   %s %s (now: %s)\n\n"
                "Continue and choose a firmware file?"
                % (dev.manufacturer or "?", dev.model or "?", dev.firmware or "?")):
            return
        path = filedialog.askopenfilename(
            title="Firmware file",
            filetypes=[("Firmware files", "*.bin *.dav *.pak *.img *.fls *.fw *.zip"),
                       ("All files", "*.*")])
        if not path:
            return
        size_mb = os.path.getsize(path) / 1048576.0
        if not messagebox.askyesno(
                APP_TITLE,
                "Upload «%s» (%.1f MB) to device %s (%s)?\n\n"
                "During the update do NOT cut power to the camera or drop the network."
                % (os.path.basename(path), size_mb, dev.display_name, dev.host)):
            return
        self.set_status("Updating firmware of %s…" % dev.host)

        def worker():
            try:
                with open(path, "rb") as f:
                    data = f.read()
                uri, delay, downtime = cl.start_firmware_upgrade()
                self.log("Device ready to receive firmware: %s" % uri)
                if delay:
                    self.log("Delay before transfer: %.0f s" % delay)
                    time.sleep(delay)
                self.log("Transferring file (%.1f MB)… do not power off the camera" % size_mb)
                status = cl.upload_firmware(uri, data)
                msg = ("Firmware transferred (HTTP %s). The device is installing the "
                       "update and will reboot itself" % status)
                if downtime:
                    msg += ", expected downtime ~%.0f s" % downtime
                self.log(msg + ". Do NOT cut power!")
                self.set_status("Firmware transferred — the camera is updating")
            except oc.OnvifError as e:
                self.log("Firmware update: %s" % e)
                self.set_status(str(e))
                self.ui(lambda: messagebox.showwarning(APP_TITLE, str(e)))
        self.run_bg(worker, "firmware")

    # ----------------------------------------------------------- web scan --
    def _range_alive(self):
        w = getattr(self, "_range_win", None)
        return w is not None and w.winfo_exists()

    def _web_progress(self, text):
        if self._range_alive():
            try:
                self.web_progress.configure(text=text)
            except tk.TclError:
                pass

    def _web_btn_state(self, state):
        if self._range_alive():
            try:
                self.btn_webscan.configure(state=state)
            except tk.TclError:
                pass

    def web_scan(self):
        text = self.var_prefix.get().strip()
        try:
            targets = webscan.parse_targets(text)
        except ValueError as e:
            messagebox.showwarning(APP_TITLE, "Invalid range.\n%s" % e)
            return
        confirm = self.var_confirm_onvif.get()
        self.btn_webscan.configure(state="disabled")
        self.web_tree.delete(*self.web_tree.get_children())
        self.log("Scanning %d address(es), ports %s%s" % (
            len(targets), ",".join(map(str, webscan.CAMERA_PORTS)),
            " (confirming ONVIF)" if confirm else ""))

        def worker():
            def on_found(info):
                if confirm:
                    info["onvif"] = oc.probe_onvif(info["ip"])
                self.ui(lambda i=info: self._web_add_row(i))

            def on_progress(done, total):
                self.ui(lambda: self._web_progress("%d/%d" % (done, total)))
            try:
                results = webscan.scan_targets(targets, on_found=on_found,
                                               on_progress=on_progress)
                n_onvif = sum(1 for r in results if r.get("onvif"))
                msg = ("Scan complete: %d host(s), %d ONVIF" % (len(results), n_onvif)
                       if confirm else
                       "Scan complete: %d host(s) with open ports" % len(results))
                self.log(msg)
                self.set_status(msg)
            except ValueError as e:
                self.log("Error: %s" % e)
            finally:
                self.ui(lambda: self._web_btn_state("normal"))
        self.run_bg(worker, "webscan")

    def web_add_all(self):
        ips = list(self.web_tree.get_children())
        if not ips:
            messagebox.showinfo(APP_TITLE, "Nothing found yet — run a scan first.")
            return
        added = 0
        for ip in ips:
            dev = oc.Device(xaddr=oc.xaddr_from_host(ip))
            dev.name = ip
            before = len(self.devices)
            self._add_device(dev)
            if len(self.devices) > before:
                added += 1
        self._save_config()
        self.log("Added %d camera(s) to the list" % added)
        self.set_status("Added %d camera(s)" % added)

    def _web_add_row(self, info):
        if not self._range_alive():
            return
        try:
            if self.web_tree.exists(info["ip"]):
                return
            label = info["server"] or info["title"] or info["realm"]
            hint = info["hint"]
            if info.get("onvif"):
                hint = "✓ ONVIF · " + hint
            self.web_tree.insert("", "end", iid=info["ip"], text=info["ip"],
                                 values=(",".join(map(str, info["ports"])), hint, label))
        except tk.TclError:
            pass

    def _web_selected_ip(self):
        sel = self.web_tree.selection()
        if not sel:
            messagebox.showinfo(APP_TITLE, "Select a device in the web-scan list.")
            return None
        return sel[0]

    def web_open_browser(self):
        ip = self._web_selected_ip()
        if not ip:
            return
        ports = (self.web_tree.item(ip, "values")[0] or "").split(",")
        if "80" in ports:
            url = "http://%s/" % ip
        elif "443" in ports:
            url = "https://%s/" % ip
        else:
            web = next((p for p in ports if p in ("8080", "8000")), None)
            url = "http://%s:%s/" % (ip, web) if web else "http://%s/" % ip
        webbrowser.open(url)
        self.log("Opened in browser: %s" % url)

    def web_try_onvif(self):
        ip = self._web_selected_ip()
        if not ip:
            return
        dev = oc.Device(xaddr=oc.xaddr_from_host(ip))
        dev.name = ip
        self._add_device(dev)
        self.log("Added to device list as ONVIF: %s" % dev.xaddr)
        self.select_device(dev.epr or dev.xaddr)

    # --------------------------------------------------------- USB cameras --
    def usb_refresh(self):
        self.usb_list.delete(0, "end")
        self._usb_indices = []
        self.set_status("Searching for USB cameras…")

        def worker():
            try:
                cams = webscan.list_usb_cameras()
                def done():
                    for c in cams:
                        self._usb_indices.append(c["index"])
                        self.usb_list.insert("end", "Camera %d — %s"
                                             % (c["index"], c["resolution"]))
                    if cams:
                        self.usb_list.selection_set(0)
                        self.usb_label.configure(
                            text="Select a camera and press «Frame from selected»")
                    else:
                        self.usb_label.configure(text="No USB cameras found")
                self.ui(done)
                self.log("USB cameras found: %d" % len(cams))
                self.set_status("USB cameras: %d" % len(cams))
            except RuntimeError as e:
                self.log(str(e))
                self.ui(lambda: self.usb_label.configure(text=str(e)))
                self.set_status("OpenCV not installed")
                self.ui(self._offer_opencv_install)
        self.run_bg(worker, "usb")

    def _offer_opencv_install(self):
        if not messagebox.askyesno(
                APP_TITLE,
                "USB cameras need the OpenCV library.\n"
                "Install it now automatically (pip install opencv-python)?\n"
                "Internet required; one-time, ~70 MB."):
            return
        self.set_status("Installing OpenCV…")
        self.usb_label.configure(text="Installing OpenCV… progress in the log below")

        def worker():
            ok = webscan.install_opencv(on_line=self.log)
            if ok:
                self.log("OpenCV installed successfully")
                self.set_status("OpenCV installed")
                self.ui(self.usb_refresh)
            else:
                self.log("Could not install OpenCV automatically")
                self.set_status("OpenCV install failed")
                self.ui(lambda: self.usb_label.configure(
                    text="Automatic install failed.\n"
                         "Run in a command prompt:  pip install opencv-python\n"
                         "Details are in the log below."))
        self.run_bg(worker, "pip-opencv")

    def usb_snapshot(self):
        sel = self.usb_list.curselection()
        if not sel or not self._usb_indices:
            messagebox.showinfo(APP_TITLE, "Find USB cameras and select one first.")
            return
        index = self._usb_indices[sel[0]]

        def worker():
            try:
                ppm = webscan.grab_usb_frame_ppm(index)
                def show():
                    self._usb_img = tk.PhotoImage(data=ppm)
                    self.usb_label.configure(image=self._usb_img, text="")
                self.ui(show)
                self.log("Frame from USB camera %d received" % index)
            except RuntimeError as e:
                self.log("Error: %s" % e)
        self.run_bg(worker, "usb-frame")

    # --------------------------------------------------------------- other --
    def export_csv(self):
        if not self.devices:
            messagebox.showinfo(APP_TITLE, "The list is empty — scan the network first.")
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".csv", filetypes=[("CSV", "*.csv")],
            initialfile="cameras_%s.csv" % datetime.now().strftime("%Y%m%d"))
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["Name", "IP", "Manufacturer", "Model", "Firmware",
                        "Serial number", "Service address"])
            for dev in self.devices.values():
                w.writerow([dev.display_name, dev.host, dev.manufacturer, dev.model,
                            dev.firmware, dev.serial, dev.xaddr])
        self.log("Exported %d devices to %s" % (len(self.devices), path))

    def _safe(self, fn):
        try:
            fn()
        except oc.OnvifError as e:
            self.log("Error: %s" % e)


def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
