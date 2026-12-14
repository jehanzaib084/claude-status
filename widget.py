#!/usr/bin/env python3
"""Claude Status: a small always-on-top panel that shows each Claude Code
session and whether it is working, needs you, or is done.

Reads the state files that hook.py writes. Event driven: it wakes up only
when a file changes, plus one light tick every 30 seconds for the timers.
"""
import json
import math
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

os.environ.setdefault("GDK_BACKEND", "x11")  # XWayland: allows always-on-top and free moving

import fcntl  # noqa: E402

import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkX11", "3.0")
from gi.repository import Gdk, GdkX11, Gio, GLib, Gtk, Pango  # noqa: E402
import ctypes  # noqa: E402

from core import (CONF_PATH, DEFAULT_CONF, REGISTRY_DIR, STATE_DIR, STATE_TEXT, ago,  # noqa: E402
                  clean_env, collect, display_name, fmt_time, fmt_tokens, load_conf, project_list,
                  run_quiet, set_project_shown, visible, vscode_root)


class _ClickThrough:
    """Empties a window's input shape with XFixes, so mouse clicks pass straight through it."""

    def __init__(self):
        self.ok = False
        try:
            self.x11 = ctypes.cdll.LoadLibrary("libX11.so.6")
            self.xf = ctypes.cdll.LoadLibrary("libXfixes.so.3")
            self.x11.XOpenDisplay.restype = ctypes.c_void_p
            self.x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
            self.x11.XFlush.argtypes = [ctypes.c_void_p]
            self.xf.XFixesCreateRegion.restype = ctypes.c_ulong
            self.xf.XFixesCreateRegion.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
            self.xf.XFixesSetWindowShapeRegion.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int,
                                                           ctypes.c_int, ctypes.c_int, ctypes.c_ulong]
            self.xf.XFixesDestroyRegion.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            self.dpy = self.x11.XOpenDisplay(None)
            self.ok = bool(self.dpy)
        except Exception:
            self.ok = False

    def apply(self, gdk_window):
        if not self.ok or not isinstance(gdk_window, GdkX11.X11Window):
            return False
        region = self.xf.XFixesCreateRegion(self.dpy, None, 0)
        self.xf.XFixesSetWindowShapeRegion(self.dpy, gdk_window.get_xid(), 2, 0, 0, region)
        self.xf.XFixesDestroyRegion(self.dpy, region)
        self.x11.XFlush(self.dpy)
        return True


CLICKS = None

LOCK_PATH = os.path.join(os.path.dirname(STATE_DIR), "widget.lock")
WIDTH = 404

ICON = {"needs_you": "dialog-question-symbolic", "error": "dialog-error-symbolic",
        "working": "emblem-synchronizing-symbolic", "done": "object-select-symbolic",
        "idle": "media-playback-pause-symbolic"}

GLOW = {"needs_you": ((1.0, 0.74, 0.12), 3, 26), "error": ((1.0, 0.36, 0.36), 2, 22),
        "done": ((0.42, 0.80, 0.37), 1, 14)}

