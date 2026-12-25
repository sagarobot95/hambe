# Hambe — a local-first multi-agent assistant

> **Status:** built and in use; see the phase table in §6. The orchestrator is Pi since 2026-12-25 (§3.1).
> **Root:** `~/hambe/`. Move this folder wherever you like. Paths below are relative to it unless absolute.

Hambe is the one assistant I talk to when I want to decide on or build anything. It runs locally on
this laptop and handles orchestration itself. It hands work to cloud agents (Claude, Antigravity `agy`,
Gemini) only when that's allowed and worth it, picking the cheapest and fastest one that can do the job.

---

## 1. Goals

1. **One entry point.** I talk to Hambe. It plans, decides who does what, builds, and reports back.
2. **Confidential by default.** The orchestrator and the router run locally. Confidential material
   never leaves the machine, and code enforces that, not the model's judgement.
3. **Token-efficient delegation.** A local decision model (Laya) classifies each subtask, and a
   policy picks the cheapest and fastest capable model.
4. **Gemini for web searches.**
5. **Always-visible usage.** A desktop widget, independent of the app and running from login, shows
   the 5-hour and weekly limit bars for Claude, Gemini and agy.

## 0. Phase 0 findings (2026-12-16). These override anything below that disagrees.

1. **Gemini CLI is dead for personal accounts.** `gemini -p` fails with *"This client is no longer
   supported for Gemini Code Assist for individuals… migrate to Antigravity"*. **Gemini is reached
   through `agy`**, which offers `gemini-4-{neon,carbon,hydrogen}-{low,medium,high,xhigh}` and
   `gemini-pro-orchestrator*`, plus `claude-{opus,sonnet}-5-5-{low,medium,high}` (`agy models`).
2. **Web search through agy + Gemini works.** `agy --model gemini-4-neon-low --mode plan
   --output-format json -p="<query>"` returned a sourced answer in 11.7 s using ~13k tokens.
   `--mode plan` keeps it read-only.
3. **Headless output:**
   - `claude -p --model haiku --output-format json --strict-mcp-config --mcp-config '{"mcpServers":{}}' -- "<prompt>"`
     → `result`, `usage{input_tokens, output_tokens, cache_*}`, `modelUsage`, `duration_ms`, `ttft_ms`,
     `total_cost_usd` (notional, `costBasis: list`). The prompt must come after `--`, because `--mcp-config` takes several values.
     A minimal call still writes ~16k cache tokens (Claude Code's system prompt).
   - `agy --output-format json -p="<prompt>"` (note the `=`) → `status`, `response`, `duration_seconds`,
     `usage{input_tokens, output_tokens, thinking_tokens, cache_read_tokens, total_tokens}`. A minimal call is ~9.5k input tokens.
4. **Quota sources:** `agy usage` prints 5-hour and weekly "remaining %" plus reset times for two pools:
   *Gemini Models* and *Claude and GPT models*. Claude Code has no non-interactive usage command
   (`/usage` is interactive only); still open.
5. **Laya can't be trusted for confidentiality.** Given *"Refactor our client's billing module; here is
   the code with the DB password hunter2"*, it answered `confidential` = **0.19**, confidence 0.30.
   → **Confidentiality is decided by deterministic rules, not Laya** (see §3.3). Laya stays for
   complexity and task type, where its answers looked sensible (e.g. complexity "moderate" at 0.91 for a simple lookup).
6. **Laya runtime:** the installed `laya` package (`Agent(device="cpu")`) loads a *vega* engine. It took
   **163 s to load** on the CPU, then 0.3–5 s per decision. It has to stay loaded in a long-running process
   (the delegate server), or be swapped for colibri's C engine (`coli serve --model <laya checkpoint>`,
   official ModernBERT checkpoint). Benchmark both in Phase 3.

## 1a. Hard rule: zero API cost

Hambe must never incur pay-per-use API charges. Every model call is either **local** (colibri, Laya)
or uses a **flat-rate subscription login** (Claude Pro OAuth, Gemini CLI Google login, agy Google login).
When a subscription limit is reached, the call **fails or falls back to local**. It never switches to paid billing.

Checked on 2026-12-16:
| Component | How it's paid | Checked |
|---|---|---|
| colibri + Qwen4, Laya | Local, free | Laya core makes no network calls (only its optional agno/crewai integrations take API keys; not used) |
| `claude` | Claude **Pro** subscription, OAuth (`billingType=stripe_subscription`) | No API key, no `apiKeyHelper`, **extra usage disabled** |
| `agy` (Gemini + Claude pools) | Google account quota (`agy usage`: 5-hour + weekly limits) | No API key found; no `GEMINI_API_KEY` / `GOOGLE_API_KEY` / Vertex variables |
| ~~`gemini`~~ | Not used: retired for personal accounts (§0) | — |
| colibri web search | DuckDuckGo HTML, no key | — |

Enforced in code (part of Phase 1–2, not optional):
1. **`bin/hambe-doctor`** runs before every launch and **refuses to start** if any of these hold:
   - any of `ANTHROPIC_API_KEY`, `CLAUDE_CODE_USE_BEDROCK`, `CLAUDE_CODE_USE_VERTEX`, `GEMINI_API_KEY`, `GOOGLE_API_KEY`,
     `GOOGLE_GENAI_USE_VERTEXAI`, `GOOGLE_CLOUD_PROJECT`, `OPENAI_API_KEY` is set
   - Claude Code has `primaryApiKey`/`apiKeyHelper`, or `oauthAccount.hasExtraUsageEnabled` is true
   - Gemini's auth type isn't `oauth-personal`
2. **Runners scrub the environment.** Each delegate starts with an allowlisted environment (`HOME`, `PATH`,
   `LANG`, …), never inherited API key variables, and with `ANTHROPIC_BASE_URL` removed for real Claude.
