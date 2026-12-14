// Claude Status for GNOME Shell.
//
// Two views of the same data, switchable from the menu:
//   panel    - a button in the top bar / taskbar with a drop-down list (default)
//   floating - a card you can drag anywhere; it stays inside the screen
// The data comes from backend.py (installed by install.sh into
// ~/.local/share/claude-status); this file only draws and forwards clicks.
// Nothing here uses the network.

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Config from 'resource:///org/gnome/shell/misc/config.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

const APP_DIR = GLib.getenv('CLAUDE_STATUS_APP_DIR') || `${GLib.get_user_data_dir()}/claude-status`;
const BACKEND = `${APP_DIR}/backend.py`;
const LOG = `${GLib.get_user_state_dir()}/claude-status/backend.log`;
const MAX_RESTARTS = 5;
const SHELL_MAJOR = parseInt(Config.PACKAGE_VERSION.split('.')[0], 10);
const CARD_MARGIN = 12;

const PILLS = ['needs_you', 'error', 'working', 'done'];
const ICON = {
    needs_you: 'dialog-question-symbolic', error: 'dialog-error-symbolic',
    working: 'emblem-synchronizing-symbolic', done: 'object-select-symbolic',
    seen: 'object-select-symbolic', idle: 'media-playback-pause-symbolic',
};
const SUMMARY = {
    needs_you: n => `${n} need${n === 1 ? 's' : ''} you`, error: n => `${n} error`,
    working: n => `${n} working`, done: n => `${n} done`, idle: n => `${n} idle`,
};
// [rgb, pulses, depth px]
const GLOW = {
    needs_you: [[255, 189, 31], 3, 26], error: [[255, 92, 92], 2, 22], done: [[107, 204, 94], 1, 14],
};
const ALERT_FLAGS = [
    ['Screen edge glow', 'glow'], ['Desktop popup when it needs you', 'notify_needs_you'],
    ['Sound when it needs you', 'sound_needs_you'], ['Sound when done', 'sound_done'],
];

// St.BoxLayout took 'orientation' in GNOME 48; older shells only know 'vertical'.
function vbox(params = {}) {
    return SHELL_MAJOR >= 48
        ? new St.BoxLayout({...params, orientation: Clutter.Orientation.VERTICAL})
        : new St.BoxLayout({...params, vertical: true});
}

function iconButton(iconName, label, onClick) {
    const icon = new St.Icon({icon_name: iconName, style_class: 'cs-btn-icon'});
    const btn = new St.Button({
        style_class: 'cs-icon-btn', child: icon, can_focus: true, accessible_name: label,
        y_align: Clutter.ActorAlign.CENTER,
    });
    btn.connect('clicked', onClick);
    btn._icon = icon;
    return btn;
}

function summaryText(data) {
    const counts = data.counts || {};
    const words = [];
    for (const k of [...PILLS, 'idle']) {
        if (counts[k] && (k !== 'idle' || words.length < 3))
            words.push(SUMMARY[k](counts[k]));
    }
    if (words.length)
        return words.join('  ·  ');
    return data.sessions.length ? 'All quiet' : 'No chats yet';
}

function fillPills(box, counts) {
    box.destroy_all_children();
    for (const k of PILLS) {
        if (counts[k]) {
            box.add_child(new St.Label({
                text: String(counts[k]), style_class: `cs-pill cs-pill-${k}`,
                y_align: Clutter.ActorAlign.CENTER, accessible_name: SUMMARY[k](counts[k]),
            }));
        }
    }
}

