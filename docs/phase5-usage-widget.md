# Build plan: Hambe usage widget (Phase 5)

An always-on GNOME top-bar widget showing how much of each AI subscription's **5-hour** and **weekly**
limit is used, for **Claude** (Claude Pro), **Gemini** (agy's Gemini pool) and **agy** (agy's
Claude/GPT pool). It must work whether or not Hambe is running, and start at login.

Target machine: Ubuntu 24.04, **GNOME Shell 46 on X11**, Python 3.12 (stdlib only), systemd user services.

## Ground rules for the builder
- Work in the Hambe repo. Write code only under `usage/` and `extensions/hambe-usage@local/`, plus
  `tests/test_usage_widget.py`. Don't touch `bin/`, `config/`, `hooks/`, `delegate/` (they're protected anyway).
- Python: **stdlib only**. Extension: GJS, GNOME 46 ESM style.
- No network calls of your own. The only external command the collector runs is `agy usage` (it reads
  quota; it uses no model tokens).
- **Never print, log or store tokens or credentials.** Read only the fields named below.
- Write `usage.json` atomically (write a temp file, then `os.replace`).
- Tests must not run `agy`. Use the fixtures given below.

---

## Module 1: collector daemon (`usage/usaged.py`)

Every 60 s it writes `~/.local/state/hambe/usage.json` (create the folder if needed).
CLI: `python3 usage/usaged.py` (loop) · `--once` (one pass, then exit) · `--stdout` (print the JSON instead of writing it).

### 1a. agy and Gemini: parse `agy usage`
Run `agy usage` (timeout 30 s). Its real output is tab-separated, one row per pool and window
(`Remaining` is the **percentage left**; the reset time may be empty):
```
Gemini Models	Weekly Limit Remaining	100%	2026-12-21T02:34:39Z
Gemini Models	Five Hour Limit Remaining	100%	2026-12-16T07:39:28Z
Claude and GPT models	Weekly Limit Remaining	100%	
Claude and GPT models	Five Hour Limit Remaining	100%	
```
Map them like this: `Gemini Models` → provider `gemini`, `Claude and GPT models` → provider `agy`;
`Five Hour` → window `5h`, `Weekly` → window `week`. `used = 1 - remaining/100`. `source = "official"`.
If the command fails, or a row is missing, set that entry to `null` and record the reason in `errors`.

### 1b. Claude Pro: estimate from local logs
Claude Pro has no command that prints its limits, so **estimate** them:
- Sum tokens over the rolling **last 5 hours** and **last 7 days** from two sources:
  1. Claude Code session logs `~/.claude/projects/*/*.jsonl`: lines where `type == "assistant"` and
     `message.model` **starts with `claude-`**. (These logs also contain Hambe sessions with model
     `qwen4-35b-a3b-colibri`, which must be excluded.) Use the ISO `timestamp` field. Tokens =
     `input_tokens + output_tokens + cache_creation_input_tokens` from `message.usage`. Ignore
     `cache_read_input_tokens`, which mostly doesn't count against limits.
  2. Hambe's own log `~/.local/state/hambe/usage.db` (SQLite, table `calls`): rows with
     `provider = 'claude'`, using columns `ts` (unix seconds), `tokens_in`, `tokens_out`, `tokens_cache_write`.
     (Hambe's headless calls aren't in the JSONL logs.)
- Divide by limits from `usage/limits.json` (create it with these placeholder values and a `_doc` note
  that the user should tune them): `{"claude": {"5h_tokens": 4000000, "week_tokens": 40000000}}`.
- `source = "estimate"`. Reset time: 5 h after the oldest counted entry in the 5-hour window (`null` if empty).
- Read the JSONL files line by line, skip broken lines, and skip files not modified in the last 7 days.

### 1c. Output schema (`usage.json`)
```json
{
  "updated": "2026-12-16T12:00:00+08:00",
  "providers": {
    "claude": {"5h": {"used": 0.42, "resets": "2026-12-16T15:10:00+08:00", "source": "estimate"},
               "week": {"used": 0.18, "resets": null, "source": "estimate"}},
    "gemini": {"5h": {...}, "week": {...}},
    "agy":    {"5h": {...}, "week": {...}}
  },
  "errors": []
}
```
`used` is clamped to 0–1, and times are ISO 8601.

---

## Module 2: start at login (`usage/hambe-usaged.service` + `usage/install.sh`)
- A systemd **user** unit: `ExecStart=/usr/bin/python3 %h/hambe/usage/usaged.py`,
  `Restart=on-failure`, `RestartSec=30`, `WantedBy=default.target`.
- `usage/install.sh` (run by the user, not by the builder):
  copy the unit to `~/.config/systemd/user/`, `systemctl --user daemon-reload`,
  `systemctl --user enable --now hambe-usaged`; copy the extension folder to
  `~/.local/share/gnome-shell/extensions/`, then `gnome-extensions enable hambe-usage@local`.
  It prints that on X11 GNOME Shell must be reloaded once (Alt+F2, `r`, Enter) to load the extension.
- `usage/uninstall.sh` reverses it.

---

## Module 3: GNOME Shell 46 extension (`extensions/hambe-usage@local/`)
Files: `metadata.json` (`"shell-version": ["46"]`, uuid `hambe-usage@local`), `extension.js`, `stylesheet.css`.
- ESM style: `import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';`
  with a `PanelMenu.Button` added to the top bar in `enable()` and destroyed in `disable()`.
- Every 30 s (`GLib.timeout_add_seconds`, removed in `disable()`), read `usage.json` with `Gio`.
  **Never block the shell**: use async file reads, and catch every error.
- **Top-bar label:** the highest `used` across all bars, e.g. `◔ C 68%`, coloured green under 75%,
  amber from 75% and red from 90%. Shows `◔ –` if the file is missing or older than 5 minutes.
- **Dropdown:** for each provider (Claude, Gemini, agy), two rows (`5h`, `wk`), each with a horizontal bar
  (`St.Widget` whose width is proportional to `used`), the percentage, and "resets HH:MM" when known.
  Estimated values get an `est.` tag. A footer shows "updated HH:MM:SS" and any errors.

---

## Module 4: tests (`tests/test_usage_widget.py`, unittest)
- The `agy usage` parser on the fixture above (all four rows), plus a fixture where the command fails.
- The Claude estimator on a temp folder with fake JSONL (claude and qwen lines, one broken line, one
  old line) and a temp `usage.db`: check the 5-hour and 7-day sums and that qwen and old lines are excluded.
- `--once --stdout` output validates against the schema in 1c.
- The extension: `metadata.json` parses, and `extension.js` contains `enable` and `disable`.

## Done when
1. `python3 -m unittest tests/test_usage_widget.py` passes, and the earlier tests still pass.
2. `python3 usage/usaged.py --once --stdout` prints valid JSON with real agy numbers. (Hambe's guard
   blocks typing `agy` in Bash, but running this script is fine: `agy usage` reads quota and uses no tokens.)
3. After `usage/install.sh` and a shell reload, the top bar shows the widget, and it survives a reboot.