3. **Only Hambe's MCP servers load.** The orchestrator and every `claude -p` run with
   `--strict-mcp-config --mcp-config config/mcp.json`. That keeps metered connectors from the claude.ai
   account (e.g. Firecrawl credits) and the opencode-subagent plugin out of Hambe.
4. **Limit hit = stop.** A quota error from a provider marks it exhausted until its reset time. The router
   falls back to local Qwen4; it never retries on another billing path.
5. Note: `claude -p --output-format json` reports `total_cost_usd` even on a subscription. That's a
   notional figure, not a charge. Log it as `notional_cost`.

Account-side settings to keep off (no code can check these): Claude **extra usage**, any paid
**top-up or credits** on the Google/Antigravity account, and billing on any Google Cloud project used with Gemini.

## 2. Machine

| | |
|---|---|
| OS | Ubuntu 24.04, GNOME Shell 46, **X11** |
| GPU | RTX 5070 Ti Laptop, **12 GB VRAM** (Blackwell, CUDA) |
| RAM / disk | 30 GB / NVMe, ~690 GB free |
| Installed | `colibri` (`~/colibri`), Qwen4 (`~/colibri-models/qwen4-35b-iq3`), `claude`, `agy`, `gemini`, Laya (`~/ai/laya/.venv`) |

## 3. Architecture

```
                 ┌──────────────────────────────────────────────┐
  me  ─────────▶ │  Hambe orchestrator                          │
                 │  Claude Code, model = Qwen4-35B-A3B          │
                 │  served by colibri at 127.0.0.1:8000         │
                 │  rules: hambe/CLAUDE.md                      │
                 └───────────────┬──────────────────────────────┘
                                 │ MCP (stdio)
                 ┌───────────────▼──────────────────────────────┐
                 │  hambe-delegate  (MCP server, Python)        │
                 │   route_task ──▶ Laya (local, CPU)           │
                 │        │         + model table + policy      │
                 │        ▼                                     │
                 │   confidential? ── yes ─▶ LOCAL ONLY         │
                 │        │ no                                  │
                 │   run_claude  → claude -p   (headless)       │
                 │   run_agy     → agy -p      (headless)       │
                 │   run_gemini  → gemini -p   (headless)       │
                 │   web_search  → gemini -p (Google Search)    │
                 │   every call ─▶ usage log (SQLite)           │
                 └──────────────────────────────────────────────┘

  separate, always running from login:
   hambe-usaged (systemd --user)  ─▶  ~/.local/state/hambe/usage.json  ─▶  GNOME top-bar widget
```

### 3.1 Orchestrator: Pi on colibri (since 2026-12-25)
`hambe` starts **Pi** (pi.dev, MIT, pinned to 1.11.0) in Docker, on the local Qwen4. `hambe --claude` starts the
previous orchestrator (§3.1b) with the same rules. Where this file says Claude Code's `Bash`/`Edit`/`Write`, Pi has
`bash`/`edit`/`write`.

| Piece | Job |
|---|---|
| `bin/hambe` | doctor, colibri, flags; then `pi/start` (or Claude Code with `--claude`) |
| `pi/start` | writes Pi's settings, starts the bridge, runs the container, cleans up |
| `pi/Dockerfile` | image `hambe-pi:1.11.0`: Ubuntu 24.04, Pi, Python, Node, gcc, git. Built on first start |
| `pi/hambe.ts` | the Pi extension: passes on what you type, checks every bash/edit/write, asks for approval, `AskUserQuestion`, Hambe's tools |
| `pi/bridge.py` | on the laptop: runs the unchanged `hooks/*.py` and `delegate/server.py` for the extension |
| `pi/RULES.md` | added to `CLAUDE.md` in the system prompt: what is different on Pi |

- **What the container sees:** the project (its whole git repository), `../.hambe-worktrees`, `~/.gitconfig`
  (read-only). Not the rest of the home folder, no logins, no `claude`/`agy`, no Hambe state. No system rights; 8 GB
  memory (`HAMBE_PI_MEMORY`). It has its own network (pip and git work) plus a relay to colibri. Never `--network host`:
  that also shares the desktop's display, which programs with your user ID may control.
- **Grants can't be faked:** the bridge accepts one connection, Pi's own at start, then removes the socket. If the
  bridge fails, everything is refused.
- **Only the local model:** Pi's own cloud logins are not kept, and another model is switched back. `/bug` uploads go
  nowhere. Extensions, skills and settings found in a project are not loaded.
- **Approvals:** Pi has none, so the extension asks (yes / all until I quit / no); plain look-only commands run
  without asking. `--yolo` skips the questions, not the guard. With `-p` anything that needs approval is refused.
- **Laya chooses:** `route_task` (new; `CLAUDE.md` always asked for it) returns who does a subtask. Rules first (no
  `/delulu` or anything private -> local), then Laya: light -> local, else the fastest model of that tier with quota.
- **Limit:** builds that need the laptop's own tools (ROS, CUDA) don't work in the container. Use `hambe --claude`, or
  an image built on `hambe-pi:1.11.0` through `HAMBE_PI_IMAGE`.
- **Conversations:** `~/.local/share/hambe-pi/sessions` (`hambe -c` continues the last one in that folder).
- **Tests:** `python3 tests/pi_e2e.py` (Docker, about 10 s): real launcher, container and rules against a stand-in model
  that tries to break them. Upgrading Pi: change `PI_VERSION` in `pi/start`, run it, then use it.

### 3.1a The Hambe app (`hambe --app`, or "Hambe" in the apps menu)
**pi-gui** 1.0.1 (github.com/minghinmatthewlam/pi-gui, MIT, by an independent developer, not the makers of Pi) with
Hambe's extension: projects (folders), threads side by side, git worktrees, changes, terminal. It brings its own Pi 0.87.1.