// The pieces of one chat row; the panel puts them in a menu item, the card in a reactive box.
function tileParts(s, ext) {
    const badge = new St.Bin({
        style_class: `cs-badge cs-badge-${s.shown}`, y_align: Clutter.ActorAlign.CENTER,
        child: new St.Icon({icon_name: ICON[s.shown] || ICON.idle, style_class: 'cs-badge-icon'}),
    });

    const mid = vbox({x_expand: true, y_align: Clutter.ActorAlign.CENTER, style_class: 'cs-mid'});
    mid.add_child(new St.Label({text: s.name, style_class: 'cs-name'}));
    const subRow = new St.BoxLayout();
    subRow.add_child(new St.Label({text: s.sub, style_class: `cs-sub cs-sub-${s.state}`}));
    if (s.warn)
        subRow.add_child(new St.Label({text: `  ·  ${s.warn}`, style_class: 'cs-warn'}));
    mid.add_child(subRow);
    mid.add_child(new St.Label({text: s.detail, style_class: 'cs-detail'}));

    const right = vbox({y_align: Clutter.ActorAlign.CENTER, style_class: 'cs-right'});
    right.add_child(new St.Label({text: s.time, style_class: 'cs-time', x_align: Clutter.ActorAlign.END}));
    right.add_child(new St.Label({text: s.tok || ' ', style_class: 'cs-tok', x_align: Clutter.ActorAlign.END}));

    const actions = new St.BoxLayout({style_class: 'cs-actions', y_align: Clutter.ActorAlign.CENTER});
    if (s.shown === 'done')
        actions.add_child(iconButton('object-select-symbolic', 'Mark as seen', () => ext.send({cmd: 'seen', sid: s.sid})));
    else
        actions.add_child(new St.Widget({style_class: 'cs-icon-slot'}));
    actions.add_child(iconButton('window-close-symbolic', 'Remove from list', () => ext.send({cmd: 'remove', sid: s.sid})));

    const accessible = `${s.name}. ${s.sub}. ${s.time}`;
    return {parts: [badge, mid, right, actions], actions, accessible, firstAction: actions.get_first_child()};
}

function fromActions(actions, event) {
    const actor = event ? global.stage.get_event_actor(event) : null;
    return Boolean(actor && actions.contains(actor));
}

function emptyBox(title, hint) {
    const box = vbox({x_expand: true, style_class: 'cs-empty'});
    box.add_child(new St.Label({text: title, style_class: 'cs-empty-title', x_align: Clutter.ActorAlign.CENTER}));
    const h = new St.Label({text: hint, style_class: 'cs-empty-hint', x_align: Clutter.ActorAlign.CENTER});
    h.clutter_text.line_wrap = true;
    box.add_child(h);
    return box;
}

// Projects, Alerts and the mode switch: the same menu in both views.
class SettingsSection {
    constructor(menu, ext, mode) {
        this._ext = ext;
        this._projectsKey = null;
        this._projectSwitches = {};

        this._projectsItem = new PopupMenu.PopupSubMenuMenuItem('Projects');
        menu.addMenuItem(this._projectsItem);

        const alerts = new PopupMenu.PopupSubMenuMenuItem('Alerts');
        this._switches = {};
        for (const [text, key] of ALERT_FLAGS) {
            const sw = new PopupMenu.PopupSwitchMenuItem(text, false);
            sw.connect('toggled', (_i, state) => ext.send({cmd: 'set', key, value: state}));
            alerts.menu.addMenuItem(sw);
            this._switches[key] = sw;
        }
        const test = new PopupMenu.PopupMenuItem('Show a test glow');
        test.connect('activate', () => ext.flash('needs_you', true));
        alerts.menu.addMenuItem(test);
        menu.addMenuItem(alerts);
        this._alertsItem = alerts;

        menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        if (mode === 'panel') {
            const item = new PopupMenu.PopupImageMenuItem('Show as a floating card', 'view-restore-symbolic');
            item.connect('activate', () => ext.setMode('floating'));
            menu.addMenuItem(item);
            this._modeItem = item;
        } else {
            const dock = new PopupMenu.PopupImageMenuItem('Dock in the top bar', 'go-top-symbolic');
            dock.connect('activate', () => ext.setMode('panel'));
            menu.addMenuItem(dock);
            const reset = new PopupMenu.PopupImageMenuItem('Move card to the corner', 'view-pin-symbolic');
            reset.connect('activate', () => ext.view?.resetPosition?.());
            menu.addMenuItem(reset);
        }
    }

