# cct - Portable Claude Account Wallet

[한국어](README.md) - **English**

[![cct dashboard](dashboard/screenshots/desktop-1400.png)](#dashboard-optional)

<sub>Fixture (`--fake`) demo of the optional [local dashboard](#dashboard-optional). Labels are neutral, and cct is a shell tool.</sub>

cct stores long-lived tokens for multiple Claude accounts in a local wallet and lets you pick one with `cct <label>`.<br>
Authenticate each account once with `claude setup-token`. Move the wallet securely to use Claude Code on a new machine without repeating browser OAuth.

**Supports macOS, Linux, and WSL2.** Not a proxy, orchestrator, or load balancer. You set both the starting account and the 429 (usage limit) switch order ([Account fallback](#account-fallback)).

## Install

Cloning and reviewing the script before installation is recommended.

```sh
git clone https://github.com/Bkankim/cct.git
cd cct
bash install.sh
exec "$SHELL"
```

A one-line install is also available. Because `curl | bash` executes remote code immediately, review it first.

```sh
curl -fsSL https://raw.githubusercontent.com/Bkankim/cct/main/install.sh | bash
```

- **Script install**: Installs `~/.claude/cct.sh` and fallback helper `cct-fallback.sh` beside it (mode `700`, before launcher)
- **Shell integration**: Adds `source` line to existing `~/.zshrc` and `~/.bashrc` (creates current shell startup file if missing)
- **Wallet template**: Mode `600` template only when no wallet exists
- **Existing files preserved**: Reinstall keeps `tokens.env`, backup, active label, and active lock or temp files
- **Git ignore preserved**: Keeps existing rules, adds only needed entries

## Quick start

Authenticate each account once in a trusted environment and register its setup-token.

```sh
claude auth login --claudeai  # confirm the account shown in the browser
claude setup-token            # copy the issued value
cct add work                  # paste it into the hidden prompt

cct work                      # explicitly select and launch the work account
cct personal                  # switch to the personal account
```

`setup-token` is for long-lived use, but fixed lifetime and permanence are not guaranteed and policy can change. On expiry, revocation, or policy change, reissue the token and replace it with `cct add <label>`.

## Commands

| Command | Behavior |
|---|---|
| `cct [claude args...]` | Launch active label, or `CCT_DEFAULT_LABEL` (default `main`) if unset |
| `cct <label> [claude args...]` | Launch named account, forwarding all Claude args |
| `cct run <label> [claude args...]` | Launch reserved label like `rm` without conflict |
| `cct use <label>` | Switch active label without launching claude (on proxy master, also switches global account on all machines and running helper sessions, rejecting blocked accounts) |
| `cct active` | Show current active label |
| `cct refresh` | Apply active-label change from another terminal to this shell |
| `cct off` | Clear active state and cct auth vars in this shell |
| `cct ls`, `cct list` | List registered accounts (no tokens shown) |
| `cct add <label>` | Register or replace setup-token (hidden input) |
| `cct rm <label> [--force]` | Delete account after `[y/N]` prompt |
| `cct rename <old> <new>` | Rename label, keeping token |
| `cct status` | Show wallet path, mode, account count, active and default labels, Claude version (offline) |
| `cct doctor` | Check wallet, permissions, backup, lock, shell as `PASS/WARN/FAIL` (offline) |
| `cct check [label]` | Validate tokens with a real call |
| `cct fp [label]`, `cct who [label]` | Check duplicate accounts via real-call fingerprints |
| `cct usage [--json] [label\|--all]` | Query 5h, 7d, 7f utilization and reset times (probe ~33 tokens, `--json` prints one NDJSON line per label) |
| `cct label-of < token` | Print matching wallet label for stdin token only (offline, for outside service attribution) |
| `cct svc-use <service> <label\|--clear>` | Assign or clear outside service account (offline, `auth/` convention in [Service account assignment](#service-account-assignment)) |
| `cct svc-ls [--json]` | List assignable services, label, state (`ok`, `unmatched`, `unset`), 429 fallback status (offline) |
| `cct svc-fallback <service> on\|off` | Turn outside service 429 fallback on or off (offline, off by default) |
| `cct svc-429 <service> <label> <epoch>` | Handle service 429 report, switching to next account if enabled and in current assignment (1 probe) |
| `cct fallback [--json]` | Show fallback order (included, excluded, blocked with release time) and running cct sessions (offline) |
| `cct fallback order <label>... \| --reset` | Include only listed labels in order, exclude rest (`--reset` includes all alphabetically) |
| `cct fallback switch <label> <run-id>... \| --all` | Force running sessions onto account (breaks prompt cache reuse) |
| `cct fallback unblock <label>` | Clear account block |
| `cct proxy [state [--json]]` | Show local proxy and global account state (optional, offline) |
| `cct proxy use <label>` | Same as `cct use` (writes global state even without proxy config, skips only the active label if `CCT_STICKY=0`) |
| `cct proxy pair <machine> --master <URL> --out <file>`, `unpair <machine>`, `devices [--json]` | Issue, revoke, and list remote machine keys |
| `cct proxy install`, `uninstall` | Register or remove proxy service (macOS launchd, Linux systemd user) |
| `cct proxy restart` | Hand over proxy to new code without dropping in-flight requests (macOS, Linux) |
| `cct proxy history [lines]` | Print global switch history (JSONL, default 20 lines, newest last) |
| `cct help` | Show built-in help |

Labels match `[a-z0-9_][a-z0-9_]*` (lowercase ASCII, digits, underscores), and subcommands (including `fallback`, `proxy`) cannot be registered. Launch existing `fallback` or `proxy` labels with `cct run <label>`.

### Exit codes

Default exit codes (except below):

- `0`: Success
- `1`: Runtime failure (missing account or token, canceled, save failed, invalid token, blocked account on `fallback switch`, inactive run)
- `2`: Usage or label-format error (including unknown or duplicate labels in `fallback order`)

Command exceptions:

| Command | Exit codes and conditions |
|---|---|
| `cct`, `cct <label>`, `cct run` | claude's own exit code |
| `cct doctor` | `1` when any FAIL exists |
| `cct check` | `2` when token missing or 0 accounts, `1` if any label fails in all-label mode |
| `cct fp`, `cct who`, `cct usage` | `0` (missing token or failed probe reported in output only) |
| `cct label-of` | `1` on no match (missing or empty wallet included), `3` on unreadable wallet (symlink or non-regular file) |
| `cct svc-use` | `1` on failure (missing token, missing `auth/`, symlink, write or fallback lock error) |
| `cct svc-fallback` | `1` on failure (same as `cct svc-use`, including non-regular target) |
| `cct svc-429` | `0` when handled (switched, stayed, off, ignored), `1` on failure (wallet read, lock, block write, token or assignment write error) |
| `cct use`, `cct proxy use` | `0` when that account is already global, `1` on failure (missing token, blocked account on master, lock or write error, `CCT_STICKY=0` on `cct use`) |
| `cct proxy pair`, `unpair`, `install` | `1` if `--out` exists (`pair`), unknown machine (`unpair`), or uv missing or service install failed (`install`) |

### Defaults and environment variables

Override `cct <label>` defaults with these environment variables.

| Variable | Default | Effect |
|---|---|---|
| `CCT_STICKY` | `1` | Save selected account to current shell and active file (mode `600`) for later `claude` runs and new terminals (`0` skips saving) |
| `CCT_ACTIVE_FILE` | `cct-active` beside `tokens.env` | Active-label file path |
| `CCT_DEFAULT_LABEL` | `main` | Label used when none is active |
| `CCT_SKIP_PERMS` | `1` | Launch claude with `--dangerously-skip-permissions` |
| `CCT_CLAUDE_FLAGS` | none | Extra flags for claude (space-separated) |
| `CCT_DISABLE_WEB_FEATURES` | `1` | Block nonessential web calls like Advisor and error reporting (keeps auto-update and feature flags) |
| `CCT_FIX_ONBOARDING` | `1` | Set `hasCompletedOnboarding` so env-token launches skip login wizard (ignores missing, symlink, or broken JSON, keeps mode) |
| `CCT_GJC_WARN` | `1` | Warn only (never delete) when gjc anthropic credentials override env token |
| `CCT_FALLBACK_SCRIPT` | `~/.claude/cct-fallback.sh` | Fallback helper path (warns once and launches direct if missing or non-executable) |
| `CLAUDE_CODE_API_KEY_HELPER_TTL_MS` | `0` (cct-launched claude only) | Helper re-call interval (`0` re-calls in background every request, warns above `0`) |
| `CCT_FALLBACK_DEBUG` | `0` | Log labels, times, reasons only (no tokens) to `<wallet>.fallback/debug.log` when `1` |
| `CCT_TOKEN_LOG` | `cct-token-log.jsonl` beside wallet | `cct-token.sh` ledger path (`off` disables, rotates once to `.1` past 5MB) |
| `CCT_PROXY` | `1` | Skip local proxy when `0` (direct, helper) |
| `CCT_PROXY_CONFIG` | `~/.claude/cct-proxy.json` | Local proxy config path (missing disables proxy) |

- **Open terminals**: Switches in another terminal do not apply automatically, run `cct refresh` in that shell
- **Helper TTL warning**: Warns at launch if `CLAUDE_CODE_API_KEY_HELPER_TTL_MS` exceeds `0`, because a retry after 429 can hit the old account
- **Shared environment variables**: Exports and unsets `CLAUDE_CODE_OAUTH_TOKEN` and `ANTHROPIC_OAUTH_TOKEN` together so env-inheriting tools (gjc, aside) follow the active account.
- **Web-blocking variables**: `DISABLE_ERROR_REPORTING` and siblings use generic names. If set manually, `cct off`, active-account `cct rm`, `cct refresh` with no active label, and opt-out clear them, while `cct <label>` sets `1`.
- **`DISABLE_TELEMETRY` and auto-update**: Never exports `DISABLE_TELEMETRY`. Account-apply paths (shell startup, `cct <label>`, `cct use`, `cct refresh`, active `cct add`) clear it, and `CCT_STICKY=0` removes it from child claude only.
  - Claude Code 2.1.330 treats it as "feature-flag evaluation off", falling back to defaults and blocking remote session takeover. Disable once via `DISABLE_TELEMETRY=1 claude ...` (2026-11-23). Set `DISABLE_AUTOUPDATER=1` yourself, cct never reads or writes it.
- **Command-valued secret (`~/.claude/cct-token.sh`, mode `700`)**: Installed for tools taking command-valued secrets instead of env (for example, `"apiKey": "!<home>/.claude/cct-token.sh"` in aside `models.json`). Prints the active setup-token to stdout only, or exits non-zero silently if absent.
  - Each time it hands out a token it appends time, label, origin (`local`, `ssh:<client IP>`), and caller name to `cct-token-log.jsonl` beside wallet (mode `600`, no tokens). Dashboard uses it to estimate outside usage, and aside calls it only at session start and post-session memory pass (measured 2026-11-29), indicating activity time rather than request count.

## Account fallback

When a cct-launched Claude Code session receives 429 (usage limit), it switches to the next account in fallback order without closing (no on/off switch).

- **Trigger**: Only 429. Switching breaks prompt cache, so resets, freed slots, high utilization, and 401 (revoked token) never move a running session.
- **Next account**: Picks the first account in fallback order that is included, unblocked, has a token, and has a different token from the failed one. Stays on current account if all are blocked.
- **Fallback order**: Single order, defaulting to all labels alphabetically and frozen on first run. New `cct add` accounts append at the end, and `cct fallback order` or dashboard "fallback settings" changes it (running sessions read changes on next 429).
- **Block (30 min)**: Blocks the 429 account and runs one background `cct usage --json` probe to extend until the rejected window resets (7d reset if only premium model is limited).
  - Clears the block if premium probe returns 200 with 7d status and no rejected window. If the probe failed or the 7d window is missing, the block ends at its 30-min expiry. Unblock via `cct add` token replacement or `cct fallback unblock`, and a blocked start label warns and starts on the first usable account.
- **Forced switch**: Move running sessions with `cct fallback switch <label> <run-id>...|--all` or "강제 전환" (force switch) in the active card's `⋯` menu on the dashboard (edit mode).
- **Resume**: `cct --resume <session-id>` (`--resume=<id>`, `-r <id>`) without a label starts on that session's last account from `cct-sessions.jsonl`. Applies to that launch only without changing active label or shell env. Explicit label wins, and `-c` or ID-less `--resume` does not restore.
- **Scope**: State is per run. One run switching does not move another. claude outside cct and child tools inside a session (`claude -p`, gjc, aside) keep the start account.

### How it works and state files

cct attaches `apiKeyHelper` (`cct-fallback.sh helper`) and `StopFailure` hook (`cct-fallback.sh stopfail`) via `--settings`, leaving `~/.claude/settings.json` untouched.

- **Merging user settings**: Merges user `--settings` (arg, `CCT_CLAUDE_FLAGS`, JSON string, or file path) into one file. If `apiKeyHelper` is already defined, warns and follows it without fallback.
- **Process-only values**: Run ID (`CCT_RUN_ID`), wallet path, and helper TTL pass to claude only, never exported to shell.

State lives in `<wallet>.fallback/` (dir `700`, files `600`) with no tokens. Dead run files are cleaned a day later on `cct <label>` or `cct fallback`.

| File | Stored data |
|---|---|
| `order` | One label per line, `-label` for excluded |
| `blocked` | Label, release time, reason, record time, token fingerprint (first 12 hex of sha256), record ID |
| `renames` | Rename map linking old label to new name on `--resume` |
| `runs/<run-id>` | Current account, switch history, claude PID, folder |
| `runs/<run-id>.settings.json` | File passed with `--settings`. The settings JSON never goes into argv, so user `env` stays out of the process list |

### Known limits of fallback

- Sessions started before updating cct lack fallback. Reopen once with `cct --resume <id>`.
- Turn hitting 429 ends as failed, retry uses new account
- Forced switch sends first request after marking to old account, new account from second request
- 401 (revoked token) does not auto-switch. Claude Code keeps re-calling helper at growing intervals, so use forced switch.
- 429 and forced switch within a few seconds can blame wrong account and switch once more (probe corrects block)
- Helper mode start screen shows "API Usage Billing" (subscription 429 limits still apply)
- Helper re-call is undocumented in Claude Code (measured 2.1.332, [docs/fallback-spike.md](docs/fallback-spike.md)), a new version can change how well the 3-second delay works

## Local proxy (optional)

Optional feature sharing one global account across machines. Switching via dashboard "이 계정으로 전환" or `cct use <label>` moves all proxied runtimes (Mac, other machines) on the next request without restart. When uninstalled, [Account fallback](#account-fallback) (direct, helper) runs.

```sh
cct proxy install                  # register the master + local proxy on this Mac (launchd, KeepAlive)
cct use work                       # switch the active account and the global account on every machine (cct proxy use does the same)
cct proxy state                    # global account, version, and per-machine applied state
```

### Layout and account switching

- **Layout**: Each machine runs `cct-proxy.py` (stdlib, `uv run --script`) on `127.0.0.1:8781`. Runtimes set `ANTHROPIC_BASE_URL` to it, and the proxy swaps only `Authorization` to the global token, forwards to `api.anthropic.com`, and streams responses.
- **Master**: Mac proxy doubles as master (`127.0.0.1:8782`), keeping global state in `<wallet>.fallback/proxy` (epoch, version, label). Remote proxies long-poll labels and tokens in memory only.
  - Keeps serving the last account when master is absent (Mac asleep), only switching stops.
- **Unified switch path**: `cct use`, `cct proxy use`, dashboard card "이 계정으로 전환", and proxy bar menu run the same switch. Under fallback lock, updates global account (`version+1`, reason `use`), marks running helper sessions (started while proxy was down) for forced switch, and writes active label (blocked account unchanged).
  - Master when config exists and `"master"` is `"local"` or omitted, remote or uninstalled machines change only active label. Writes state and warns even when proxy is down (the proxy uses that account when it comes back).
  - Responds after proxy applies change (waits up to ~5s, reports unapplied machines, exit code `0`).
  - `cct <label>` never moves global account, preventing flapping from scripts or services.
- **Automatic 429 switch and manual switch priority**: On 429 before client output, resends on next fallback account so the turn succeeds, records block on master (with probe), and aligns global account across machines. If global account changed mid-request, resends on that account instead.
  - Only 429 with `anthropic-ratelimit-unified-*-status` set to `rejected` counts as quota exhaustion. A 429 with no quota headers (such as OAuth `rate_limit_error` without Claude Code identity) returns unchanged with no block or switch.
  - Late 429 for an old account after manual switch blocks only that account and keeps global account. Pre-switch version reports for the new account are dropped, and fallback resumes from the next 429.

### Auth, execution, and remote machines

- **Incoming auth**: Accepts wallet tokens (including old tokens up to 24h after replacement) or `client_key` only. Forwards `sk-ant-api…` API keys unchanged (billed to key owner), returns 401 otherwise.
- **Pinned pass-through**: Base URL `http://127.0.0.1:8781/_cct/pass` forwards wallet token unchanged (for `cct svc-use` services, ignores global switches).
- **cct integration**: When healthz responds, `cct` and `cct <label>` pass `ANTHROPIC_BASE_URL` without helper (direct, helper if down). Shell startup, `cct use`, and `cct refresh` also export `ANTHROPIC_BASE_URL` while proxy is up so claude, gjc, and `claude -p` use it, clearing only values matching `CCT_PROXY_URL`.
- **Remote machines**: On Mac, run `cct proxy pair <machine> --master http://<mac tailnet name>:8782 --out <file>` for machine key and `client_key`, copy to remote `~/.claude/cct-proxy.json`, and expose master with `tailscale serve --bg --tcp=8782 tcp://127.0.0.1:8782`. Windows registers with `uv run --script cct-proxy.py install-task` (logon start, auto-restart), and remote runtimes use `client_key` as API key and `http://127.0.0.1:8781` as base URL.
- **Interrupted requests**: Cut-off body, 30s body idle, or >10m total body returns 400 without forwarding. If client disconnects at response start, reads up to first input-usage event (or rest of non-streaming body, max 30s), logs it, and closes upstream.
- **Restart and disabling**: `cct proxy restart` starts a temporary new-code process for new requests, lets old process drain in-flight requests (max 30m), restarts via service manager, and stops temp process (exits `1` unchanged if healthz `caps` lacks `drain`, unsupported on Windows).
  - `launchctl kickstart -k` and `systemctl restart` wait for in-flight requests only as long as the service manager allows (launchd default 20s), and new requests are refused meanwhile.
  - Disable with `cct proxy uninstall` (config kept as `.bak`), or per shell with `export CCT_PROXY=0` then `cct refresh`.

### Logs and parent session

- **Request log (`~/.claude/cct-proxy-log.jsonl`, mode `600`)**: Records time, label, token fingerprint, machine, path (no query), request-id, model, usage (cache writes total and 1-hour part), response utilization headers, response time, client kind, session ID (`sid`), and parent session ID (`parent`), collecting remote lines on master (no tokens or bodies).
  - Client kind writes only a short value (no raw UA or version): Claude Code (`User-Agent: claude-cli/<version> (external, <entrypoint>)`, `x-claude-code-session-id`) as `cc:<entrypoint>` (`cli`, `sdk-cli` = `claude -p`, `orca`), tools mimicking Claude CLI UA without session header (measured for gjc, Aside unmeasured) as `cc-compat`, others as first UA product name. See [dashboard/README.md](dashboard/README.md#로컬-프록시-선택) for attribution and live utilization updates.
- **Request failure reasons**: Records error kind (`err`), never error message text: upstream connect failure `connect:<exception name>`, mid-response drop `upstream_closed:<exception name>`, caller disconnect `client_closed`, API error (`overloaded_error`). Dashboard `전역` menu lists last 24h failures by kind (excluding `client_closed`).
- **Service log**: macOS `~/Library/Logs/cct-proxy.log`, Linux journal (temp restart process uses `<config>.standby.log`) log start, stop (PID, code fingerprint `build`), global account changes and reasons, and unexpected exceptions, all with a time (`client_closed` stays in request log only).
- **Switch history**: Every global change appends to `<wallet>.fallback/switches.jsonl` (mode `600`, last 1000 lines) with time, old and new labels, reason (`use`, `rate_limit`, `wallet`, `init`), and initiator (`cli`, `session` with session ID, `dashboard`, `proxy` on 429), read via `cct proxy history`.
- **Parent session tracking**: Session hook sets Bash `CLAUDE_ENV_FILE` base URL to `http://127.0.0.1:8781/_cct/from/<session id>` to track `claude -p` launched with `--no-session-persistence`. Proxy strips the prefix, logs it to `parent` only, and forwards original path.
  - Applied only in cct local-proxy sessions when healthz `caps` includes `from`, leaving direct calls and `ANTHROPIC_CUSTOM_HEADERS` untouched. Limits: non-Bash calls (MCP servers, hooks) and tools setting their own base URL are untracked.

### Known limits of the proxy

- Remote proxy restart without master: no memory tokens, returns 503, recovers once Mac returns
- Old-token session after proxy restart and token replacement: returns 401, reopen session
- Permanent proxy removal while shell is open: `claude` fails to connect, run `cct refresh` or open new shell
- Linux systemd proxy service: not measured on real hardware
- Runtimes not reached by switch: `cct svc-use` pinned services (keep assigned account) and tools already holding tokens outside proxy (pre-proxy shells, `CCT_PROXY=0` gjc, `claude -p`, updated on `cct refresh` or restart). Dashboard notes this in post-switch toast and proxy bar menu.

## Dashboard (optional)

`dashboard/` runs a local web dashboard with vanilla HTML, CSS, JS, and stdlib Python (no build tools, no external resources).

- Per-account 5h, 7d, 7f utilization and reset times
- GPT, Grok, Antigravity subscription usage
- GPT, Antigravity API-equivalent cost by project, model, and calling bot
- Combined cost across all three providers per workspace
- Local token, cost totals and `cct doctor` diagnostics on issues

```sh
uv run --script dashboard/server.py --port 8790          # real wallet
uv run --script dashboard/server.py --fake --port 8799   # fixture mode (zero real probes)
```

### Account details and source tracking

- **Detail view**: Clicking a card shows per-window utilization, limit-hit times, per-session and per-request tokens and API-equivalent cost, model and project shares, and sources. Entering monthly subscription price shows this month's API-equivalent cost multiple.
- **"Source" bar**: Splits window utilization into pre-tracking, per-machine (alias `~/.claude/cct-device-names.json`), `cct-token.sh` ledger estimate ("(장부 추정)"), and external ("그 외": web, app, outside cct). Transcriptless requests (remote, aside) appear as `<machine>[ · <tool>]` (see [dashboard/README.md](dashboard/README.md#로컬-프록시-선택)).
  - Proxy range splits response-header rises across finished requests by machine and tool weighted by API-equivalent cost (solid, measured), earlier range divides this machine's log tokens by tokens per 1% (hatched, "(추정)"). Sessions in this machine's logs count for this machine even when driven over SSH, noted only as "SSH 표시 <machine>" in session table. Accounts whose latest probe has no 5h window split by 7d and show a plan badge.
- **Session hook**: Installer registers `~/.claude/cct-session-hook.sh` in `~/.claude/settings.json` SessionStart, appending `{time, session id, label, origin}` to `~/.claude/cct-sessions.jsonl` (mode `600`, no tokens or transcripts) per `cct` session. Skip via `CCT_NO_SESSION_HOOK=1 bash install.sh`.
- **Utilization cache and collection sources**: Running sessions read statusline cache (`~/.claude/orca-usage-cache.json`, updated each Claude Code response) without probing (drops lower values for same reset time). When local proxy config exists, skips cache because start label may differ from serving account and updates from response headers even when sparse (history rows record their source as `probe`, `proxy`, or `statusline`, see [dashboard/README.md](dashboard/README.md#로컬-프록시-선택)).
- **Attribution scope and measurement limits**: Sessions launched with `cct` on this machine and proxied requests (remote included) attribute by account. Usage outside the proxy such as web or app shows up only as utilization. 1% header steps carry up to 1%p fractional error per boundary, and any proxy request in a rise interval absorbs outside usage in that interval (external only when 0 finished requests).

### Project names and source tables

- **Path grouping**: Detail "by project" and session table group by full path into readable names. Subfolders fold into repo or workspace, distinct repos with same leaf stay separate, and bot or workspace sessions keep attribution after folder changes.
- **Orca integration**: Reads `~/.orca` (`--orca-dir`) read-only for bot names, task names, and calling bots, saving seen names in DB so deleted bots show "(지워짐)". Without Orca, names come from paths alone. Full folder paths stay in the local DB (`600`) and are not sent in responses.
- **Requests without a transcript**: Proxied requests count for calling (or parent) session's project, and transcriptless `claude -p` adds "헤드리스" to calling bot or workspace name.
- **Source tables**: Older requests whose session is unknown use `~/.local/share/cct-attribution/<name>/attribution.jsonl` (`--sources-dir`) when present to show source and calling bot with separate evidence grades (실측 measured, 추정 estimated, 모름 unknown), otherwise "대화 기록 없음" and tool name. One request per line (`key` = `r:<request-id>`, `source`, `source_name`, `grade`, `bot`, `bot_grade`).

### Outside service logs

Outside services using a cct token (such as a memory server's claude CLI) can attribute to that account with real token counts and appear as `<name> · 서비스` in the "source" bar when writing both files below under `~/.claude/cct-services/<name>/` (`<name>` `[a-z0-9_-]{1,32}`, dirs `700`, files `600`, override `--services-dir`).

- **`projects/**/*.jsonl`**: Claude Code transcript format allowing only top-level `type`, `timestamp`, `sessionId`, `requestId`, `uuid`, `isApiErrorMessage`, `error`, `model`, `costUSD`, `cwd`, `gitBranch`, `quotaLimits` (`rateLimitType`, `resetsAt`), plus `message.id`, `message.model`, `message.usage`. Exclude body fields (`content`, `toolUseResult`, `aiTitle`), preserve line order, and produce deterministic copies.
- **`sessions.jsonl`**: Format `{"ts":<epoch>,"session_id":"<ID>","label":"<label>","origin":"svc:<name>"}`, dropping lines whose `origin` differs from folder name. Label uses `assign.jsonl` (at session start), falling back to `cct label-of`.

### Service account assignment

When a service creates `<name>/auth/` (dir `700`, never created by cct), assign an account via `cct svc-use <name> <label>` or dashboard top `<name>: <label>` button (edit mode).

- **`auth/token` (`600`)**: Writes chosen setup-token as one line to temp `.token.XXXXXX` in same dir and replaces atomically with `mv`. Service reads it per call, and `--clear` removes it to restore service default.
- **`assign.jsonl` (`600`)**: Appends `{"ts":<epoch>,"label":"<label>"}` on assign and `{"ts":<epoch>,"label":null}` on clear (no tokens, for session attribution).
- **Status checks and principles**: `cct svc-ls` compares `auth/token` to wallet and shows `ok` (match), `unmatched` (mismatch), or `unset`. `cct add` does not auto-update it, so reassign on `unmatched`, and cct never auto-switches on utilization.
- **429 fallback (optional, off by default)**: `cct svc-fallback <name> on` (or button menu "429 때 폴백 순서 적용") creates `<name>/fallback` (`600`, `on <epoch turned on>`). Service detects 429 and watcher calls `cct svc-429 <name> <label> <429 time>`.
  - Acts only for current assignment (matches last label, token equals `auth/token`, 429 at least 30s after both assignment and fallback enable), records block in shared cct fallback blocks (1 background probe extends to reset), switches `auth/token` to next account, and appends `{"ts","label","reason":"rate_limit","from":"<failed label>"}` to `assign.jsonl`. Stays put if all blocked, never auto-reverts after reset.
- **Serialization and record rules**: Assign, toggle, and fallback switch serialize on one cct fallback lock (one service folder is assumed to be used with one wallet). Human `cct-sessions.jsonl` wins on duplicate session ID, service logs never move "tracking started" earlier, and symlinks are never followed.
- **Known limits**: 429 within 30s of assignment is ignored (possible old-token call), while an old-token 429 after 30s can trigger one extra switch. Service's own fallback (such as another LLM) may briefly handle requests right after switching, and large clock skew can misclassify.
  - Detail view inspects only service sessions started no earlier than one day before the query range (assumed to be one short call each). Labels renamed via `cct rename` are not followed (same as `cct-sessions.jsonl`).

### Security, probe cost, and screenshots

Binds to `127.0.0.1` and is read-first by default, never showing tokens on screen, in responses, or in logs. Usage queries are real API calls consuming small quota, while recently proxied accounts reuse response headers without probing. Every screenshot is a fixture (`--fake`) demo with neutral labels. See [dashboard/README.md](dashboard/README.md) for layout, probe cost, always-on setup, and GPT, Grok, and Antigravity caveats.

<details>
<summary>400px mobile and edit mode</summary>

![400px mobile](dashboard/screenshots/mobile-400.png)

![Edit mode](dashboard/screenshots/write-mode-1400.png)

</details>

## Portability and the OSS boundary

Real credentials live only outside the repo in `~/.claude/tokens.env` (or `CCT_ENV_FILE`). The public repo contains no real wallet and cloning grants no access. `.gitignore` and global ignore only reduce accidents, not a security boundary, so keeping credentials out of Git is the user's responsibility.

Move the wallet via an encrypted channel such as a password manager's secure file transfer.

```sh
mkdir -p ~/.claude
# restore tokens.env from the password manager to ~/.claude/tokens.env
chmod 600 ~/.claude/tokens.env
cct doctor
```

Never move via plaintext cloud sync, chat, email, or Git commits. Format is one `CCT_TOKEN_<LABEL>=<SETUP_TOKEN>` per line (`<SETUP_TOKEN>` is a placeholder).

## Storage, backup, and locking

- **Atomic replacement and backup**: `add`, `rm`, and `rename` write a mode `600` temp file in the same dir and swap via `mv`. Before changing an existing wallet, cct creates mode `600` `tokens.env.bak`. Only one backup is kept, so archive long-term copies in encrypted storage.
- **Lock serialization (`tokens.env.lock/`)**: Serializes concurrent writes. Always busy while a valid owner PID is alive regardless of epoch age. The next mutation can reclaim it only when owner format is valid, PID is dead, and owner still matches on removal. Epoch is diagnostic only (not timeout or reclaim condition), and `cct doctor` reports without modifying.
- **Transactions and rollback**: Removing or renaming the active account updates wallet and active file in one transaction, rolling back from verified backup if active-file write fails.

On wallet damage, confirm all cct write operations stopped, then restore the backup.

```sh
cp ~/.claude/tokens.env.bak ~/.claude/tokens.env
chmod 600 ~/.claude/tokens.env
cct doctor
```

## Threat model and operational security

- **Token sensitivity**: Treat setup-token like a password. Revoke or reissue exposed tokens and replace with `cct add <label>`.
- **Plaintext storage and disk encryption**: Plaintext for portability. Mode `600` limits only ordinary local users (not admins, malware, compromised accounts, or disk theft), so pair with at-rest encryption (macOS FileVault, Linux full-disk encryption, Windows BitLocker).
- **Backup protection**: `tokens.env.bak` is equally sensitive, protect it the same in backups, snapshots, and diagnostics.
- **Outside service token copy**: `~/.claude/cct-services/<name>/auth/token` is a second plaintext copy read by the service (such as a container). Protect like the wallet and remove with `cct svc-use <name> --clear` when unused.
- **Remote proxies and `device_key`**: Remote proxies hold tokens in memory only (never on disk). `device_key` is the key to receive the token set from the master, so protect it like the wallet, and if leaked run `cct proxy unpair <machine>` and reissue received tokens. Master binds only to `127.0.0.1` and exposes via `tailscale serve --tcp` only (never Funnel).
- **WSL2 storage location**: Store in Linux home `~/.claude` (avoid `/mnt/c`, where `chmod 600` can weaken).
- **Preventing token exposure**: Keep tokens off shared PCs, public CI, shell traces (`set -x`), process args, and logs. `status` and `doctor` never print or network-check tokens.
- **Expiry and server-side revocation**: Normal operational events. cct stores no OAuth refresh state and does not reauthenticate automatically, so reissue setup-token.

## Out of scope by design

- **Excluded roles**: Not an OAuth refresh service, orchestrator, load balancer, or GUI
- **Local proxy role**: Optional, shares only user-chosen global account
- **No automatic account selection**: No utilization-based selection, applies user fallback order only on 429
- **No required dependencies**: No macOS Keychain or separate runtime

## Tests

Tests use no network. Shell tests run in a `mktemp` HOME with fake `claude`, and dashboard tests run in fixture mode (zero real calls).

```sh
shellcheck cct.sh install.sh tests/cct_test.sh cct-token.sh cct-session-hook.sh cct-fallback.sh cct-call.sh
zsh -n cct.sh
bash tests/cct_test.sh all                     # all shell behavior
uv run --with pytest pytest dashboard/tests -q # dashboard server and screen
uv run --with pytest pytest tests/proxy_test.py -q   # local proxy (fake upstream, loopback only)
uv run --with pytest pytest tests/repo_test.py -q    # repo rules (docs and lists agree, nothing private)
```

- **Pass status (2026-12-07, macOS)**: 1,391 of 1,392 shell, 171 dashboard, and 19 proxy tests pass (1 failure is an existing `runtime` check where login shell changes PATH)
- **Windows check**: Task Scheduler registration is checked on real machines only, not in CI
- **CI runs**: `.github/workflows/test.yml` runs static checks and the shell, proxy and dashboard tests on macOS and Ubuntu per push and PR
- **Partial runs**: Pass a suite name such as `bash tests/cct_test.sh install`

## Decisions and trade-offs

- **The dashboard calls cct directly**: `dashboard/server.py` sources `cct.sh` in a shell instead of reimplementing wallet parsing or usage reads in Python, trading one shell process per call for single query logic.
- **The dashboard's memory is a throwaway copy (2026-12-29)**: Totals are computed in memory from the DB. Re-reads only changed entries and drops and reloads all on any possible drift, with no summary table in the DB that could drift, at the cost of a 2 to 4 second first read after restart.
- **In-session utilization comes from the statusline cache (2026-09-25)**: Setup-tokens cannot call the usage API, so Claude Code's cache links to accounts via session-hook records.
- **The fallback helper is attached only through `--settings` (2026-11-27)**: `~/.claude/settings.json` would affect claude outside cct, and Claude Code uses only the last `--settings`, so cct merges user settings into one file.
- **Automatic switching only on a 429 (2026-11-27)**: Follows prompt-cache preservation ([Account fallback](#account-fallback)), and 401 never runs StopFailure (step 0 measurement), so 401 uses forced switch.
- **The helper waits 3 seconds after its first call, with a TTL of 0 (2026-11-27)**: On 429, Claude Code skips helper re-call and uses the background re-call value on the next request. TTL 0 runs a background call every request, reading the hook's new account 3s later so the first retry switches (initial 1000 ms TTL skipped calls within 1s and retried old account, measured).
  - Trade-off: forced switch applies from second request, and every request runs a 3s background helper (non-blocking).
- **A local proxy per machine with the Mac master as single decision point (2026-12-07)**: Quota is shared across machines, so per-machine selection splits UI from actual quota (observed on independent per-machine proxies). Only master picks global account and remotes only receive it.
  - Remote memory-only tokens mean a remote restarting without master cannot serve (same as ssh `cct-token.sh`). Matching transcript `requestId` and upstream `request-id` (measured) attributes per message.
- **"Source" is the executing machine and proxy-covered time is measured from utilization rises (2026-12-08)**: `SSH_CONNECTION` is inherited by daemons started from SSH (Orca server), counting Mac sessions as SSH, and a tmux session over SSH and an inheriting daemon both have a new pty and the same value, so hooks cannot distinguish them. SSH origin appears only as a session-table note.
  - Proxy range splits response-header rises by API-equivalent cost (1h cache-write price) instead of tokens-per-1% (observation time is log time minus response time, equal or lower concurrent late headers ignored, new reset starts new window). On one account (41 rises, 8 groups of 5), "weight per 1%" CV was 0.26 for raw tokens (97% cache reads at 0.1x) vs 0.11-0.14 for cost.
- **Not shipped as a Claude Code plugin (2026-09-25)**: Must modify shell startup files and env vars before claude starts, incompatible with the plugin model.

## Related projects

- [smartthink](https://github.com/Bkankim/smartthink): Claude Code plugin arming a session with only the mental-model references your task needs (install from [bkankim-plugins](https://github.com/Bkankim/bkankim-plugins) marketplace)

## License

MIT - [LICENSE](LICENSE)