PALETTE = {
    True: dict(bg="rgba(40,40,40,0.97)", border="rgba(255,255,255,0.08)", fg="#ffffff",
               sub="#d0d0d0", muted="#a8a8a8", icon="#d6d6d6", btn_hover="rgba(255,255,255,0.08)",
               tile="rgba(255,255,255,0.05)", tile_hover="rgba(255,255,255,0.09)",
               tile_border="rgba(255,255,255,0.06)", tile_shadow="none", shadow="rgba(0,0,0,0.5)", glyph="#d97757",
               blue="#60cdff", amber="#ffc83d", green="#6ccb5f", red="#ff99a4", grey="#9d9d9d",
               blue_bg="rgba(96,205,255,0.16)", amber_bg="rgba(255,200,61,0.18)",
               amber_soft="rgba(255,200,61,0.07)", amber_pulse="rgba(255,200,61,0.36)",
               green_bg="rgba(108,203,95,0.22)", red_bg="rgba(255,153,164,0.16)",
               grey_bg="rgba(255,255,255,0.08)"),
    False: dict(bg="rgba(243,243,243,0.98)", border="rgba(0,0,0,0.11)", fg="#1a1a1a",
                sub="#3a3a3a", muted="#5c5c5c", icon="#404040", btn_hover="rgba(0,0,0,0.06)",
                tile="#ffffff", tile_hover="#fbfbfb", tile_border="rgba(0,0,0,0.10)", tile_shadow="0 1px 2px rgba(0,0,0,0.07)",
                shadow="rgba(0,0,0,0.20)", glyph="#c15f3c",
                blue="#005fb8", amber="#8a4f00", green="#0f7b0f", red="#c42b1c", grey="#616161",
                blue_bg="rgba(0,95,184,0.10)", amber_bg="rgba(157,93,0,0.13)",
                amber_soft="rgba(255,185,0,0.08)", amber_pulse="rgba(157,93,0,0.28)",
                green_bg="rgba(15,123,15,0.10)", red_bg="rgba(196,43,28,0.10)",
                grey_bg="rgba(0,0,0,0.06)"),
}


def css_for(dark):
    p = PALETTE[dark]
    return f"""
window.claude-status {{ background-color: transparent; }}
.card {{
  background-color: {p['bg']}; border: 1px solid {p['border']}; border-radius: 14px;
  box-shadow: 0 10px 28px {p['shadow']}; margin: 14px;
  font-family: "Segoe UI Variable", "Segoe UI", "Inter", "Ubuntu", "Cantarell", sans-serif;
}}
.card.alert-needs_you {{ border-color: {p['amber']}; box-shadow: 0 0 0 2px {p['amber_bg']}, 0 10px 28px {p['shadow']}; }}
.card.alert-done {{ border-color: {p['green']}; }}
.card.alert-error {{ border-color: {p['red']}; }}
.header {{ padding: 8px 8px 8px 14px; }}
.glyph {{ color: {p['glyph']}; font-size: 15pt; font-weight: bold; }}
.quiet {{ font-size: 9pt; color: {p['muted']}; }}
.pill {{ font-size: 8.5pt; font-weight: bold; border-radius: 99px; padding: 2px 8px; }}
.pill-needs_you {{ color: {p['amber']}; background-color: {p['amber_bg']}; }}
.pill-working {{ color: {p['blue']}; background-color: {p['blue_bg']}; }}
.pill-done {{ color: {p['green']}; background-color: {p['green_bg']}; }}
.pill-idle {{ color: {p['sub']}; background-color: {p['grey_bg']}; }}
.pill-error {{ color: {p['red']}; background-color: {p['red_bg']}; }}
button.icon {{
  min-width: 28px; min-height: 28px; padding: 0; border-radius: 7px; border: none;
  background-color: transparent; background-image: none; box-shadow: none; color: {p['icon']};
}}
button.icon:hover {{ background-color: {p['btn_hover']}; }}
button.icon.close:hover {{ background-color: #c42b1c; color: #ffffff; }}
.list {{ padding: 0 10px 10px 10px; }}
button.tile {{
  padding: 10px 12px 10px 12px; border-radius: 10px; outline: none;
  border: 1px solid {p['tile_border']}; border-left: 3px solid transparent;
  background-color: {p['tile']}; background-image: none; box-shadow: {p['tile_shadow']};
}}
button.tile:hover {{ background-color: {p['tile_hover']}; }}
button.tile.tile-needs_you {{ border-left-color: {p['amber']}; background-color: {p['amber_soft']}; }}
button.tile.tile-error {{ border-left-color: {p['red']}; }}
.badge {{ min-width: 32px; min-height: 32px; border-radius: 9px; }}
.badge-needs_you {{ background-color: {p['amber_bg']}; color: {p['amber']}; animation: pulse 1.6s ease-in-out infinite; }}
@keyframes pulse {{ 0% {{ background-color: {p['amber_bg']}; }} 50% {{ background-color: {p['amber_pulse']}; }} 100% {{ background-color: {p['amber_bg']}; }} }}
.badge-working {{ background-color: {p['blue_bg']}; color: {p['blue']}; }}
.badge-done {{ background-color: {p['green_bg']}; color: {p['green']}; }}
.badge-error {{ background-color: {p['red_bg']}; color: {p['red']}; }}
.badge-idle, .badge-seen {{ background-color: {p['grey_bg']}; color: {p['grey']}; }}
.name {{ font-size: 10pt; font-weight: bold; color: {p['fg']}; }}
.sub {{ font-size: 8.5pt; color: {p['sub']}; }}
.sub-needs_you {{ color: {p['amber']}; font-weight: bold; }}
.sub-error {{ color: {p['red']}; }}
.warn {{ font-size: 8.5pt; color: {p['amber']}; font-weight: bold; }}
.time {{ font-size: 9pt; font-weight: bold; color: {p['sub']}; }}
.tok {{ font-size: 8.5pt; color: {p['sub']}; }}
.empty-title {{ font-size: 10pt; font-weight: bold; color: {p['fg']}; }}
.empty {{ font-size: 9pt; color: {p['muted']}; }}
"""