    update(data) {
        const conf = data.conf || {};
        for (const [key, sw] of Object.entries(this._switches)) {
            if (sw.state !== Boolean(conf[key]))
                sw.setToggleState(Boolean(conf[key]));
        }
        this._updateProjects(data.projects || []);
    }

    // One switch per project (git root). Rebuilt only when the set of projects changes,
    // so an open submenu does not flicker on every refresh.
    _updateProjects(projects) {
        const off = projects.filter(p => !p.shown).length;
        this._projectsItem.label.text = off ? `Projects (${off} hidden)` : 'Projects';
        const key = projects.map(p => p.root).join('\n');
        if (key !== this._projectsKey) {
            this._projectsKey = key;
            this._projectSwitches = {};
            this._projectsItem.menu.removeAll();
            if (!projects.length)
                this._projectsItem.menu.addMenuItem(new PopupMenu.PopupMenuItem('No projects yet', {reactive: false}));
            for (const p of projects) {
                const sw = new PopupMenu.PopupSwitchMenuItem(p.name, p.shown);
                sw.connect('toggled', (_i, state) => this._ext.send({cmd: 'project', root: p.root, show: state}));
                this._projectsItem.menu.addMenuItem(sw);
                this._projectSwitches[p.root] = sw;
            }
        }
        for (const p of projects) {
            const sw = this._projectSwitches[p.root];
            if (!sw)
                continue;
            if (sw.state !== p.shown)
                sw.setToggleState(p.shown);
            sw.label.text = p.count ? `${p.name}  (${p.count})` : p.name;
        }
    }
}

