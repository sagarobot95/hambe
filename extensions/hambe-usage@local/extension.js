import { Extension } from 'resource:///org/gnome/shell/extensions/extension.js';
import St from 'gi://St';
import Clutter from 'gi://Clutter';
import GLib from 'gi://GLib';
import Gio from 'gi://Gio';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

const USAGE_JSON = GLib.build_filenamev([
    GLib.get_home_dir(), '.local', 'state', 'hambe', 'usage.json',
]);
const POLL_SECONDS = 30;
const STALE_SECONDS = 300; // 5 minutes

const PROVIDER_LABELS = {
    claude: 'Claude',
    gemini: 'Gemini',
    agy: 'agy',
};

export default class HambeUsageExtension extends Extension {
    enable() {
        this._enabled = true;
        this._button = new PanelMenu.Button(0.0, 'Hambe Usage', false);
        this._label = new St.Label({
            text: '◔ –',
            y_align: Clutter.ActorAlign.CENTER,
        });
        this._button.add_child(this._label);
        Main.panel.addToStatusArea('hambe-usage', this._button);

        this._buildMenu();
        this._refresh();
        this._timeoutId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, POLL_SECONDS, () => {
            this._refresh();
            return GLib.SOURCE_CONTINUE;
        });
    }

    disable() {
        // Guard against a file read still in progress touching destroyed actors.
        this._enabled = false;
        if (this._timeoutId) {
            GLib.source_remove(this._timeoutId);
            this._timeoutId = null;
        }
        if (this._button) {
            this._button.destroy();
            this._button = null;
        }
        this._label = null;
        this._footerItem = null;
        this._menuItems = null;
    }

    _buildMenu() {
        const menu = this._button.menu;
        // Remove any default items
        for (let i = menu.length - 1; i >= 0; i--)
            menu.remove_menu_item(menu.get_menu_item_at_index(i));

        this._menuItems = {};
        for (const [key, label] of Object.entries(PROVIDER_LABELS)) {
            const item = new PopupMenu.PopupMenuItem(label);
            item.actor.set_name(`hambe-usage-${key}`);
            menu.addMenuItem(item);
            this._menuItems[key] = item;
        }

        this._footerItem = new PopupMenu.PopupMenuItem('loading…');
        this._footerItem.actor.set_name('hambe-usage-footer');
        menu.addMenuItem(this._footerItem);
    }

    _refresh() {
        const file = Gio.File.new_for_path(USAGE_JSON);
        file.load_contents_async(null, (source, result) => {
            // If the extension was disabled while the read was in flight,
            // the actors are destroyed — don't touch them.
            if (!this._enabled)
                return;
            try {
                const [ok, contents] = source.load_contents_finish(result);
                if (!ok) {
                    this._showStale();
                    return;
                }
                const text = new TextDecoder().decode(contents);
                const data = JSON.parse(text);
                this._updateUI(data);
            } catch (e) {
                this._showStale();
            }
        });
    }

    _showStale() {
        if (!this._enabled || !this._label)
            return;
        this._label.set_text('◔ –');
        this._label.set_style_class_name('hambe-stale');
        if (this._footerItem)
            this._footerItem.label.set_text('usage.json missing or unreadable');
    }

    _updateUI(data) {
        if (!this._enabled || !this._label)
            return;
        const now = Date.now() / 1000;
        const updated = data.updated ? new Date(data.updated).getTime() / 1000 : 0;
        if (now - updated > STALE_SECONDS) {
            this._showStale();
            return;
        }

        // Find the highest used across all bars
        let maxUsed = 0;
        let maxProvider = '';
        for (const [prov, bars] of Object.entries(data.providers || {})) {
            for (const win of ['5h', 'week']) {
                const bar = bars[win];
                if (bar && typeof bar.used === 'number' && bar.used > maxUsed) {
                    maxUsed = bar.used;
                    maxProvider = prov;
                }
            }
        }

        const pct = Math.round(maxUsed * 100);
        const letter = maxProvider ? maxProvider[0].toUpperCase() : '?';
        this._label.set_text(`◔ ${letter} ${pct}%`);

        // Colour: green < 75%, amber 75-89%, red >= 90%
        let cls = 'hambe-green';
        if (maxUsed >= 0.90) cls = 'hambe-red';
        else if (maxUsed >= 0.75) cls = 'hambe-amber';
        this._label.set_style_class_name(cls);

        // Update dropdown rows
        for (const [prov, item] of Object.entries(this._menuItems)) {
            const bars = data.providers[prov] || {};
            this._updateProviderRow(item, prov, bars);
        }

        // Footer
        const updatedStr = data.updated
            ? new Date(data.updated).toLocaleTimeString()
            : 'unknown';
        let footerText = `updated ${updatedStr}`;
        if (data.errors && data.errors.length > 0) {
            // Show the first 3 actual error messages, shortened.
            const shown = data.errors.slice(0, 3)
                .map(e => e.length > 40 ? `${e.slice(0, 40)}…` : e)
                .join('; ');
            footerText += ` — ${data.errors.length} error(s): ${shown}`;
        }
        this._footerItem.label.set_text(footerText);
    }

    _updateProviderRow(item, prov, bars) {
        // Remove old children
        item.actor.remove_all_children();

        const hbox = new St.BoxLayout({
            vertical: false,
            style_class: 'hambe-bar-row',
            y_align: Clutter.ActorAlign.CENTER,
        });
        hbox.add_child(new St.Label({
            text: `${PROVIDER_LABELS[prov]}  `,
            style_class: 'hambe-bar-window',
            y_align: Clutter.ActorAlign.CENTER,
        }));

        for (const win of ['5h', 'week']) {
            hbox.add_child(this._buildBarRow(bars[win], win === '5h' ? '5h' : 'wk'));
        }

        item.actor.add_child(hbox);
    }

    _buildBarRow(bar, windowLabel) {
        const BAR_WIDTH = 120;
        const BAR_HEIGHT = 8;

        const row = new St.BoxLayout({
            vertical: false,
            style_class: 'hambe-bar-row',
            y_align: Clutter.ActorAlign.CENTER,
        });

        // Window label (e.g. "5h", "wk")
        row.add_child(new St.Label({
            text: windowLabel,
            style_class: 'hambe-bar-window',
            y_align: Clutter.ActorAlign.CENTER,
        }));

        // Missing bar
        if (!bar) {
            row.add_child(new St.Label({
                text: '–',
                style_class: 'hambe-bar-text',
                y_align: Clutter.ActorAlign.CENTER,
            }));
            return row;
        }

        const used = Math.min(1, Math.max(0, Number(bar.used) || 0));
        const pct = Math.round(used * 100);

        // Track
        const track = new St.Widget({
            style_class: 'hambe-bar-track',
            layout_manager: new Clutter.BinLayout(),
            y_align: Clutter.ActorAlign.CENTER,
        });
        track.set_size(BAR_WIDTH, BAR_HEIGHT);

        // Fill: green below 75%, amber from 75%, red from 90%
        let fillClass = 'hambe-bar-fill-green';
        if (used >= 0.90)
            fillClass = 'hambe-bar-fill-red';
        else if (used >= 0.75)
            fillClass = 'hambe-bar-fill-amber';

        const fill = new St.Widget({
            style_class: fillClass,
            x_align: Clutter.ActorAlign.START,
        });
        fill.set_size(Math.round(used * BAR_WIDTH), BAR_HEIGHT);
        track.add_child(fill);

        row.add_child(track);

        // Percentage, "est." and "resets HH:MM"
        let text = `${pct}%`;
        if (bar.source === 'estimate')
            text += ' est.';
        if (bar.resets) {
            const d = new Date(bar.resets);
            if (!isNaN(d.getTime())) {
                const hh = String(d.getHours()).padStart(2, '0');
                const mm = String(d.getMinutes()).padStart(2, '0');
                text += ` resets ${hh}:${mm}`;
            }
        }
        row.add_child(new St.Label({
            text,
            style_class: 'hambe-bar-text',
            y_align: Clutter.ActorAlign.CENTER,
        }));

        return row;
    }
}