def icon_button(icon, tooltip, extra=None):
    b = Gtk.Button()
    b.set_relief(Gtk.ReliefStyle.NONE)
    b.set_can_focus(False)
    b.get_style_context().add_class("icon")
    if extra:
        b.get_style_context().add_class(extra)
    b.add(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.MENU))
    b.set_tooltip_text(tooltip)
    return b


def label(text, *classes, xalign=0.0, ellipsize=True):
    lb = Gtk.Label(label=text)
    lb.set_xalign(xalign)
    for c in classes:
        lb.get_style_context().add_class(c)
    if ellipsize:
        lb.set_ellipsize(Pango.EllipsizeMode.END)
    return lb


class EdgeGlow:
    """A soft colored glow along every screen edge that pulses and fades. Clicks pass through it."""

    PULSE = 0.8

    def __init__(self, rgb, pulses, depth):
        self.rgb, self.depth = rgb, depth
        self.duration = pulses * self.PULSE
        self.strips = []
        display = Gdk.Display.get_default()
        screen = Gdk.Screen.get_default()
        visual = screen.get_rgba_visual()
        global CLICKS
        if CLICKS is None:
            CLICKS = _ClickThrough()
        if visual is None or not screen.is_composited() or not CLICKS.ok:
            return
        r, g_, b = (int(c * 255) for c in rgb)
        for i in range(display.get_n_monitors()):
            g = display.get_monitor(i).get_geometry()
            d = depth
            for side, (x, y, w, h) in (("bottom", (g.x, g.y, g.width, d)),
                                       ("top", (g.x, g.y + g.height - d, g.width, d)),
                                       ("right", (g.x, g.y, d, g.height)),
                                       ("left", (g.x + g.width - d, g.y, d, g.height))):
                win = Gtk.Window(type=Gtk.WindowType.POPUP)
                win.set_visual(visual)
                win.set_app_paintable(True)
                win.set_accept_focus(False)
                win.move(x, y)
                win.set_default_size(w, h)
                win.resize(w, h)
                box = Gtk.Box()
                css = Gtk.CssProvider()
                css.load_from_data((
                    f"box {{ background-image: linear-gradient(to {side}, rgba({r},{g_},{b},0.92), "
                    f"rgba({r},{g_},{b},0.40) 35%, rgba({r},{g_},{b},0)); }}").encode())
                box.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 2)
                win.add(box)
                win.set_opacity(0)
                win.realize()
                if not CLICKS.apply(win.get_window()):
                    win.destroy()
                    continue
                win.show_all()
                self.strips.append(win)
        self.t0 = time.monotonic()
        GLib.timeout_add(33, self.step)

    def level(self):
        t = (time.monotonic() - self.t0) / self.PULSE
        return (1 - math.cos(2 * math.pi * t)) / 2

    def step(self):
        if time.monotonic() - self.t0 >= self.duration:
            for w in self.strips:
                w.destroy()
            self.strips = []
            return False
        level = self.level()
        for w in self.strips:
            w.set_opacity(level)
        return True