// ---------- panel view ----------
const PanelView = GObject.registerClass(
class ClaudeStatusPanelView extends PanelMenu.Button {
    _init(ext) {
        super._init(0.5, 'Claude Status', false);
        this._ext = ext;
        this.mode = 'panel';

        const box = new St.BoxLayout({style_class: 'cs-panel', y_align: Clutter.ActorAlign.CENTER});
        this._glyph = new St.Label({text: '✻', style_class: 'cs-glyph', y_align: Clutter.ActorAlign.CENTER});
        this._pills = new St.BoxLayout({style_class: 'cs-pills', y_align: Clutter.ActorAlign.CENTER});
        box.add_child(this._glyph);
        box.add_child(this._pills);
        this.add_child(box);
        this.menu.actor.add_style_class_name('cs-menu');

        // a plain box, not a menu item: non-clickable menu items are drawn greyed out
        const header = new St.BoxLayout({style_class: 'cs-header'});
        header.add_child(new St.Label({text: '✻', style_class: 'cs-glyph cs-glyph-big', y_align: Clutter.ActorAlign.CENTER}));
        const titleBox = vbox({x_expand: true, y_align: Clutter.ActorAlign.CENTER});
        titleBox.add_child(new St.Label({text: 'Claude', style_class: 'cs-title'}));
        this._summary = new St.Label({text: 'Starting…', style_class: 'cs-summary'});
        titleBox.add_child(this._summary);
        header.add_child(titleBox);
        this._mute = iconButton('audio-volume-high-symbolic', 'Mute alerts',
            () => ext.send({cmd: 'set', key: 'muted', value: !ext.conf('muted')}));
        header.add_child(this._mute);
        this.menu.box.add_child(header);

        // chat list: a menu section moved into a scroll view, so a long list scrolls
        this._list = new PopupMenu.PopupMenuSection();
        this.menu.addMenuItem(this._list);
        this.menu.box.remove_child(this._list.actor);
        this._scroll = new St.ScrollView({
            style_class: 'cs-scroll', hscrollbar_policy: St.PolicyType.NEVER,
            vscrollbar_policy: St.PolicyType.AUTOMATIC, child: this._list.actor,
        });
        this.menu.box.insert_child_above(this._scroll, header);

        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this._settings = new SettingsSection(this.menu, ext, 'panel');

        this.menu.connect('open-state-changed', (_m, open) => {
            if (open)
                ext.send({cmd: 'refresh'});
        });
    }

    setOffline(text) {
        this._pills.destroy_all_children();
        this._glyph.style_class = 'cs-glyph cs-glyph-off';
        this._summary.text = text;
        this._list.removeAll();
        this._list.addMenuItem(this._wrap(emptyBox('Claude Status is not running', text)));
    }

    update(data) {
        const counts = data.counts || {};
        const urgent = ['needs_you', 'error'].find(k => counts[k]);
        this._glyph.style_class = `cs-glyph ${urgent ? `cs-glyph-${urgent}` : ''}`;
        fillPills(this._pills, counts);
        this._summary.text = summaryText(data);
        this._mute._icon.icon_name = data.conf?.muted ? 'audio-volume-muted-symbolic' : 'audio-volume-high-symbolic';
        this._mute.accessible_name = data.conf?.muted ? 'Unmute alerts' : 'Mute alerts';
        this._settings.update(data);

        this._list.removeAll();
        if (!data.sessions.length)
            this._list.addMenuItem(this._wrap(emptyBox('Nothing running', 'Your Claude chats show up here when you send a prompt.')));
        for (const s of data.sessions) {
            const item = new PopupMenu.PopupBaseMenuItem({style_class: `cs-tile cs-tile-${s.shown}`});
            const {parts, actions, accessible, firstAction} = tileParts(s, this._ext);
            parts.forEach(p => item.add_child(p));
            item.accessible_name = accessible;
            item._sid = s.sid; // lets docs/make-tutorial.sh find rows
            item._firstAction = firstAction;
            if (s.shown === 'seen')
                item.opacity = 150;
            item.connect('activate', (_i, event) => {
                if (!fromActions(actions, event))
                    this._ext.send({cmd: 'open', sid: s.sid});
            });
            this._list.addMenuItem(item);
        }
    }

    _wrap(child) {
        const item = new PopupMenu.PopupBaseMenuItem({reactive: false, can_focus: false});
        item.add_child(child);
        return item;
    }
});

