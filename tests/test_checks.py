"""Real checks: sandboxed install scripts and a headless GNOME Shell. Uses tiny good/broken examples."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HAMBE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HAMBE / "checks"))
sys.path.insert(0, str(HAMBE / "delegate"))

import checks_auto  # noqa: E402
import script_check  # noqa: E402

GOOD_INSTALL = f'''#!/bin/bash
set -e
mkdir -p ~/.local/share/demo && echo hi > ~/.local/share/demo/x
cur=$(gsettings get org.gnome.shell enabled-extensions)
new=$(python3 {HAMBE}/usage/gsettings_list.py add "$cur" demo@local)
gsettings set org.gnome.shell enabled-extensions "$new"
systemctl --user enable --now demo
'''
GOOD_UNINSTALL = f'''#!/bin/bash
set -e
cur=$(gsettings get org.gnome.shell enabled-extensions)
gsettings set org.gnome.shell enabled-extensions "$(python3 {HAMBE}/usage/gsettings_list.py remove "$cur" demo@local)"
'''
BAD_INSTALL = '''#!/bin/bash
cur=$(gsettings get org.gnome.shell enabled-extensions)
inner="${cur#@as \\[}"; inner="${inner%\\]}"; inner=$(echo "$inner" | tr -d "'")
gsettings set org.gnome.shell enabled-extensions "['$inner', 'demo@local']"
echo oops > /etc/demo.conf
'''


def write(d, name, text):
    p = Path(d) / name
    p.write_text(text)
    p.chmod(0o755)
    return p


@unittest.skipUnless(shutil.which("bwrap"), "bubblewrap not installed")
class TestScriptCheck(unittest.TestCase):
    def test_good_install_then_uninstall_passes(self):
        d = tempfile.mkdtemp()
        r = script_check.run([write(d, "install.sh", GOOD_INSTALL), write(d, "uninstall.sh", GOOD_UNINSTALL)])
        self.assertTrue(r["ok"], json.dumps(r, indent=1)[:2000])
        normal = r["scenarios"][0]
        self.assertTrue(any("systemctl --user enable --now demo" in c for c in normal["calls"]))
        self.assertIn(".local/share/demo/x", normal["files_in_home"])

    def test_bad_install_caught(self):
        d = tempfile.mkdtemp()
        r = script_check.run([write(d, "install.sh", BAD_INSTALL)])
        self.assertFalse(r["ok"])
        probs = " ".join(r["scenarios"][0]["problems"])
        self.assertIn("dropped", probs)                       # mangled list disables an extension
        self.assertIn("outside $HOME", probs)                 # write to /etc blocked and reported
        self.assertFalse(Path("/etc/demo.conf").exists())

    def test_real_home_untouched(self):
        d = tempfile.mkdtemp()
        script_check.run([write(d, "install.sh", GOOD_INSTALL)])
        self.assertFalse((Path.home() / ".local/share/demo/x").exists())


GOOD_EXT = """import St from 'gi://St';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
export default class Demo extends Extension {
    enable() { this._b = new PanelMenu.Button(0.0, 'demo', false); this._b.add_child(new St.Label({text: 'd'}));
               Main.panel.addToStatusArea(this.uuid, this._b); }
    disable() { this._b?.destroy(); this._b = null; }
}
"""
BROKEN_EXT = GOOD_EXT.replace("this._b.add_child(", "this._b.menu.add_child(")


def make_ext(js):
    d = Path(tempfile.mkdtemp()) / "demo@hambe.test"
    d.mkdir()
    (d / "metadata.json").write_text(json.dumps({"uuid": "demo@hambe.test", "name": "demo", "description": "d",
                                                 "shell-version": ["46"]}))
    (d / "extension.js").write_text(js)
    return d


@unittest.skipUnless(shutil.which("gnome-shell") and shutil.which("dbus-run-session"), "gnome-shell not available")
class TestGnomeCheck(unittest.TestCase):
    def run_check(self, js):
        p = subprocess.run([sys.executable, str(HAMBE / "checks" / "gnome_check.py"), str(make_ext(js)),
                            "--seconds", "2", "--json"], capture_output=True, text=True, timeout=150)
        return p.returncode, json.loads(p.stdout)

    def test_good_extension_active(self):
        rc, r = self.run_check(GOOD_EXT)
        self.assertEqual((rc, r["state"]), (0, "ACTIVE"), r)

    def test_broken_extension_caught(self):
        rc, r = self.run_check(BROKEN_EXT)
        self.assertEqual(rc, 1)
        self.assertEqual(r["state"], "ERROR")
        self.assertIn("add_child is not a function", r["error"])


class TestRequired(unittest.TestCase):
    def test_detection(self):
        d = Path(tempfile.mkdtemp())
        ext = make_ext(GOOD_EXT)
        shutil.copytree(ext, d / "ext" / ext.name)
        (d / "svc").mkdir()
        write(d / "svc", "install.sh", "true")
        write(d / "svc", "uninstall.sh", "true")
        (d / "svc" / "a.service").write_text("")
        (d / "svc" / "logic.py").write_text("")
        self.assertEqual([k for k, *_ in checks_auto.required(d, "ext/")], ["gnome_extension"])
        req = checks_auto.required(d, "svc/a.service")
        self.assertEqual(req[0][0], "script")
        self.assertTrue(req[0][2][0].endswith("uninstall.sh"))
        self.assertEqual(checks_auto.required(d, "svc/logic.py"), [])


if __name__ == "__main__":
    unittest.main()