class StatusWidget(Gtk.Window):
    def __init__(self, snapshot=False):
        super().__init__(title="Claude Status")
        self.snapshot = snapshot
        self.conf = load_conf()
        self.glows = []
        if snapshot:
            self.conf["collapsed"] = False
        self.sessions = []
        self.projects = []
        self.prev = None
        self.seen = set()
        self.menu_open = False
        self._reload_id = 0
        self._save_id = 0
        self.pointer = None

        self.get_style_context().add_class("claude-status")
        self.set_decorated(False)
        self.set_resizable(False)
        self.set_keep_above(True)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_focus_on_map(False)
        self.set_type_hint(Gdk.WindowTypeHint.UTILITY)
        self.stick()
        screen = self.get_screen()
        visual = screen.get_rgba_visual()
        if visual is not None and screen.is_composited():
            self.set_visual(visual)
            self.set_app_paintable(True)

        self.css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_screen(screen, self.css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
        self.iface = None
        try:
            self.iface = Gio.Settings.new("org.gnome.desktop.interface")
            self.iface.connect("changed::color-scheme", lambda *_: self.apply_theme())
        except Exception:
            pass
        self.apply_theme()

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        card.get_style_context().add_class("card")
        self.card = card
        card.set_size_request(WIDTH, -1)
        self.add(card)

        header_events = Gtk.EventBox()
        header_events.connect("button-press-event", self.on_header_press)
        header = Gtk.Box(spacing=8)
        header.get_style_context().add_class("header")
        header_events.add(header)
        card.pack_start(header_events, False, False, 0)

        glyph = label("✳", "glyph", ellipsize=False)
        glyph.set_tooltip_text("Drag to move. Double-click to fold. Right-click for alert settings.")
        header.pack_start(glyph, False, False, 0)
        self.summary = Gtk.Box(spacing=6)
        self.summary.set_valign(Gtk.Align.CENTER)
        header.pack_start(self.summary, True, True, 2)

        self.mute_btn = icon_button("audio-volume-high-symbolic", "")
        self.mute_btn.connect("clicked", self.toggle_mute)
        self.fold_btn = icon_button("pan-up-symbolic", "")
        self.fold_btn.connect("clicked", self.toggle_collapse)
        close_btn = icon_button("window-close-symbolic", "Close", "close")
        close_btn.connect("clicked", lambda *_: self.quit())
        for b in (self.mute_btn, self.fold_btn, close_btn):
            b.set_valign(Gtk.Align.CENTER)
            header.pack_start(b, False, False, 0)

        self.revealer = Gtk.Revealer()
        self.revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.revealer.set_transition_duration(140)
        self.revealer.connect("notify::child-revealed", lambda *_: self.resize(1, 1))
        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.list.get_style_context().add_class("list")
        self.revealer.add(self.list)
        card.pack_start(self.revealer, False, False, 0)
        self.revealer.set_reveal_child(not self.conf["collapsed"])
        self.update_buttons()

        os.makedirs(STATE_DIR, exist_ok=True)
        self.monitor = Gio.File.new_for_path(STATE_DIR).monitor_directory(Gio.FileMonitorFlags.NONE, None)
        self.monitor.connect("changed", self.on_dir_changed)
        self.reg_monitor = None
        if os.path.isdir(REGISTRY_DIR):
            self.reg_monitor = Gio.File.new_for_path(REGISTRY_DIR).monitor_directory(Gio.FileMonitorFlags.NONE, None)
            self.reg_monitor.connect("changed", self.on_dir_changed)
        self.connect("configure-event", self.on_configure)
        self.connect("delete-event", lambda *_: self.quit())

        self.reload()
        if not snapshot:
            GLib.timeout_add_seconds(30, self.tick)
            self.place()

    # ---------- look ----------
    def is_dark(self):
        forced = os.environ.get("CLAUDE_STATUS_THEME")
        if forced in ("dark", "light"):
            return forced == "dark"
        if self.iface is not None:
            try:
                return self.iface.get_string("color-scheme") == "prefer-dark"
            except Exception:
                pass
        return True

    def apply_theme(self):
        self.css.load_from_data(css_for(self.is_dark()).encode())

    def update_buttons(self):
        muted = self.conf["muted"]
        self.mute_btn.get_child().set_from_icon_name(
            "audio-volume-muted-symbolic" if muted else "audio-volume-high-symbolic", Gtk.IconSize.MENU)
        self.mute_btn.set_tooltip_text("Sound and popups are off (the screen glow still shows)" if muted else "Turn off sound and popups")
        collapsed = self.conf["collapsed"]
        self.fold_btn.get_child().set_from_icon_name(
            "pan-down-symbolic" if collapsed else "pan-up-symbolic", Gtk.IconSize.MENU)
        self.fold_btn.set_tooltip_text("Show chats" if collapsed else "Fold to a bar")

    def set_pointer(self, on):
        win = self.get_window()
        if win is None:
            return
        if on and self.pointer is None:
            self.pointer = Gdk.Cursor.new_from_name(win.get_display(), "pointer")
        win.set_cursor(self.pointer if on else None)

    # ---------- position / config ----------
    def place(self):
        x, y = self.conf.get("x"), self.conf.get("y")
        if x is None or y is None:
            display = Gdk.Display.get_default()
            mon = display.get_primary_monitor() or display.get_monitor(0)
            wa = mon.get_workarea()
            x, y = wa.x + wa.width - WIDTH - 44, wa.y + 6
        self.move(int(x), int(y))

    def save_conf(self):
        if self.snapshot:
            return
        os.makedirs(os.path.dirname(CONF_PATH), exist_ok=True)
        tmp = CONF_PATH + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.conf, f, indent=2)
        os.replace(tmp, CONF_PATH)

    def on_configure(self, *_):
        if self._save_id:
            GLib.source_remove(self._save_id)
        self._save_id = GLib.timeout_add(600, self._save_position)
        return False

    def _save_position(self):
        self._save_id = 0
        x, y = self.get_position()
        if (x, y) != (self.conf.get("x"), self.conf.get("y")):
            self.conf["x"], self.conf["y"] = x, y
            self.save_conf()
        return False

    # ---------- actions ----------
    def on_header_press(self, _w, ev):
        if ev.button == 3:
            self.alert_menu(ev)
            return True
        if ev.button != 1:
            return False
        if ev.type == Gdk.EventType._2BUTTON_PRESS:
            self.toggle_collapse()
            return True
        self.begin_move_drag(ev.button, int(ev.x_root), int(ev.y_root), ev.time)
        return True

    def alert_menu(self, ev):
        menu = Gtk.Menu()
        for text, key in (("Screen edge glow", "glow"), ("Desktop popup when it needs you", "notify_needs_you"),
                          ("Sound when it needs you", "sound_needs_you"), ("Sound when done", "sound_done")):
            item = Gtk.CheckMenuItem(label=text)
            item.set_active(bool(self.conf.get(key)))
            item.connect("toggled", self.set_flag, key)
            menu.append(item)
        menu.append(Gtk.SeparatorMenuItem())
        projects = Gtk.MenuItem(label="Projects")
        sub = Gtk.Menu()
        for p in self.projects:
            item = Gtk.CheckMenuItem(label=f"{p['name']}  ({p['count']})" if p["count"] else p["name"])
            item.set_active(p["shown"])
            item.connect("toggled", self.toggle_project, p["root"])
            sub.append(item)
        if not self.projects:
            none = Gtk.MenuItem(label="No projects yet")
            none.set_sensitive(False)
            sub.append(none)
        projects.set_submenu(sub)
        menu.append(projects)
        menu.append(Gtk.SeparatorMenuItem())
        test = Gtk.MenuItem(label="Show a test glow")
        test.connect("activate", lambda *_: self.flash("needs_you"))
        menu.append(test)
        menu.show_all()
        menu.popup_at_pointer(ev)

    def toggle_project(self, item, root):
        set_project_shown(root, item.get_active())
        self.conf["hidden_projects"] = load_conf()["hidden_projects"]
        self.prev = None  # no alerts for chats of a project that was just switched on
        self.reload()

    def set_flag(self, item, key):
        self.conf[key] = item.get_active()
        self.save_conf()

    def flash(self, state):
        rgb, pulses, depth = GLOW[state]
        if self.conf.get("glow"):
            self.glows = [g for g in self.glows if g.strips] + [EdgeGlow(rgb, pulses, depth)]
        ctx = self.card.get_style_context()
        ctx.add_class(f"alert-{state}")
        GLib.timeout_add(int(pulses * EdgeGlow.PULSE * 1000) + 400,
                         lambda: (ctx.remove_class(f"alert-{state}"), False)[1])

    def toggle_collapse(self, *_):
        self.conf["collapsed"] = not self.conf["collapsed"]
        self.revealer.set_reveal_child(not self.conf["collapsed"])
        self.update_buttons()
        self.save_conf()

    def toggle_mute(self, *_):
        self.conf["muted"] = not self.conf["muted"]
        self.update_buttons()
        self.save_conf()

    def quit(self):
        self._save_position()
        Gtk.main_quit()
        return False

    def open_session(self, s):
        """Bring the session's VS Code window forward, then reveal that exact Claude tab."""
        self.seen.add((s["session_id"], s.get("since")))
        env = clean_env()
        run_quiet(["code", vscode_root(s.get("cwd", ""))], env=env)
        url = "vscode://anthropic.claude-code/open?session=" + quote(s["session_id"])
        GLib.timeout_add(700, lambda: (run_quiet(["code", "--open-url", url], env=env), False)[1])
        self.render()

    def remove_session(self, s):
        try:
            os.remove(os.path.join(STATE_DIR, s["session_id"] + ".json"))
        except OSError:
            pass

    def mark_seen(self, s):
        self.seen.add((s["session_id"], s.get("since")))
        self.render()

    def on_tile_press(self, _w, ev, s):
        if ev.button != 3:
            return False
        menu = Gtk.Menu()
        for text, fn in (("Open this chat", lambda *_: self.open_session(s)),
                         ("Mark as seen", lambda *_: self.mark_seen(s)),
                         ("Remove from list", lambda *_: self.remove_session(s))):
            item = Gtk.MenuItem(label=text)
            item.connect("activate", fn)
            menu.append(item)
        menu.show_all()
        self.menu_open = True
        menu.connect("deactivate", lambda *_: setattr(self, "menu_open", False))
        menu.popup_at_pointer(ev)
        return True

    # ---------- data ----------
    def on_dir_changed(self, *_):
        if self._reload_id:
            return
        self._reload_id = GLib.timeout_add(150, self._debounced_reload)

    def _debounced_reload(self):
        self._reload_id = 0
        self.reload()
        return False

    def tick(self):
        if not self.menu_open:
            self.reload()
        return True

    def reload(self):
        everything = collect(self.conf)
        self.projects = project_list(everything, self.conf)
        sessions = visible(everything, self.conf)
        self.alert(sessions)
        self.sessions = sessions
        self.render()

    def display_name(self, s):
        return display_name(s)

    def alert(self, sessions):
        current = {s["session_id"]: s for s in sessions}
        prev, self.prev = self.prev, {k: v.get("state") for k, v in current.items()}
        if prev is None or self.snapshot:
            return
        loud = not self.conf["muted"]
        for sid, s in current.items():
            before, state = prev.get(sid), s.get("state")
            if before == state:
                continue
            name = self.display_name(s)
            if state == "needs_you":
                self.flash("needs_you")
                if loud and self.conf["notify_needs_you"]:
                    reason = s.get("reason") or ""
                    run_quiet(["notify-send", "-a", "Claude", "-i", "dialog-question",
                               f"Claude needs you: {name}", reason[:1].upper() + reason[1:]])
                if loud and self.conf["sound_needs_you"]:
                    run_quiet(["canberra-gtk-play", "-i", "message-new-instant"])
            elif state == "done" and before == "working":
                self.flash("done")
                if loud and self.conf["sound_done"]:
                    run_quiet(["canberra-gtk-play", "-i", "complete"])
            elif state == "error":
                self.flash("error")
                if loud:
                    run_quiet(["notify-send", "-a", "Claude", "-i", "dialog-error",
                               f"Claude stopped with an error: {name}", ""])

    # ---------- view ----------
    def effective_state(self, s):
        st = s.get("state", "idle")
        if st == "done" and (s["session_id"], s.get("since")) in self.seen:
            return "seen"
        return st

    def render(self):
        now = time.time()
        for box in (self.list, self.summary):
            for child in box.get_children():
                box.remove(child)
                child.destroy()

        counts = {}
        for s in self.sessions:
            st = self.effective_state(s)
            counts[st] = counts.get(st, 0) + 1
        words = {"needs_you": lambda n: f"{n} need{'s' if n == 1 else ''} you",
                 "error": lambda n: f"{n} error", "working": lambda n: f"{n} working",
                 "done": lambda n: f"{n} done"}
        shown = 0
        for key in ("needs_you", "error", "working", "done"):
            if counts.get(key):
                self.summary.pack_start(label(words[key](counts[key]), "pill", f"pill-{key}", ellipsize=False),
                                        False, False, 0)
                shown += 1
        if counts.get("idle") and shown < 3:
            self.summary.pack_start(label(f"{counts['idle']} idle", "pill", "pill-idle", ellipsize=False),
                                    False, False, 0)
            shown += 1
        if not shown:
            self.summary.pack_start(label("All quiet" if self.sessions else "No chats yet", "quiet"),
                                    False, False, 0)
        self.summary.show_all()

        if not self.sessions:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            box.set_margin_top(6)
            box.set_margin_bottom(8)
            box.pack_start(label("Nothing running", "empty-title", xalign=0.5), False, False, 0)
            hint = label("Your Claude chats show up here when you send a prompt.", "empty",
                         xalign=0.5, ellipsize=False)
            hint.set_line_wrap(True)
            box.pack_start(hint, False, False, 0)
            self.list.pack_start(box, False, False, 0)

        for s in self.sessions:
            self.list.pack_start(self.build_tile(s, now), False, False, 0)
        self.list.show_all()
        self.resize(1, 1)

    def build_tile(self, s, now):
        state = s.get("state", "idle")
        shown = self.effective_state(s)
        tile = Gtk.Button()
        tile.set_relief(Gtk.ReliefStyle.NONE)
        tile.set_can_focus(False)
        tctx = tile.get_style_context()
        tctx.add_class("tile")
        tctx.add_class(f"tile-{shown}")
        if shown == "seen":
            tile.set_opacity(0.6)
        tile.connect("clicked", lambda *_: self.open_session(s))
        tile.connect("button-press-event", self.on_tile_press, s)
        tile.connect("enter-notify-event", lambda *_: self.set_pointer(True))
        tile.connect("leave-notify-event", lambda *_: self.set_pointer(False))

        row = Gtk.Box(spacing=11)
        tile.add(row)

        badge = Gtk.Box()
        badge.set_valign(Gtk.Align.CENTER)
        badge.get_style_context().add_class("badge")
        badge.get_style_context().add_class(f"badge-{shown}")
        badge.set_halign(Gtk.Align.START)
        badge.set_hexpand(False)
        badge.set_size_request(32, 32)
        img = Gtk.Image.new_from_icon_name(ICON.get(state, ICON["idle"]), Gtk.IconSize.MENU)
        img.set_halign(Gtk.Align.CENTER)
        img.set_valign(Gtk.Align.CENTER)
        badge.set_center_widget(img)
        row.pack_start(badge, False, False, 0)

        mid = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        mid.set_valign(Gtk.Align.CENTER)
        mid.pack_start(label(self.display_name(s), "name"), False, False, 0)

        bits = []
        if state == "needs_you":
            reason = s.get("reason") or "waiting for you"
            bits.append(reason[:1].upper() + reason[1:])
        elif state == "error":
            bits.append("Stopped with an error")
        elif state == "working":
            bits.append("Working")
        elif state == "done":
            bits.append("Done" if shown == "seen" else "Finished, take a look")
        else:
            bits.append("Open, idle")
        if s["ticket"] and s["ticket"] not in self.display_name(s):
            bits.append(s["ticket"])
        if s["folder"] and s["folder"] not in (self.conf.get("quiet_folders") or []):
            bits.append(s["folder"])
        subline = Gtk.Box(spacing=0)
        subline.pack_start(label("  ·  ".join(bits), "sub", f"sub-{state}"), True, True, 0)
        tokens = s.get("ctx")
        warn_at = self.conf.get("context_warn_tokens") or DEFAULT_CONF["context_warn_tokens"]
        if tokens and tokens >= warn_at:
            subline.pack_start(label(f"  ·  {fmt_tokens(tokens)} hand off", "warn", ellipsize=False),
                               False, False, 0)
        mid.pack_start(subline, False, False, 0)
        row.pack_start(mid, True, True, 0)

        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        right.set_valign(Gtk.Align.CENTER)
        right.pack_start(label(ago(now - s.get("since", now)), "time", xalign=1.0, ellipsize=False),
                         False, False, 0)
        if tokens and tokens < warn_at:
            right.pack_start(label(fmt_tokens(tokens), "tok", xalign=1.0, ellipsize=False), False, False, 0)
        row.pack_start(right, False, False, 0)

        tip = [self.display_name(s), ""]
        tip.append(f"{STATE_TEXT.get(state, state)} since {fmt_time(s.get('since', now), self.conf)}")
        if s["branch"]:
            tip.append(f"Branch: {s['branch']}")
        tip.append(f"Folder: {s.get('cwd', '')}")
        if tokens:
            tip.append(f"Context: {tokens:,} tokens")
        if s.get("last_prompt"):
            tip.append(f"Last prompt: {s['last_prompt']}")
        tip.append("")
        tip.append("Click to open this chat. Right-click for more.")
        tile.set_tooltip_text("\n".join(tip))
        return tile


def snapshot(out_path):
    win = StatusWidget(snapshot=True)
    off = Gtk.OffscreenWindow()
    card = win.get_child()
    win.remove(card)
    off.add(card)
    off.show_all()
    for _ in range(50):
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.01)
    pix = off.get_pixbuf()
    pix.savev(out_path, "png", [], [])
    print("saved", out_path, pix.get_width(), "x", pix.get_height())


def main():
    if len(sys.argv) > 2 and sys.argv[1] == "--glow":
        rgb, pulses, depth = GLOW[sys.argv[2]]
        g = EdgeGlow(rgb, pulses, depth)
        GLib.timeout_add(int(pulses * EdgeGlow.PULSE * 1000) + 300, Gtk.main_quit)
        Gtk.main()
        print("glow shown on", len(g.strips) // 4, "screen(s)")
        return
    if len(sys.argv) > 2 and sys.argv[1] == "--snapshot":
        snapshot(sys.argv[2])
        return
    os.makedirs(os.path.dirname(LOCK_PATH), exist_ok=True)
    lock = open(LOCK_PATH, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("Claude Status is already running.")
        return
    win = StatusWidget()
    win.show_all()
    Gtk.main()


if __name__ == "__main__":
    main()