// ---------- floating view ----------
class FloatingView {
    constructor(ext) {
        this._ext = ext;
        this.mode = 'floating';
        this._placed = false;
        this._collapsed = Boolean(ext.conf('card_collapsed'));

        this.card = vbox({style_class: 'cs-card', reactive: true, accessible_name: 'Claude Status'});

        // header: drag handle, double-click collapses
        this._header = new St.BoxLayout({style_class: 'cs-card-header', reactive: true, track_hover: true});
        this._glyph = new St.Label({text: '✻', style_class: 'cs-glyph cs-glyph-big', y_align: Clutter.ActorAlign.CENTER});
        this._header.add_child(this._glyph);
        const titleBox = vbox({x_expand: true, y_align: Clutter.ActorAlign.CENTER});
        titleBox.add_child(new St.Label({text: 'Claude', style_class: 'cs-title'}));
        this._summary = new St.Label({text: 'Starting…', style_class: 'cs-summary'});
        titleBox.add_child(this._summary);
        this._header.add_child(titleBox);
        this._pills = new St.BoxLayout({style_class: 'cs-pills', y_align: Clutter.ActorAlign.CENTER});
        this._header.add_child(this._pills);
        this._mute = iconButton('audio-volume-high-symbolic', 'Mute alerts',
            () => ext.send({cmd: 'set', key: 'muted', value: !ext.conf('muted')}));
        this._collapse = iconButton('pan-up-symbolic', 'Collapse', () => this.toggleCollapsed());
        this._more = iconButton('view-more-symbolic', 'Menu', () => this._menu.toggle());
        [this._mute, this._collapse, this._more].forEach(b => this._header.add_child(b));
        this.card.add_child(this._header);

        this._list = vbox({style_class: 'cs-card-list'});
        this._scroll = new St.ScrollView({
            style_class: 'cs-card-scroll', hscrollbar_policy: St.PolicyType.NEVER,
            vscrollbar_policy: St.PolicyType.AUTOMATIC, child: this._list,
        });
        this.card.add_child(this._scroll);

        // settings menu under the "more" button
        this._menu = new PopupMenu.PopupMenu(this._more, 0.5, St.Side.TOP);
        this._menu.actor.add_style_class_name('cs-menu');
        Main.uiGroup.add_child(this._menu.actor);
        this._menu.actor.hide();
        this._menuManager = new PopupMenu.PopupMenuManager(this.card);
        this._menuManager.addMenu(this._menu);
        this._settings = new SettingsSection(this._menu, ext, 'floating');

        Main.layoutManager.addTopChrome(this.card, {trackFullscreen: true});
        this._header.connect('button-press-event', (_a, e) => this._onPress(e));
        this._header.connect('motion-event', (_a, e) => this._onMotion(e));
        this._header.connect('button-release-event', (_a, e) => this._onRelease(e));
        this._monitorsId = Main.layoutManager.connect('monitors-changed', () => this._clamp(true));
        this._heightId = this.card.connect('notify::height', () => this._clamp(false));
        this._applyCollapsed();
    }

    destroy() {
        this._endDrag();
        Main.layoutManager.disconnect(this._monitorsId);
        this.card.disconnect(this._heightId);
        this._menu.destroy();
        Main.layoutManager.removeChrome(this.card);
        this.card.destroy();
    }

    setOffline(text) {
        this._pills.destroy_all_children();
        this._glyph.style_class = 'cs-glyph cs-glyph-big cs-glyph-off';
        this._summary.text = text;
        this._list.destroy_all_children();
        this._list.add_child(emptyBox('Claude Status is not running', text));
        this._place();
    }

    update(data) {
        const counts = data.counts || {};
        const urgent = ['needs_you', 'error'].find(k => counts[k]);
        this._glyph.style_class = `cs-glyph cs-glyph-big ${urgent ? `cs-glyph-${urgent}` : ''}`;
        this.card.style_class = `cs-card ${urgent ? `cs-card-${urgent}` : ''}`;
        fillPills(this._pills, counts);
        this._summary.text = summaryText(data);
        this._mute._icon.icon_name = data.conf?.muted ? 'audio-volume-muted-symbolic' : 'audio-volume-high-symbolic';
        this._mute.accessible_name = data.conf?.muted ? 'Unmute alerts' : 'Mute alerts';
        this._settings.update(data);

        this._list.destroy_all_children();
        if (!data.sessions.length)
            this._list.add_child(emptyBox('Nothing running', 'Your Claude chats show up here when you send a prompt.'));
        for (const s of data.sessions)
            this._list.add_child(this._tile(s));
        this._place();
    }

    _tile(s) {
        const tile = new St.BoxLayout({
            style_class: `cs-tile cs-card-tile cs-tile-${s.shown}`, reactive: true, track_hover: true, can_focus: true,
        });
        const {parts, actions, accessible} = tileParts(s, this._ext);
        parts.forEach(p => tile.add_child(p));
        tile.accessible_name = accessible;
        if (s.shown === 'seen')
            tile.opacity = 150;
        const open = () => this._ext.send({cmd: 'open', sid: s.sid});
        tile.connect('button-release-event', (_a, e) => {
            if (e.get_button() !== 1 || fromActions(actions, e))
                return Clutter.EVENT_PROPAGATE;
            open();
            return Clutter.EVENT_STOP;
        });
        tile.connect('key-press-event', (_a, e) => {
            const key = e.get_key_symbol();
            if (key === Clutter.KEY_Return || key === Clutter.KEY_KP_Enter || key === Clutter.KEY_space) {
                open();
                return Clutter.EVENT_STOP;
            }
            return Clutter.EVENT_PROPAGATE;
        });
        return tile;
    }