```
hambe --app ~/some/project     add a project and open the app; afterwards the menu icon or `hambe --app` is enough
```
The projects are listed in `~/.local/share/hambe-app/projects` (delete a line to remove one). "Open folder" in the app only sees
those. Closing the window stops Hambe and any running work; the threads are kept (`~/.local/share/hambe-app`).

| Piece | Job |
|---|---|
| `pi/app/start` | starts the two containers, the bridge and the window; cleans up |
| `pi/app/Dockerfile` | image `hambe-app:1.0.1-<hash>`: pi-gui by checksum, with a few small patches (below), a private screen (Xvnc) and noVNC |
| `pi/app/inside.sh`, `web/`, `relay.py` | the private screen, shown in a Chrome window over 127.0.0.1:8791 with a new password every start |
| `pi/app/worker.py` | git and the terminal of the app, run in the work container |
| `pi/app/install-icon`, `from-menu` | the apps-menu icon (files in `~/.local/share` only) |

- **Two containers.** The *app* container has no network at all, so nothing set in its screens can reach a cloud model; it reaches
  colibri and the bridge through sockets. Agents' commands, git and the terminal run in the *work* container, which has the
  projects and the internet but not the app, its screen or the bridge. So no agent can click or type in the app.
- **Each thread has its own `/delulu`**, session and `hambe-delegate`; a thread's question only covers that thread.
- **Threads messaging threads:** pi-gui delivers such a message as if you had typed it. The extension therefore blocks `/` commands in
  those tools and in scheduled tasks.
- **Chats and Projects:** two tabs. Projects are for work on files, with all the rules above. Chats are for the web and planning: `web_search` works there
  without `/delulu` (the user asked for that on 2026-12-25; the secret scanner still checks every query, and searches use the Gemini quota), Claude still needs
  `/delulu`, and there are no files, commands, builds or other threads. A chat is a thread in the empty folder `~/.local/share/hambe-app/chats/Chats`;
  `pi/bridge.py` (outside the containers) and `pi/hambe.ts` enforce the limits, `pi/app/web/tabs.js` only draws the tabs.
- **Window stuck on "Starting Hambe…"** (seen once, 2026-12-25): noVNC waits for an H.264 test on the graphics card before it connects. `inside.sh` removes
  that test, and the page reloads itself if it hasn't started after 6 seconds. Likely cause, not proven.
- **The phone** (`ios/README.md`): with Tailscale set up, or `HAMBE_PHONE=1`, the app keeps a second, hidden window for the iPhone app, so the phone's open
  thread is its own. `pi/phone/gateway.js` works that window from inside the app's container and listens only on a socket; the Tailscale container
  holds that socket and nothing else of Hambe. A phone needs a key, given once for a code from `hambe --pair` (5 minutes, 5 tries); the laptop keeps
  only its hash. What you type on the phone counts as typed by you, `/delulu` included. Test: `python3 tests/phone_e2e.py`.
- **Look:** the colours of the icon (preset in the Dockerfile, `pi/app/web/hambe.css`). Your picture `~/.local/share/icons/hambe-app.png`
  is used when it exists and never goes into the repository; otherwise `pi/app/icon.svg`.
- **Patches:** a project's `.pi` folder never loads (its code would run next to Hambe's rules); a refused message no longer leaves the
  thread on "Working".
- **Switching off Hambe's extension** in the settings also cuts off the model: only the extension knows its address.
- **Limits:** one local model, one request at a time, so parallel threads take turns. No `--yolo`. Not for `~/hambe` itself.
- **Tests:** `python3 tests/app_e2e.py [folder for screenshots]` (Docker, under a minute). New pi-gui version: change the address and
  checksum in the Dockerfile; the build stops if the patches no longer fit. Then run the test.

### 3.1b Previous orchestrator: Claude Code on colibri (`hambe --claude`)
- colibri serves Qwen4-35B-A3B (IQ3_XXS) on `127.0.0.1:8000`, model ID `qwen4-35b-a3b-colibri`,
  65K context, tool calls through the Anthropic API.
- Launch it with a `hambe` shell command:
  ```bash
  cd ~/hambe && ANTHROPIC_BASE_URL=http://127.0.0.1:8000 ANTHROPIC_AUTH_TOKEN=local \
    ANTHROPIC_MODEL=qwen4-35b-a3b-colibri ANTHROPIC_SMALL_FAST_MODEL=qwen4-35b-a3b-colibri \
    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 claude
  ```
- **Caveat:** with `ANTHROPIC_BASE_URL` set, all of Claude Code's model calls go to colibri,
  including built-in subagents (`model: sonnet`). Real cloud models are reached **only** through
  `hambe-delegate`.
- `hambe/CLAUDE.md` holds Hambe's persona and rules: always call `route_task` before delegating,
  never paste confidential content into a delegate call, keep subtasks self-contained.

### 3.2 Router: Laya
- Laya (Convai, Apache-2.0) is a ModernBERT decision model. It answers typed questions
  (`choice`, `score`, `noul`) with calibrated probabilities in one pass and **never writes text**.
- It runs on the **CPU** (~1.7 GB RAM) so the 12 GB of VRAM stays free for Qwen4. (`~/ai/laya/smoke.py` uses
  `device="cuda"`; change that.)
- Two ways to run it:
  - **A:** the Python `laya.Router` inside `hambe-delegate`, from the existing venv.
  - **B:** `coli serve --model ~/Models/laya --port 8001`, serving `POST /v1/systemone` (needs the 842 MB checkpoint).
- Laya classifies the **task**. It knows nothing about the models. The questions it answers:

  | key | type | question |
  |---|---|---|
  | `confidential` | noul | Does this contain proprietary code, credentials, client or personal data? |
  | `complexity` | score | trivial / moderate / hard multi-step |
  | `kind` | choice | code, reason, lookup, review, web_search |
  | `long_context` | noul | Does it need a lot of files or a long document? |
  | `needs_tools` | noul | Does it need to edit files or run commands itself? |