    toggleCollapsed() {
        this._collapsed = !this._collapsed;
        this._applyCollapsed();
        this._ext.send({cmd: 'set', key: 'card_collapsed', value: this._collapsed});
    }

    _applyCollapsed() {
        this._scroll.visible = !this._collapsed;
        this._collapse._icon.icon_name = this._collapsed ? 'pan-down-symbolic' : 'pan-up-symbolic';
        this._collapse.accessible_name = this._collapsed ? 'Expand' : 'Collapse';
    }

    resetPosition() {
        this._ext.send({cmd: 'set', key: 'card_x', value: null});
        this._ext.send({cmd: 'set', key: 'card_y', value: null});
        this._moveToCorner();
    }

    // First placement: the saved spot if it is still on a screen, else the top-right corner.
    _place() {
        if (this._placed)
            return;
        this._placed = true;
        const x = this._ext.conf('card_x');
        const y = this._ext.conf('card_y');
        if (Number.isInteger(x) && Number.isInteger(y)) {
            this.card.set_position(x, y);
            this._clamp(false);
        } else {
            this._moveToCorner();
        }
    }

    _moveToCorner() {
        const wa = Main.layoutManager.getWorkAreaForMonitor(Main.layoutManager.primaryIndex);
        const [, natW] = this.card.get_preferred_width(-1);
        this.card.set_position(wa.x + wa.width - natW - CARD_MARGIN, wa.y + CARD_MARGIN);
    }

    // Keep the whole card on the monitor it is on (or the nearest one).
    _clamp(save) {
        const cx = this.card.x + this.card.width / 2;
        const cy = this.card.y + Math.min(this.card.height, 40) / 2;
        let index = Main.layoutManager.primaryIndex;
        let best = Infinity;
        Main.layoutManager.monitors.forEach((m, i) => {
            const dx = Math.max(m.x - cx, 0, cx - (m.x + m.width));
            const dy = Math.max(m.y - cy, 0, cy - (m.y + m.height));
            if (dx * dx + dy * dy < best) {
                best = dx * dx + dy * dy;
                index = i;
            }
        });
        const wa = Main.layoutManager.getWorkAreaForMonitor(index);
        const x = Math.round(Math.min(Math.max(this.card.x, wa.x), wa.x + wa.width - this.card.width));
        const y = Math.round(Math.min(Math.max(this.card.y, wa.y), wa.y + wa.height - this.card.height));
        if (x !== this.card.x || y !== this.card.y)
            this.card.set_position(x, y);
        if (save)
            this._savePosition();
    }

    _savePosition() {
        this._ext.send({cmd: 'set', key: 'card_x', value: Math.round(this.card.x)});
        this._ext.send({cmd: 'set', key: 'card_y', value: Math.round(this.card.y)});
    }

    _onPress(event) {
        if (event.get_button() !== 1)
            return Clutter.EVENT_PROPAGATE;
        const actor = global.stage.get_event_actor(event);
        if ([this._mute, this._collapse, this._more].some(b => b.contains(actor)))
            return Clutter.EVENT_PROPAGATE;
        if (event.get_click_count?.() === 2) {
            this.toggleCollapsed();
            return Clutter.EVENT_STOP;
        }
        const [px, py] = event.get_coords();
        this._drag = {dx: px - this.card.x, dy: py - this.card.y, moved: false};
        this._grab = global.stage.grab(this._header);
        return Clutter.EVENT_STOP;
    }

    _onMotion(event) {
        if (!this._drag)
            return Clutter.EVENT_PROPAGATE;
        const [px, py] = event.get_coords();
        this.card.set_position(Math.round(px - this._drag.dx), Math.round(py - this._drag.dy));
        this._drag.moved = true;
        return Clutter.EVENT_STOP;
    }

    _onRelease(_event) {
        if (!this._drag)
            return Clutter.EVENT_PROPAGATE;
        const moved = this._drag.moved;
        this._endDrag();
        if (moved)
            this._clamp(true);
        return Clutter.EVENT_STOP;
    }

    _endDrag() {
        this._grab?.dismiss();
        this._grab = null;
        this._drag = null;
    }
}

// ---------- extension ----------
export default class ClaudeStatusExtension extends Extension {
    enable() {
        this._glows = [];
        this._restarts = 0;
        this._stopping = false;
        this._data = null;
        this.view = null;
        this._setView('panel');
        this.view.setOffline('Starting…');
        this._start();
    }

    disable() {
        this._stopping = true;
        if (this._retryId) {
            GLib.source_remove(this._retryId);
            this._retryId = 0;
        }
        this._stop();
        for (const g of this._glows)
            g.destroy();
        this._glows = [];
        this.view?.destroy();
        this.view = null;
        this._data = null;
    }

    conf(key) {
        return this._data?.conf?.[key];
    }

    setMode(mode) {
        this.send({cmd: 'set', key: 'mode', value: mode});
        this._setView(mode);
    }

    _setView(mode) {
        if (this.view?.mode === mode)
            return;
        this.view?.destroy();
        if (mode === 'floating') {
            this.view = new FloatingView(this);
        } else {
            this.view = new PanelView(this);
            Main.panel.addToStatusArea(this.uuid, this.view, 0, 'right');
        }
        if (this._data)
            this.view.update(this._data);
    }

    _offline(text) {
        this._data = null;
        this.view?.setOffline(text);
    }

    // ---------- backend process ----------
    _start() {
        try {
            GLib.mkdir_with_parents(GLib.path_get_dirname(LOG), 0o755);
            if (!GLib.file_test(BACKEND, GLib.FileTest.EXISTS))
                throw new Error(`${BACKEND} not found. Run install.sh from the Claude Status project.`);
            const launcher = new Gio.SubprocessLauncher({
                flags: Gio.SubprocessFlags.STDIN_PIPE | Gio.SubprocessFlags.STDOUT_PIPE,
            });
            launcher.set_cwd(APP_DIR);
            launcher.set_stderr_file_path(LOG);
            const python = GLib.find_program_in_path('python3') || '/usr/bin/python3';
            this._proc = launcher.spawnv([python, BACKEND]);
        } catch (e) {
            this._offline(`Could not start the backend: ${e.message}`);
            return;
        }
        this._cancel = new Gio.Cancellable();
        this._stdin = this._proc.get_stdin_pipe();
        this._stdout = new Gio.DataInputStream({base_stream: this._proc.get_stdout_pipe(), close_base_stream: true});
        this._readLine(this._stdout, this._cancel);
        const proc = this._proc;
        proc.wait_async(null, () => this._onExit(proc));
    }

    _readLine(stream, cancel) {
        stream.read_line_async(GLib.PRIORITY_DEFAULT, cancel, (s, res) => {
            let line;
            try {
                [line] = s.read_line_finish_utf8(res);
            } catch {
                return;
            }
            if (line === null)
                return;
            try {
                const data = JSON.parse(line);
                this._restarts = 0;
                this._data = data;
                this._setView(data.conf?.mode === 'floating' ? 'floating' : 'panel');
                this.view?.update(data);
                for (const st of data.flash || [])
                    this.flash(st);
                this._debugShot();
            } catch (e) {
                console.error(`claude-status: bad line from backend: ${e.message}`);
            }
            this._readLine(stream, cancel);
        });
    }