### 3.3 Policy and model table
`config/models.yaml` holds what I maintain about the models:

```yaml
claude-haiku:   {cli: claude, model: haiku,  cost_in: ?, cost_out: ?, tier: 1, tools: true}
claude-sonnet:  {cli: claude, model: sonnet, cost_in: ?, cost_out: ?, tier: 2, tools: true}
claude-opus:    {cli: claude, model: opus,   cost_in: ?, cost_out: ?, tier: 3, tools: true}
agy-default:    {cli: agy,    model: ?,      effort: low, tier: 2, tools: true}
gemini-neon:    {cli: agy, model: gemini-4-neon-low,     pool: agy-gemini, tier: 1, web_search: true}
gemini-carbon:  {cli: agy, model: gemini-4-carbon-medium, pool: agy-gemini, tier: 2, web_search: true}
agy-sonnet:     {cli: agy, model: claude-sonnet-5-5-low, pool: agy-claude, tier: 2, tools: true}
local-qwen4:    {local: true, tier: 1, tools: true}
```

The policy is plain code that's easy to test:
1. **Confidentiality, decided deterministically (not by Laya, see §0.5). Cloud delegation is OFF by default.**
   A task may go to the cloud (Claude, or agy's Gemini/Claude, web search included) only if
   **(a)** delegation is granted, by either
   - **`/delulu`**: the user starts the prompt with `/delulu …` (e.g. `/delulu search the latest Gazebo release`), or
   - the current project is on `config/policy.yaml: public_projects`,

   **and (b)** a secret/PII scanner (key and token patterns, passwords, emails, private paths) finds nothing.
   Otherwise → **local-qwen4 only.** Hard stop, no override from the model.

   **How `/delulu` is enforced, so the model can't grant itself delegation:**
   - `.claude/commands/delulu.md` makes `/delulu <task>` a valid command (it tells Hambe delegation is allowed for this task).
   - A Claude Code **`UserPromptSubmit` hook** (`hooks/delulu_gate.py`) sees the raw text the user typed.
     If it starts with `/delulu`, the hook writes a grant (`~/.local/state/hambe/grant.json`: session ID,
     prompt hash, time). On any other prompt it **revokes** the grant. So the grant covers exactly one
     task: everything Hambe does until the user's next message.
   - `hambe-delegate` refuses every cloud call unless a grant for the current session exists.
   - Hambe's Claude Code settings **deny** its file and shell tools access to `~/.local/state/hambe/` and `hooks/`,
     so Qwen4 can't write a grant itself. (This stops mistakes, not a deliberately hostile local
     process; anything running as your user could still forge it.)
   - Phase 2 checks first that the hook receives the raw `/delulu …` text before the command expands.
2. `kind == web_search` → Gemini, after stripping anything confidential from the query.
3. Required tier = f(`complexity`). If Laya's confidence is below a threshold, go **up** one tier.
4. Among the models that qualify (tier, tools, context), pick the lowest
   **expected cost × latency**, taken from the measured history in the usage log for that `kind`
   (cold start: the table's prices).
5. If that model's provider is past ~90% of its 5-hour or weekly limit (from §4), skip to the next candidate.
6. Escalation: if the delegate fails or the orchestrator rejects the result, retry once a tier up.

### 3.4 Delegates (headless CLIs)
```bash
env -u ANTHROPIC_BASE_URL -u ANTHROPIC_AUTH_TOKEN -u ANTHROPIC_MODEL \
  claude -p --model <m> --output-format json "<task>"
agy --model <m> --output-format json -p="<task>"      # Gemini and agy's Claude pool
```
- Each delegate runs in a **scratch working directory** (`runs/<id>/`) holding only the files the task needs.
- Record the tokens, cost and wall time from the JSON output. If a CLI doesn't report tokens, store an estimate and mark it so.
- **Web search** goes through `agy --model gemini-4-neon-low --mode plan` (read-only), with a prompt
  template that returns sources and a short summary as JSON (`--json-schema`).

### 3.5a Shared context and memory across models
**Principle: Hambe owns all memory and context. Delegates are stateless.** Claude and agy never
"remember" anything between calls: no `--continue` or `--resume`, and every call is a fresh one-shot
session. Everything a step needs is passed to it explicitly, and everything it produces is saved by
Hambe on this machine. The context is passed around as **files on disk**, never as model memory.

**Task workspace:** each task gets `runs/<task-id>/`:
```
runs/2026-12-16-gazebo-bridge/
├── task.json        goal, /delulu grant, steps, status, who did what, tokens per step
├── brief.md         the goal restated by Hambe (the public part only, if it goes to the cloud)
├── 01-search.json   agy/Gemini output: findings + source URLs (schema-checked)
├── 02-plan.md       Claude output: the build plan (schema-checked sections)
├── 03-build.log     Qwen's local build: commands run, files changed, test results
└── summary.md       what was done, what's verified, what's open
```

**Handoff rules:**
1. **Structured outputs.** Each step's prompt asks for a fixed format (agy: `--json-schema`; Claude:
   a JSON/Markdown template, validated by the runner). A malformed result is retried once, then escalated.
2. **Pass summaries, not transcripts.** The next step gets the previous step's *distilled* output
   (findings + sources, or the plan), not its full conversation. This saves tokens and fits
   Qwen's 65K window.
3. **Every outbound payload is scanned** (§3.3 step 1). Web results are public, so they can go
   to Claude. The user's local code isn't, so Claude plans from the *public brief + search
   findings* only, and Qwen applies the plan to the real code locally. **This keeps
   confidential code on the machine by design**, even with `/delulu`.
4. One `/delulu` grant covers the whole task (all its steps) until the user's next message.

**Example: search → plan → build** (`/delulu build a ROS 2 bridge for the latest Gazebo`):
| Step | Who | Gets | Produces |
|---|---|---|---|
| 0 | Hambe (Qwen, local) | user prompt | `brief.md`, step list in `task.json` |
| 1 | agy + Gemini (`--mode plan`, read-only) | the public search question | `01-search.json`: versions, APIs, links |
| 2 | Claude (`claude -p`) | `brief.md` + `01-search.json` | `02-plan.md`: steps, files, tests |
| 3 | Hambe (Qwen, local) | `02-plan.md` + the local repo | code changes, `03-build.log` |
| 4 | Hambe | everything above | `summary.md`, answer to the user |

**Long-term memory** (across tasks), all local in `~/.local/state/hambe/memory/`:
- `projects/<name>.md`: per-project facts and decisions (stack, conventions, what's public).
- `tasks.db` (SQLite): an index of past tasks (goal, outcome, which models, tokens, quality), used
  both for "what did we do last time" and for the router's cost/latency learning (§3.3 step 4).
- Hambe reads the relevant project note at the start of a task and appends decisions at the end.
  Cloud models only ever see the excerpt a step needs, and only with `/delulu`.

**Provider-side copies:** Claude Code and agy also keep local session logs (`~/.claude/projects/`,
`~/.gemini/antigravity/conversations/`), and the providers handle data sent to them under their own
policies. That's another reason only scanned, public material goes out.

### 3.5b Per-module builders in a project
A project can say **which builder builds each module**, and the user can override that at build time.

**Normal flow: `/implement <plan.md>`.** The user writes plans in the Claude or Gemini web app, and Hambe turns them into assignments:
1. **Read the plan.** Hambe (Qwen, local) extracts the modules: name, purpose, likely path, dependencies,
   and the shared interfaces between them. It shows the list and lets the user merge, split or rename modules first.
2. **Suggest a builder per module**, with a one-line reason and a rough size:
   - deterministic flags first: mentions credentials, keys, client data, hardware or vehicle configs,
     or proprietary algorithms → suggest **local**;
   - Laya (complexity, task type) + the router (§3.3): hard algorithmic or architecture work → **Claude**;
     boilerplate, UI, docs, scaffolding, anything needing web lookups → **agy (Gemini)**;
     small, simple or tightly coupled to local code → **local**;
   - quota-aware: a provider near its 5-hour or weekly limit is suggested less, and the reason says so.
3. **The user chooses.** Hambe asks one question per module (Claude Code's `AskUserQuestion`: options
   *Local / Claude / agy*, the suggestion listed first as "(Recommended)", up to 4 modules per prompt).
   The user picks, or types *Other* for e.g. a specific model.
4. **Only the user's answers write `hambe.yaml`.** A `PostToolUse` hook on `AskUserQuestion` reads the
   answers from the harness (not from the model) and writes `hambe.yaml` with `approved_by: user`,
   the time, and the plan's hash. Fallback if the hook can't see the answers: the user replies
   `/assign perception=claude mission_api=agy rest=local` (or `/assign accept` to take every suggestion),
   and the `UserPromptSubmit` hook writes the file. Either way **the model never writes `hambe.yaml`**:
   its tools are denied write access to it.
5. Hambe shows the final table, then `/build all` (or one module at a time).

If the plan changes later (different hash), `/implement` asks again, only for the modules that changed.

**`hambe.yaml` in the project root** (generated by the flow above, editable by hand):
```yaml
project: neurix_vla
default: local                      # anything not listed stays local
interfaces:                         # files cloud builders may see besides their own module
  - msgs/*.msg
  - docs/api.md
modules:
  perception:  {path: src/perception,  builder: claude, model: sonnet,                 fallback: local}
  mission_api: {path: src/mission_api, builder: agy,    model: gemini-4-carbon-medium, fallback: local}
  px4_bridge:  {path: src/px4_bridge,  builder: local}                  # confidential, never leaves
  ui:          {path: web,             builder: auto, allow: [agy, local]}  # router picks within allow
```
- Listing a module with a cloud builder **is a standing grant for that module's files only**
  (path-scoped), so no `/delulu` is needed for it. The secret scanner still runs on every outbound file.
- `builder: auto` lets the router (§3.3) choose among the `allow` list.
- `fallback` applies when the builder hits its quota limit or fails twice.

**Build-time overrides** (in Hambe's chat or as a CLI). Precedence: this command > `hambe.yaml` > `default`.
```
/build perception                    # uses hambe.yaml (claude)
/build perception via local          # switch to Qwen for this run; always allowed
/build px4_bridge via claude         # local → cloud: refused unless the message starts with /delulu
/delulu /build px4_bridge via agy    # explicit one-off grant for this run
/build all                           # every module with its assigned builder
```
Going cloud → local is always allowed. Going local → cloud needs `/delulu` (or a `hambe.yaml` change).

**How a module build runs (as built, Phase 3):**
1. Hambe creates a git worktree `../.hambe-worktrees/<repo>-<module>` on branch `hambe/<module>`
   (the project must be a git repo with a commit; Hambe won't `git init` for you).
2. **Cloud builder (claude/agy): no file tools at all.** The prompt holds the module's plan section, the plan
   with the *other* modules' sections hidden, the module's current files and the `interfaces` files. All of it
   is secret-scanned first. The CLI runs in an empty temp directory and must return
   `{files:[{path, content}], notes}` (JSON schema). Hambe writes only files inside the module's `path` into
   the worktree; anything else is rejected and reported. Nothing unscanned can leave the machine.
   (This replaces the earlier "edit tools in a scratch copy" idea, which couldn't stop a CLI reading other files.)
3. **Local builder:** `build_module` returns the worktree and the module brief; Qwen builds there itself.
4. **Integration is always local:** Hambe runs `plan_checks` (commands from the plan's "Done when") and the
   tests in the worktree, shows the real output, and asks the user before merging `hambe/<module>`.
5. `runs/<task-id>/task.json` and `usage.db` record which builder built which module, with tokens and time.

**Pieces (Phase 3):** `delegate/plan.py` (modules + checks from plan.md), `delegate/policy.py` (rules →
suggestion, Laya as extra signal, quota-aware), `delegate/laya.py` (colibri C Laya on 127.0.0.1:8001, started on
demand: ~1 s load, ~0.3 s/decision, vs 163 s load for the Python package), `delegate/project.py` (hambe.yaml),
`delegate/builder.py`, `hooks/assign_capture.py` (PreToolUse blocks pre-filled answers; PostToolUse saves the
user's answers; `/assign` fallback), MCP tools `implement_analyze`, `project_assignments`, `build_module`,
`plan_checks`, commands `/implement`, `/build`, `/assign`. Tests: `tests/test_phase3.py`.

### 3.5c Project memory and lessons (Phase 3, built)
- `~/.local/state/hambe/memory/lessons.json`: global lessons tagged by topic (gnome, systemd, shell, python,
  testing, ros2, px4, docker, cuda, git, web...). Seeded with the 6 lessons from the Phase 5 reviews.
  **Models can only propose** (`lesson_propose`, scanned for private details); **the user approves**
  (`/lessons approve <id>|all`, `/lessons reject`, `/lessons remove`), or adds one directly with `/lesson <rule>`.
- Approved lessons matching a module's topics are appended to its build brief, for local **and** cloud builders.
  Why: the Phase 5 re-run showed Qwen repeating bugs fixed an hour earlier; nothing carried the lesson forward.
- `memory/projects/<name>-<hash>/history.jsonl`: assignments and builds (builder, model, ok, files, time).
  `notes.md`: the user's `/note` entries, shown to local builds only, never sent to the cloud.
- Tool `project_memory` shows notes, history and relevant lessons. Hooks: `hooks/memory_gate.py`.

### 3.5d Real checks (Phase 3, built)
Plan checks alone let broken code through twice (Qwen's extension crashed on load; its install script would
have disabled the desktop-icons extension), because "contains enable()" is not evidence. `run_check` (MCP) runs:
- `checks/gnome_check.py <ext dir>`: a throwaway **headless GNOME Shell** (own D-Bus session, own dconf, temp
  HOME, virtual monitor, `--mode=user`), enables the extension, asks the shell for its state, disables it, and
  reports ACTIVE or the JS error with stack. ~5 s. Verified: Claude's build ACTIVE; Qwen's build ERROR
  `this._button.menu.add_child is not a function` at extension.js:35.
- `checks/script_check.py install.sh [--then uninstall.sh]`: runs scripts in **bubblewrap** (filesystem
  read-only, fake HOME, private /tmp, no network) with stub `gsettings` (fake store), `systemctl`,
  `gnome-extensions`, `sudo`, `apt`...; two scenarios (normal list and `@as []`); lists every action and file,
  and flags unparsable/mangled/dropped/duplicate gsettings entries, writes outside HOME, non-zero exits, and
  (with --then) state not restored. Verified on Qwen's round-2 script: "existing extensions dropped: ding".
- `delegate/checks_auto.py` decides which checks a module needs (extension dirs with metadata.json; install
  scripts owned by the module) and `build_module` lists them as REQUIRED; `/build` must run them before merging.

### 3.5e `hambe --yolo` (sandboxed, no approvals)
`hambe` is linked in `~/.local/bin`, so it runs from any folder like `claude` (it works in the current folder).
`hambe --yolo` runs the whole session (Claude Code, MCP server, hooks, delegates) inside **bubblewrap** with
`bypassPermissions`. Writable: the project folder, `../.hambe-worktrees`, `~/.claude`, `~/.claude.json`,
Hambe's state, agy's folders; `~/.cache` and `/tmp` are private and temporary; everything else (home, `~/hambe`
code, system) is read-only, enforced by the kernel. Network stays on (colibri, delegates); the guard hook still
blocks web fetches without /delulu. Refused in `$HOME`, `/` and `~/hambe`. Laya is started outside first.
Claude Code's own `sandbox` setting was not used: it covers only Bash (not Edit/Write), and in bypass mode it
lets sandboxed commands reach any host without asking.
Verified 2026-12-16 (local Qwen): write in project OK; Bash write to `~` → "Read-only file system"; Write tool
to `~` → EROFS; Write to `~/hambe/delegate` → denied by permission rules; `curl` → blocked by the guard hook.
Limits: `pip install --user`, `apt` and anything writing outside the project fail inside (use a venv in the
project, or run those outside).

### 3.5f Learning from history (Phase 6, built)
`delegate/stats.py`, read-only over Hambe's records, no model calls.
- **Builder track record:** each build in a project's history is scored by what came next for that module: the
  first `run_check` result, or the user's `/verdict <module> pass|fail [why]` (which wins). Grouped by topic,
  each build counted once. Every `/implement` suggestion shows it ("history on gnome: claude 1/1, local 1/4
  passed first time"). It **replaces** the rule's choice only when there are ≥3 outcomes and another builder is
  clearly better (≥60% and ≥34 points ahead). The confidentiality rule is never overridden.
- **Model choice:** `delegate` / `web_search` keep the configured default unless it is measurably unreliable
  (≥3 calls, <70% ok) and a tried alternative is reliable (≥90%); then the fastest reliable one is used.
- `/report` (tool `hambe_report`): pass rates per topic and builder; per model calls, ok%, median time, tokens.
- Backfill: the 7 build outcomes verified by review during the Phase 3 live test are in the `hambe-test`
  history, marked `"backfilled": true` with their source.

### 3.5g Model choice (built 2026-12-16)
Every cloud model Hambe may use is in `config/models.json` → `catalog` (builder, model, tier light/balanced/deep,
quota pool). Claude Pro: Haiku / Sonnet / Opus. agy (Google quota): Gemini Hydrogen, Neon, Carbon, Orchestrator,
and Claude Sonnet/Opus on agy's Claude pool.
- **Laya** answers a `tier` question per task (plus complexity); the rules' hard/small signals also count.
- `modelpick.pick` takes the catalog models at that tier, skips a pool whose bar is ≥70%, then prefers the fastest
  measured (`bin/hambe-bench` + real calls), then the lower effort level.
- `/implement` offers exact models (e.g. *Claude Opus (Recommended)*, *Local*, *Claude Sonnet*, *agy · claude-opus-5-5-medium*);
  *Other* / `/assign` accept `claude opus`, `agy carbon`, `agy hydrogen low`, `agy opus`, or a full model id.
- MCP tool `pick_model` recommends a model for any delegation; `delegate` uses it when no model is given.
- `bin/hambe-bench`: same two coding tasks (easy, hard) for each model, tests run in a no-network sandbox.
  2026-12-16: all 8 passed both; fastest on hard: agy Claude Sonnet 8.8 s, Claude Sonnet 12.4 s, Claude Opus 17.0 s,
  Hydrogen 27.5 s, agy Opus 28.1 s, Neon 66 s, Orchestrator 151 s, Carbon 201 s.
- agy runner fix: `--disable-slash-commands` made agy ignore `--mode plan` (not read-only!). Removed; prompts that
  start with "/" are prefixed instead, and delegations tell the model not to use tools.

### 3.5h Parallel cloud builds (built 2026-12-16)
`/build all` calls `build_start`: cloud modules (claude/agy in hambe.yaml) build in background threads inside the
MCP server (`delegate/parallel.py`), **up to 3 at a time** (max 4), each in its own worktree. Scanner and quota run
for every module before anything is sent; worktrees are created one at a time (git locks the repo).
- A module waits for modules it depends on (`plan.dependencies`: lines with "depends on / uses / requires / after…"
  naming another module's id, name, path or "Module N"); if one fails, it is skipped. A cycle → dependencies ignored.
- Required real checks run automatically after each cloud build (GNOME checks one at a time, script checks 2).
- Before each start: pool out of quota or ≥90% → skipped. After 2 failures (build or check) nothing new starts.
- Local modules are listed for the orchestrator to build one at a time meanwhile (the GPU is the limit).
- `build_status(job, wait)` returns states and each finished module's result once. Merges stay one at a time,
  each approved by the user.

### 3.5i Stay awake (`hambe --awake`)
Wraps the session in `systemd-inhibit --what=sleep:idle:handle-lid-switch --mode=block` (no sudo), outside the
sandbox: no suspend on idle or battery and the lid does nothing while Hambe runs; normal behaviour returns when it
exits. The lock screen still locks. Combine with `--yolo`. Verified 2026-12-16: active during the session, gone after.

### 3.5 Usage log
SQLite at `~/.local/state/hambe/usage.db`. Fields: `ts, provider, model, kind, complexity,
tokens_in, tokens_out, cost, latency_s, ok, escalated`. The policy (step 4) and the widget read it.

## 4. Usage widget

### 4.1 What it shows
A GNOME top-bar indicator that's always visible. Clicking it opens a panel with two bars per provider:

```
 Claude   5h  ███████░░░  68%   resets 14:20
          wk  ███░░░░░░░  31%   resets Mon 09:00
 Gemini   5h  ██░░░░░░░░  18%   …
          wk  █░░░░░░░░░   9%
 agy      5h  █████░░░░░  52%
          wk  ████░░░░░░  40%
```
The top-bar label shows the most-used bar, for example `C 68%`. Each bar turns amber at 75% and red at 90%.
A "last updated" time shows when the data was collected and whether it's measured or estimated.

### 4.2 Parts
1. **`hambe-usaged`**: a Python collector, run as a `systemd --user` service with
   `WantedBy=default.target`, so it starts at login. (`loginctl enable-linger` would start it at boot,
   but nothing is visible until login.) Every 60 s it writes `~/.local/state/hambe/usage.json`:
   ```json
   {"updated": "...", "providers": {"claude": {"5h": {"used": 0.68, "resets": "...", "source": "official|estimate"},
                                               "week": {...}}, "gemini": {...}, "agy": {...}}}
   ```
2. **The widget**: a GNOME Shell 46 extension (GJS, `extensions/hambe-usage@local/`) that reads
   `usage.json` and draws the bars. It doesn't depend on Hambe running, only on the collector.
   - Fallback: a Conky config on X11 if I'd rather have a widget on the desktop than in the top bar.

### 4.3 Data sources (Phase 0 checks each of these)
| Provider | First choice | Fallback |
|---|---|---|
| Claude | The limits Claude Code itself shows (`/usage`: 5-hour session and weekly). Find a supported, non-interactive way to read them. | Add up tokens from `~/.claude/projects/**/*.jsonl` over the rolling 5-hour and 7-day windows, against limits I enter in config. |
| Gemini | **`agy usage`, "Gemini Models" pool** (5-hour + weekly), since Gemini runs through agy (§0). | Count from Hambe's usage log. |
| agy | **`agy usage`, "Claude and GPT models" pool** (confirmed 2026-12-16): prints "Five Hour Limit Remaining" and "Weekly Limit Remaining" with reset times. Parse its tab-separated output. | Count from Hambe's usage log against configured limits. |

Rules: use only official or local sources, never scrape a website with my login cookies, and store
no credentials in the widget. Calls made outside Hambe (Claude Code used directly) count only if
the source is the provider's own figure or the provider's local logs.

## 5. Layout
```
hambe/
├── HAMBE.md                  this file
├── CLAUDE.md                 orchestrator persona and rules
├── bin/hambe                 launcher (colibri health check, then Claude Code on Qwen4)
├── config/models.yaml        model table and limits
├── config/policy.yaml        thresholds (confidential, confidence, quota cut-off)
├── delegate/                 hambe-delegate MCP server (Python)
│   ├── server.py             tools: route_task, run_claude, run_agy, run_gemini, web_search
│   ├── laya_router.py
│   ├── policy.py             pure functions + tests
│   ├── scanner.py            secret/PII scanner for outbound payloads
│   ├── workspace.py          runs/<task-id>/ files, task.json, handoffs
│   ├── memory.py             project notes + tasks.db
│   └── runners.py
├── hooks/delulu_gate.py      UserPromptSubmit hook: /delulu grant
├── cc/.claude/commands/delulu.md   loaded with --add-dir so plain /delulu works in any project
├── prompts/                  step templates + output schemas (search, plan, review)
├── usage/
│   ├── usaged.py             collector daemon
│   └── hambe-usaged.service  systemd user unit
├── extensions/hambe-usage@local/   GNOME Shell 46 extension
├── tests/
└── runs/                     scratch dirs per delegated task (gitignored)
```

## 6. Phases
| # | Deliverable | Done when |
|---|---|---|
| 0 ✅ | Check the data sources in §4.3 and each CLI's JSON output | Done: see §0 |
| 1 ✅ | `bin/hambe` launcher + `bin/hambe-doctor` + `CLAUDE.md` + `config/mcp.json` | Done: doctor blocks a fake `ANTHROPIC_API_KEY`; used live all of 2026-12-16 against colibri (CUDA, 84–97 tok/s). |
| 2 ✅ | `hambe-delegate` MCP server (`delegate/`: tools `hambe_status`, `task_start`, `delegate`, `web_search`, `task_summary`), `/delulu` hook + guard hook + plugin command, secret scanner, lean runners, usage log, task workspaces | Done 2026-12-16: 15 unit tests pass (`python3 -m unittest discover -s tests`); live run: agy-Gemini search → file → Claude plan from that file → both steps in `task.json`. Lean `claude -p` uses ~1.3k input tokens vs ~26k by default. First live run (2026-12-16) found: plugin commands are namespaced (`/hambe:delulu`; plain `/delulu` was "Unknown command"), and the hook only accepted `/delulu`. Fixed: the command now loads via `--add-dir cc/`, the hook accepts both spellings, `mcp__hambe-delegate__*` is pre-approved, built-in WebSearch/WebFetch are denied, and CLAUDE.md forbids working around a refusal with curl. |
| 3 ✅ | Laya router + policy + `/implement` / `/assign` / `/build` + worktrees + project memory + lessons + real checks | Done 2026-12-16, 83 tests. Live end-to-end on `~/hambe-test` (Phase 5 plan): /implement dialog → hambe.yaml from user answers; collector/start_at/tests local, gnome_shell on Claude Sonnet (first cloud build, 37.6 s). start_at rounds: 1 repeated old bugs, 2 (lessons) new list-parsing bug, 3 (lessons #7–8 + real checks) correct and proven. |
| 4 ✅ | Gemini `web_search` tool | Done 2026-12-16 live: without /delulu Hambe answered locally and said so; with /delulu, agy-Gemini searched and answered with sources, no approval prompt. |
| 5 ✅ | `hambe-usaged` + GNOME extension | Bars visible after a reboot with no terminal open |
| 6 ✅ | Learning from history | Done 2026-12-16, 92 tests: builder track record per topic (scored by real checks and `/verdict`) shown in every suggestion and overriding rules once ≥3 outcomes clearly disagree; delegate/web_search model kept unless measurably unreliable; `/report`. History backfilled with the 7 verified Phase 3 outcomes. |
| 6b ✅ | Pi replaces Claude Code as the orchestrator, in Docker; `route_task` (Laya) | Done 2026-12-25: see §3.1. Not yet tried on Pi: a real cloud call, `/build` of a real module. |
| 6c ✅ | The Hambe app: pi-gui in Docker with Hambe's rules, projects and threads | Done 2026-12-25: see §3.1a. Not yet tried in it: a real cloud call, a real `/build`. |
| 7 🧪 | **Experiment: snapcompact image context** (`@oh-my-pi/snapcompact`, MIT, Bun ≥ 1.4.4): render *large, background* context (project memory, task history, long docs) into PNG frames for **cloud** readers; the `.md` stays the source of truth, PNGs are a cache keyed by content hash. **Not** for Qwen (local, no quota to save, unverified reading), **not** for exact artifacts (plans, code, versions, paths), which stay text. The scanner runs on the source text before rendering. Pin the version (290 releases in 6 months). | An A/B on real Hambe context: recall of facts (numbers and paths especially) and quota tokens per call (`usage` fields) vs. plain text, for agy-Gemini and Claude. Adopt per provider only if recall holds and tokens drop meaningfully. |

## 7. Risks and open questions
- **Tool-call reliability** of a local 35B MoE in long agent loops. Keep the orchestrator's job
  narrow (plan, route, check) and switch reasoning on.
- **Context:** Claude Code's system prompt uses part of the 65K window, so sessions get compacted sooner.
- **VRAM:** Qwen4 uses most of the 12 GB, so Laya stays on the CPU. Running the PX4/Gazebo sim at the
  same time will compete for the GPU.
- **Quota data may not be officially exposed** for every provider. In that case the widget shows
  estimates clearly marked "est.".
- **Laya's limits:** it's a classifier with fixed questions. Check its `confidential` answer on real
  examples before trusting the threshold.
- Open: exact model IDs and prices for `models.yaml`; my plan limits for each provider; whether
  agy's quota windows really are 5-hour and weekly.