    _onExit(proc) {
        if (proc !== this._proc || this._stopping)
            return;
        this._stop();
        if (this._restarts >= MAX_RESTARTS) {
            this._offline(`The backend keeps stopping. See ${LOG}`);
            return;
        }
        this._restarts++;
        this._offline(`The backend stopped, restarting (${this._restarts} of ${MAX_RESTARTS})…`);
        this._retryId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 3, () => {
            this._retryId = 0;
            this._start();
            return GLib.SOURCE_REMOVE;
        });
    }

    _stop() {
        this._cancel?.cancel();
        this._cancel = null;
        try {
            this._stdin?.close(null); // the backend exits on stdin EOF
        } catch {}
        this._stdin = null;
        this._stdout = null;
        const proc = this._proc;
        this._proc = null;
        if (proc) {
            GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 2, () => {
                if (!proc.get_if_exited() && !proc.get_if_signaled())
                    proc.force_exit();
                return GLib.SOURCE_REMOVE;
            });
        }
    }

    send(obj) {
        if (!this._stdin)
            return;
        try {
            this._stdin.write_all(new TextEncoder().encode(`${JSON.stringify(obj)}\n`), null);
        } catch (e) {
            console.error(`claude-status: write to backend failed: ${e.message}`);
        }
    }

    // Test aid for development: CLAUDE_STATUS_SHOT=/path.png on a nested gnome-shell opens
    // the view once and saves a screenshot (see CONTRIBUTING.md).
    _debugShot() {
        const path = GLib.getenv('CLAUDE_STATUS_SHOT');
        if (!path || this._shotDone)
            return;
        this._shotDone = true;
        if (this.view?.mode === 'panel')
            this.view.menu.open();
        GLib.timeout_add(GLib.PRIORITY_DEFAULT, 900, () => {
            import('gi://Shell').then(({default: Shell}) => {
                const stream = Gio.File.new_for_path(path).replace(null, false, Gio.FileCreateFlags.NONE, null);
                new Shell.Screenshot().screenshot(false, stream)
                    .then(() => stream.close(null))
                    .catch(e => console.error(`claude-status: screenshot failed: ${e.message}`));
            });
            return GLib.SOURCE_REMOVE;
        });
    }

    // ---------- edge glow ----------
    flash(state, force = false) {
        const cfg = GLOW[state];
        if (!cfg || (!force && !this.conf('glow')))
            return;
        const [[r, g, b], pulses, depth] = cfg;
        const solid = `rgba(${r},${g},${b},0.85)`;
        const clear = `rgba(${r},${g},${b},0)`;
        for (const m of Main.layoutManager.monitors) {
            const strips = [
                [m.x, m.y, m.width, depth, 'vertical', solid, clear],
                [m.x, m.y + m.height - depth, m.width, depth, 'vertical', clear, solid],
                [m.x, m.y, depth, m.height, 'horizontal', solid, clear],
                [m.x + m.width - depth, m.y, depth, m.height, 'horizontal', clear, solid],
            ];
            for (const [x, y, w, h, dir, start, end] of strips) {
                const strip = new St.Widget({
                    reactive: false, x, y, width: w, height: h, opacity: 0,
                    style: `background-gradient-direction: ${dir}; background-gradient-start: ${start}; background-gradient-end: ${end};`,
                });
                Main.layoutManager.uiGroup.add_child(strip);
                this._glows.push(strip);
                this._pulse(strip, pulses);
            }
        }
    }

    _pulse(strip, left) {
        if (left <= 0) {
            this._glows = this._glows.filter(g => g !== strip);
            strip.destroy();
            return;
        }
        strip.ease({
            opacity: 255, duration: 420, mode: Clutter.AnimationMode.EASE_OUT_QUAD,
            onComplete: () => strip.ease({
                opacity: 0, duration: 520, mode: Clutter.AnimationMode.EASE_IN_QUAD,
                onComplete: () => this._pulse(strip, left - 1),
            }),
        });
    }
}
