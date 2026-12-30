# cct - Portable Claude Account Wallet

[한국어](README.md) - **English**

[![cct dashboard](dashboard/screenshots/desktop-1400.png)](#dashboard-optional)

<sub>The optional [local dashboard](#dashboard-optional) screen. This is a fixture-mode demo with neutral fixture labels. cct itself is a shell tool.</sub>

cct is a shell tool that registers long-lived tokens for multiple Claude accounts in a local wallet and lets you select one explicitly with `cct <label>` when you need it.<br>
Authenticate each account once with `claude setup-token` and store the token in the wallet.<br>
Move the wallet securely to use Claude Code in a new environment without repeating browser OAuth login for each account.

**Works on macOS, Linux, and WSL2.**<br>
It is not a proxy, orchestrator, or load balancer.<br>
You choose both the starting account and the fallback order used when a 429 (usage limit) occurs ([Account fallback](#account-fallback)).

## Install

Review the script before installation.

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

The installer performs the following steps.

- **Script installation**: Installs `cct.sh` at `~/.claude/cct.sh` and the fallback helper `cct-fallback.sh` next to it with mode `700` (installed before the launcher).
- **Shell integration**: Adds a `source` line to each of `~/.zshrc` and `~/.bashrc` that already exists. If your current shell's startup file does not exist, the installer creates it and adds the line.
- **Wallet template**: Creates a mode-`600` wallet template only when no wallet exists.
- **Existing files preserved**: Reinstalling does not overwrite an existing `tokens.env`, backup, active label, or in-progress lock and temporary files.
- **Git ignore preserved**: Keeps your existing configuration and appends only the required entries.

## Quick start

Authenticate each account once in a trusted environment and register its setup-token.

```sh
claude auth login --claudeai  # confirm the account shown in the browser
claude setup-token            # copy the issued value
cct add work                  # paste it into the hidden prompt

cct work                      # explicitly select and launch the work account
cct personal                  # switch to the personal account
```

`setup-token` is the current mechanism for long-lived use, but it does not guarantee a fixed lifetime or permanence.<br>
Observed lifetime and provider policy can change.<br>
If a token expires, is revoked, or policy changes, issue a new token for that account and replace it with `cct add <label>`.

## Commands

| Command | Behavior |
|---|---|
| `cct [claude args...]` | Launch the active label, or `CCT_DEFAULT_LABEL` (default `main`) when none is active |
| `cct <label> [claude args...]` | Launch that account and forward all Claude arguments |
| `cct run <label> [claude args...]` | Launch a reserved label such as `rm` without conflict |
| `cct use <label>` | Switch the active label without launching claude (when this machine is the local proxy master, also switches the global account on every machine and running sessions in helper mode; in that case, refuses a blocked account) |
| `cct active` | Show the current active label |
| `cct refresh` | Apply an active-label switch made in another terminal to this shell |
| `cct off` | Clear active state and cct auth variables from this shell |
| `cct ls` / `cct list` | List registered accounts (no token values shown) |
| `cct add <label>` | Register or replace a setup-token (hidden input) |
| `cct rm <label> [--force]` | Remove an account after a `[y/N]` prompt |
| `cct rename <old> <new>` | Rename a label while keeping its token |
| `cct status` | Show wallet path, mode, account count, active and default labels, and Claude version (offline) |
| `cct doctor` | Diagnose wallet, permissions, backup, lock, and shell as `PASS/WARN/FAIL` (offline) |
| `cct check [label]` | Validate tokens with a real call |
| `cct fp [label]` / `cct who [label]` | Detect duplicate accounts from real-call fingerprints |
| `cct usage [--json] [label\|--all]` | Query subscription 5h, 7d, and 7f utilization and reset times (probe: about 33 tokens; `--json` prints one JSON line per label as NDJSON) |
| `cct label-of < token` | Print only the wallet label matching the token on stdin (offline; used to attribute outside service logs to an account) |
| `cct svc-use <service> <label\|--clear>` | Set or clear the account an outside service uses (offline; see the `auth/` convention under "Service account assignment" below) |
| `cct svc-ls [--json]` | List services that accept an account, their assigned label, state (`ok`, `unmatched`, `unset`), and 429 fallback status (offline) |
| `cct svc-fallback <service> on\|off` | Enable or disable switching a service along the cct fallback order on a 429 (offline, off by default) |
| `cct svc-429 <service> <label> <epoch>` | Handle a 429 reported by a service watcher; moves along the fallback order when fallback is on and the report belongs to the current assignment (one probe) |
| `cct fallback [--json]` | Show fallback order (included, excluded, blocked with release time) and running sessions launched by cct (offline) |
| `cct fallback order <label>... \| --reset` | Include only the given labels in order and exclude the rest; `--reset` includes all accounts in name order |
| `cct fallback switch <label> <run-id>... \| --all` | Force running sessions onto that account (breaks existing prompt cache reuse) |
| `cct fallback unblock <label>` | Clear an account block |
| `cct proxy [state [--json]]` | Show local proxy and global account state (optional feature, offline) |
| `cct proxy use <label>` | Perform the same switch as `cct use` (writes global state even without a proxy config; skips saving the active label when `CCT_STICKY=0`) |
| `cct proxy pair <machine> --master <URL> --out <file>` / `unpair <machine>` / `devices [--json]` | Issue, revoke, and list remote machine keys |
| `cct proxy install` / `uninstall` | Register or remove this machine's proxy service (macOS launchd, Linux systemd user) |
| `cct proxy restart` | Hand over the proxy to new code without interrupting requests in flight (macOS, Linux) |
| `cct proxy history [lines]` | Show global account switch history (JSONL, default 20 lines, newest last) |
| `cct help` | Show built-in help |

Labels allow lowercase ASCII letters, digits, and underscores only: `[a-z0-9_][a-z0-9_]*`.<br>
Subcommand names (including `fallback` and `proxy`) cannot be registered as new labels.<br>
Launch a `fallback` or `proxy` label registered earlier with `cct run <label>`.

### Exit codes

There are three default exit codes.

- `0`: Success
- `1`: Runtime failure (missing account or token, cancellation, storage failure, invalid token, `fallback switch` to a blocked account, run skipped because it is not running)
- `2`: Usage or label-format error (including unknown or duplicate labels in `fallback order`)

Command-specific exceptions are as follows.

| Command | Exit codes and conditions |
|---|---|
| `cct`, `cct <label>`, `cct run` | Return claude's own exit code |
| `cct doctor` | `1` when any FAIL exists |
| `cct check` | `2` when the token is missing or 0 accounts are registered; `1` if any label fails in all-label mode |
| `cct fp`, `cct who`, `cct usage` | Report a missing token or failed probe in output only and return `0` |
| `cct label-of` | `0` on match, `1` on no match (including missing or empty wallet), `2` on usage error, `3` when the wallet cannot be read (symlink or not a regular file) |
| `cct svc-use` | `0` on success, `1` on failure (no token for the label, service has no `auth/` or it is a symlink, write failed, fallback lock is busy), `2` on usage or format error |
| `cct svc-fallback` | `0` on success, `1` on failure (same as `cct svc-use`, including when the target is not a regular file), `2` on usage or format error |
| `cct svc-429` | `0` when handled (switched, stayed, off, ignored), `1` on failure (unreadable wallet, lock failed, blocked record failed, token or assignment write failed), `2` on usage or format error |
| `cct use`, `cct proxy use` | `0` on success or when that account is already global, `1` on failure (no token, blocked account on the proxy master, lock or write failed, `CCT_STICKY=0` for `cct use`), `2` on format error |
| `cct proxy pair`, `unpair`, `install` | `1` when `--out` already exists (`pair`), for an unknown machine (`unpair`), or when uv is not found or service registration fails (`install`) |

### Defaults and environment variables

`cct <label>` enables the following behaviors by default. Change each with an environment variable.

| Variable | Default | Effect |
|---|---|---|
| `CCT_STICKY` | `1` | Save the selected account in the current shell and active file (mode `600`) so subsequent `claude` runs and new terminals keep using it (`0` skips saving) |
| `CCT_ACTIVE_FILE` | `cct-active` next to `tokens.env` | Active-label file path |
| `CCT_DEFAULT_LABEL` | `main` | Label used when no label is active |
| `CCT_SKIP_PERMS` | `1` | Launch claude with `--dangerously-skip-permissions` |
| `CCT_CLAUDE_FLAGS` | none | Extra flags passed to claude (space-separated) |
| `CCT_DISABLE_WEB_FEATURES` | `1` | Block nonessential web calls such as Advisor and error reporting (auto-update and feature-flag evaluation keep working) |
| `CCT_FIX_ONBOARDING` | `1` | Fix `hasCompletedOnboarding` in the Claude config so env-token launches skip the login wizard (leaves missing, symlinked, or malformed JSON files untouched and preserves file mode) |
| `CCT_GJC_WARN` | `1` | Warn only (never delete) when gjc's stored anthropic credentials would override the env token |
| `CCT_FALLBACK_SCRIPT` | `~/.claude/cct-fallback.sh` | Fallback helper path (warns once and launches directly without fallback if missing or not executable) |
| `CLAUDE_CODE_API_KEY_HELPER_TTL_MS` | `0` (for claude launched by cct only) | Claude Code helper re-call interval (`0` re-calls in the background on every request; warns at launch when above `0`) |
| `CCT_FALLBACK_DEBUG` | `0` | Write labels, times, and reasons only (no tokens) to `<wallet>.fallback/debug.log` when set to `1` |
| `CCT_TOKEN_LOG` | `cct-token-log.jsonl` next to the wallet | Path of the `cct-token.sh` ledger (`off` disables logging; rotates once to `.1` past 5MB) |
| `CCT_PROXY` | `1` | Ignore the local proxy even when present when set to `0` (direct + helper) |
| `CCT_PROXY_CONFIG` | `~/.claude/cct-proxy.json` | Local proxy config path (disables all proxy behavior when missing) |

Detailed behavior for environment variables and integrated tools is as follows.

- **Open terminals**: Already-open terminals do not automatically follow a switch made in another terminal. Run `cct refresh` in that shell.
- **Helper TTL warning**: If `CLAUDE_CODE_API_KEY_HELPER_TTL_MS` is above `0`, a retry after a 429 can still go to the old account, so cct warns at launch.
- **Shared environment variables**: When applying or clearing an account, cct exports and unsets `ANTHROPIC_OAUTH_TOKEN` alongside `CLAUDE_CODE_OAUTH_TOKEN`. Other env-inheriting tools (gjc, aside, and similar tools) follow the active account.
- **Web-blocking variables**: `DISABLE_ERROR_REPORTING` and related flags use generic names. If you set them yourself, `cct off`, `cct rm` of the active account, `cct refresh` with no active label, and opt-out clear them in that shell. `cct <label>` overwrites them with `1`.
- **`DISABLE_TELEMETRY` and auto-update**: cct does not export `DISABLE_TELEMETRY`.
  - Every path that applies the active account to the current shell (shell startup, `cct <label>`, `cct use`, `cct refresh`, `cct add` of the active label) clears it, and `CCT_STICKY=0` removes it from the child claude only.
  - Claude Code 2.1.330 reads this variable as "feature-flag evaluation is off", uses default flag values, and blocks taking over a session started remotely.
  - To disable it for one run, prefix claude directly: `DISABLE_TELEMETRY=1 claude ...` (2026-11-23).
  - To disable auto-update, set `DISABLE_AUTOUPDATER=1` yourself. cct never reads or writes it.
- **Command-valued secret tools (`~/.claude/cct-token.sh`)**: For tools that take command-valued secrets instead of inheriting env, use `~/.claude/cct-token.sh` (mode `700`), installed by the installer.
  - It prints the active account's setup-token to stdout only, and exits non-zero with no output when no active account or token exists.
  - Example: `"apiKey": "!<home>/.claude/cct-token.sh"` in aside's `models.json` follows the active account at call time.
  - Each time it hands out a token, it appends one line to `cct-token-log.jsonl` next to the wallet (mode `600`) with time, label, origin (`local` or `ssh:<client IP>`), and the calling program's name. It never writes token values.
  - The dashboard uses this ledger to estimate usage outside cct per source.
  - aside fetches a token when a session starts and again for its post-session memory pass, not on later turns of the same session (measured 2026-11-29). The ledger indicates when a source was active, not how many requests it made.

## Account fallback

When a Claude Code session launched by cct receives a 429 (usage limit) on its current account, it moves to the next account in the fallback order without closing the session. There is no on/off switch.

- **Trigger**: Only a 429 triggers an automatic switch. Switching accounts breaks the prompt cache, so a running session does not move when a reset time passes, an earlier account frees up, or utilization is high. A 401 (revoked token) does not trigger an automatic switch either.
- **Next account**: cct checks from the top of the current fallback order and picks the first account that is included, not blocked, has a token, and has a different token from the failed account. If every candidate is blocked, the session stays on its current account.
- **Fallback order**: There is one fallback order.
  - By default it includes every account in the wallet in label name order, and the first run freezes that list into a file.
  - An account added later with `cct add` is appended at the end.
  - Exclude or reorder accounts with `cct fallback order` or the dashboard's "fallback settings".
  - Changing the order does not move running sessions right away; each session reads the current order at its next 429.
- **Blocks**: The account that received a 429 is recorded as blocked for 30 minutes.
  - One background `cct usage --json` probe extends the block to the rejected window's reset time (the 7d reset when only the premium model is limited).
  - If the premium probe returns 200, the 7d window status is present, and nothing is rejected, cct clears the block.
  - If the probe fails or the 7d window is missing, the block stays and ends at its 30-minute expiry.
  - Replace the token with `cct add` or run `cct fallback unblock` to clear a block manually.
  - If the start label is blocked, cct warns and starts on the first usable account in the fallback order.
- **Forced switch**: `cct fallback switch <label> <run-id>...|--all` or "force switch" on the dashboard's active card moves running sessions to the account you choose. The first request after marking goes to the old account, and the new account takes over from the second request.
- **Resume**: Launching `cct --resume <session-id>` (or `--resume=<id>`, `-r <id>`) without a label starts on that session's last account from `cct-sessions.jsonl`. This restore applies to that launch only and leaves the active account and shell environment unchanged. An explicit label wins, and `-c` or `--resume` without an ID does not restore.
- **Scope**: State is tracked per cct launch (run). One run switching does not move another. claude started outside cct and child tools started inside a session (`claude -p`, gjc, aside) keep the start account.

### How it works and state files

When cct launches claude, it attaches `apiKeyHelper` (`cct-fallback.sh helper`) and a `StopFailure` hook (`cct-fallback.sh stopfail`) through `--settings`. It adds nothing to `~/.claude/settings.json`.

- **Merging user settings**: If you pass `--settings` yourself (as an argument or in `CCT_CLAUDE_FLAGS`, as a JSON string or file path), cct merges it into one file. If your settings already define `apiKeyHelper`, cct warns and follows yours without fallback.
- **Process-only values**: The run ID (`CCT_RUN_ID`), wallet path, and helper TTL go to the claude process only and are never exported into your shell.

State lives next to the wallet file in `<wallet>.fallback/` (directory `700`, files `600`). No state file contains a token value. Dead run files are cleaned up a day later when `cct <label>` or `cct fallback` runs.

| File | Stored data |
|---|---|
| `order` | One label per line; `-label` for excluded accounts |
| `blocked` | Label, release time, reason, record time, token fingerprint (first 12 hex of sha256), record ID |
| `renames` | Rename records so `--resume` follows an old label name to its new name |
| `runs/<run-id>` | Current account, switch history, claude PID, folder |
| `runs/<run-id>.settings.json` | Settings file passed to claude with `--settings` (avoids putting values such as a user `env` block in argv and the process list) |

### Known limits of fallback

- Sessions started before updating cct have no fallback. Reopen them once with `cct --resume <id>`.
- The turn that received the 429 ends as failed. Sending again goes to the new account.
- A forced switch sends the first request after marking to the old account.
- A 401 (revoked token) does not switch automatically. Claude Code keeps calling the helper with growing intervals, so move the session with a forced switch.
- If a 429 and a forced switch happen within a few seconds, cct can blame the wrong account and switch once more (the probe corrects the block).
- In helper mode, the start screen shows "API Usage Billing". Requests still follow subscription limits (429).
- Helper re-call behavior is undocumented in Claude Code (measured on 2.1.332, [docs/fallback-spike.md](docs/fallback-spike.md)). A version change can alter how well the 3-second delay works.

## Local proxy (optional)

This optional feature lets runtimes on multiple machines share one global account.<br>
When you switch with the dashboard's "이 계정으로 전환" or `cct use <label>`, every runtime going through the proxy (on the Mac and on other machines) uses that account from its next request without restarting sessions.<br>
Without it installed, all behaviors below stay off and cct uses the "Account fallback" mode above (direct + helper).

```sh
cct proxy install                  # register the master + local proxy on this Mac (launchd, KeepAlive)
cct use work                       # switch the active account and the global account on every machine (cct proxy use does the same)
cct proxy state                    # global account, version, and per-machine applied state
```

### Layout and account switching

- **Layout**: Each machine runs `cct-proxy.py` (standard library only, `uv run --script`) on `127.0.0.1:8781`. Runtimes point `ANTHROPIC_BASE_URL` at their own machine's proxy. The proxy replaces only the incoming `Authorization` header with the global account's token, forwards to `api.anthropic.com`, and streams the response through as it arrives.
- **Master**: The Mac's proxy doubles as the master (`127.0.0.1:8782`).
  - The current global account lives in one place: `<wallet>.fallback/proxy` (epoch, version, label).
  - Remote proxies hold a long-poll to the master, receive the label and token set, and keep them in memory only.
  - When the master is unavailable (the Mac is asleep), remote proxies keep running on the last account, and only switching stops.
- **Unified switch path**: `cct use`, `cct proxy use`, the dashboard card's "이 계정으로 전환", and the proxy bar menu all perform the same switch.
  - Under one fallback lock, cct updates the global account (`version+1`, reason `use`), marks running helper-mode sessions (started while the proxy was down) for a forced switch, and then writes the active label.
  - A blocked account changes nothing.
  - This machine counts as the master when the config file exists and `"master"` is `"local"` or missing (the same default as `cct-proxy.py`).
  - On remote machines and machines without the proxy, only the active label changes.
  - If the proxy process is down, cct still writes the state file (the proxy uses that account when it restarts) and reports that the proxy is down.
  - The command responds after the proxy applies the new account, so any request started after the response uses it.
  - The wait ends after about 5 seconds; if the proxy or another connected machine has not applied the change by then, cct reports it (exit code stays `0`).
  - Launching `cct <label>` does not move the global account, so frequent script or service calls do not flap the account.
- **Automatic 429 switch and manual switch priority**:
  - If the proxy receives a 429 before sending anything to the client, it resends the same request on the next account in the fallback order (the turn does not fail).
  - It reports the 429 to the master, which records the block (same record and probe as fallback above) and moves every machine's global account to the next account.
  - If the global account already changed while the request was in flight, the proxy resends on that account instead of the fallback order so a late 429 does not displace the account you just chose.
  - Only a 429 whose `anthropic-ratelimit-unified-*-status` header is `rejected` counts as account quota exhaustion.
  - A 429 with no quota headers (for example, upstream rejecting an OAuth request without the Claude Code identity with `rate_limit_error`) is returned unchanged, with no block and no switch.
  - A late 429 report for the previous account after a manual switch blocks only that account and does not move the global account.
  - A 429 for the newly chosen account reported with a pre-switch version is dropped. The fallback order applies from the next 429 onward.

### Auth, execution, and remote machines

- **Incoming auth**: The proxy accepts only a wallet token (including old tokens for 24 hours after a replacement) or that machine's `client_key`. It forwards `sk-ant-api…` API keys unchanged (billed to the key owner). Anything else receives 401.
- **Pinned pass-through**: Using `http://127.0.0.1:8781/_cct/pass` as the base URL forwards the incoming wallet token unchanged. Services assigned an account with `cct svc-use` use this path to keep their assigned account and ignore global switches.
- **cct integration**:
  - When the proxy healthz responds, `cct` and `cct <label>` pass `ANTHROPIC_BASE_URL` to claude and attach no helper (the account is the global account).
  - When healthz does not respond, they start directly with the helper.
  - Paths that apply the active account to the shell (shell startup, `cct use`, `cct refresh`) also export `ANTHROPIC_BASE_URL` while the proxy is up, so claude, gjc, and `claude -p` launched from that shell also use the proxy.
  - When clearing, cct removes only the value it set (the value matching the `CCT_PROXY_URL` marker).
- **Remote machines**:
  - On the Mac, run `cct proxy pair <machine> --master http://<mac tailnet name>:8782 --out <file>` to create a config with a machine key and `client_key`, then copy it to `~/.claude/cct-proxy.json` on the remote machine.
  - On the Mac, expose the master to the tailnet with `tailscale serve --bg --tcp=8782 tcp://127.0.0.1:8782`.
  - On Windows, register the task with `uv run --script cct-proxy.py install-task` (starts at logon and restarts if it exits).
  - Remote runtimes use `client_key` as the API key and `http://127.0.0.1:8781` as the base URL.
- **Interrupted requests**: A request cut off while its body is being sent is not forwarded (400). The same applies if no body bytes arrive for 30 seconds or the full body takes over 10 minutes. If the client disconnects at the start of the response, the proxy reads only up to the first event carrying input usage (or the rest of a non-streaming body, up to 30 seconds), logs it, and closes the upstream connection.
- **Restart and disabling**:
  - `cct proxy restart` starts a temporary process on the new code to take new requests, lets the old process finish in-flight requests (up to 30 minutes), waits for the service manager to restart the service, and then stops the temporary process.
  - If the running version does not support this handover (no `drain` in healthz `caps`), it changes nothing and exits `1` (not available on Windows).
  - `launchctl kickstart -k` and `systemctl restart` also wait for in-flight requests, but cut them off once the service manager timeout expires (20 seconds by default for launchd) and refuse new requests meanwhile.
  - Disable the proxy with `cct proxy uninstall` (removes the service and keeps the config as `.bak`). To disable it in one shell only, run `export CCT_PROXY=0` followed by `cct refresh`.

### Logs and parent session

- **Request log (`~/.claude/cct-proxy-log.jsonl`, mode `600`)**:
  - Records time, label, token fingerprint, machine, path (no query), request-id, model, usage (cache writes as total and the 1-hour part), response utilization headers, response time, client kind, and the session ID (`sid`) and parent session ID (`parent`) sent by Claude Code. It never writes token values or bodies.
  - Client kind records only a short value extracted from request headers; raw user agent strings and versions are never written.
    - Claude Code (`User-Agent: claude-cli/<version> (external, <entrypoint>)` plus `x-claude-code-session-id`): `cc:<entrypoint>` (`cli`, `sdk-cli` = `claude -p`, `orca`, and similar values)
    - Tools that copy the Claude CLI user agent without a session header (measured for gjc; Aside headers were not measured): `cc-compat`
    - Other clients: first product name in the user agent
  - Remote lines are collected on the master.
  - The dashboard matches this log to conversation logs by request-id so each message counts for the account and machine that served it. Requests without a local conversation log (remote machines, aside, and similar tools) appear as a `<machine>[ · <tool>]` share.
  - When a proxy config is present, the statusline cache is not used and utilization updates come from response headers (even when requests are sparse).
- **Request failure reasons**: Failed request lines also record the error kind (`err`). Error message text is never written.
  - Upstream connection failure: `connect:<exception name>`
  - Upstream connection dropped mid-response: `upstream_closed:<exception name>`
  - Caller disconnected: `client_closed`
  - Other errors: error type returned by the API (`overloaded_error` and similar types)
  - The dashboard's `전역` (global-account) menu lists failures from the last 24 hours by kind (`client_closed` is excluded because it is not a failure).
- **Service log**: `~/Library/Logs/cct-proxy.log` on macOS and the journal on Linux (the temporary restart process writes `<config>.standby.log`) record start and stop events (PID, code fingerprint `build`), global account change times and reasons, and unexpected exceptions, all with timestamps. Client disconnects are not logged here and appear only as `client_closed` in the request log.
- **Switch history**: Every global account change appends a line to `<wallet>.fallback/switches.jsonl` (mode `600`, last 1000 lines) with time, labels before and after, reason (`use`, `rate_limit`, `wallet`, `init`), and initiator (`cli`, `session` with its session ID when switched inside a claude session, `dashboard`, or `proxy` for a reported 429). Read it with `cct proxy history`.
- **Parent session tracking**: A `claude -p` launched from a claude session's Bash may keep no transcript (`--no-session-persistence`), making its caller unknown.
  - The session hook sets the base URL in that session's Bash environment to `http://127.0.0.1:8781/_cct/from/<session id>` (`CLAUDE_ENV_FILE`).
  - The proxy strips that prefix, writes it only to `parent` in the request log, and sends the original path upstream.
  - Direct calls do not use this URL, so the marker never leaves the machine, and `ANTHROPIC_CUSTOM_HEADERS` is untouched.
  - cct adds this prefix only in sessions using the local proxy URL set by cct, and only when the running proxy reports `from` in healthz `caps`.
  - Limits: calls outside Bash (MCP servers, hooks) and tools that set their own base URL have no parent.

### Known limits of the proxy

- A remote proxy that restarts while the master is away has no tokens and cannot serve requests (503). It recovers as soon as the Mac returns.
- After a proxy restart, a session started with an old token from before a token replacement receives 401. Reopen the session.
- If you remove the proxy permanently after opening a shell, plain `claude` in that shell fails to connect. Run `cct refresh` or open a new shell.
- The Linux systemd proxy service has not been measured on a real machine.
- Runtimes a switch does not reach are services pinned with `cct svc-use` (they keep their assigned account) and tools that already hold a token without going through the proxy (gjc, `claude -p`, and similar tools started from a shell opened before the proxy or with `CCT_PROXY=0`; they update after `cct refresh` or a restart). After a switch, the dashboard shows this notice in a toast and in the proxy bar menu.

## Dashboard (optional)

`dashboard/` contains a local web dashboard for viewing wallet state on one screen.<br>
It runs with vanilla HTML, CSS, JS, and a standard-library Python server, with no build tools and no external resources.

It displays the following information.

- Per-account 5h, 7d, and 7f utilization and reset times
- GPT, Grok, and Antigravity subscription usage
- API-equivalent cost of GPT and Antigravity requests by project and model, with the calling bot
- Combined cost across all three providers per workspace
- Local token and cost totals, plus `cct doctor` diagnostics when something is wrong

```sh
uv run --script dashboard/server.py --port 8790          # real wallet
uv run --script dashboard/server.py --fake --port 8799   # fixture mode (zero real probes)
```

### Account details and source tracking

- **Detail view**: Clicking an account card opens per-window utilization, limit-hit times, per-session and per-request tokens and API-equivalent cost, model and project breakdowns, and usage sources. Entering a monthly subscription price shows this month's API-equivalent cost as a multiple of that price.
- **"Source" bar**: The "source" bar on cards and the detail view splits a window's utilization into the share used before tracking started, per-machine shares, shares estimated from the `cct-token.sh` ledger ("장부 추정"), and external usage ("그 외": web, app, anything outside cct).
  - "Source" is the machine that ran the request (shown by its alias when `~/.claude/cct-device-names.json` defines one).
  - Where the local proxy log covers a window, each rise of the response utilization header is split across requests that finished since the previous rise, by machine and tool, in proportion to API-equivalent cost as a measured share (solid).
  - Before that range, shares are estimated from this machine's conversation-log tokens divided by tokens per 1% (hatched, "(추정)").
  - Sessions in this machine's conversation logs count for this machine even when driven over SSH; the session table only notes "SSH 표시 <machine>".
  - Plans without a 5h limit (accounts whose latest probe has no 5h window) split by the 7d window and show a plan badge on their card.
- **Session hook**: Accounts are distinguished by `~/.claude/cct-session-hook.sh`, which the installer registers under SessionStart in `~/.claude/settings.json`.
  - For every session launched through `cct`, it appends `{time, session id, label, origin}` to `~/.claude/cct-sessions.jsonl` (mode `600`). It never writes tokens or conversation content.
  - To skip registration, install with `CCT_NO_SESSION_HOOK=1 bash install.sh`.
- **Utilization cache and collection sources**:
  - For accounts with a running session, utilization reads the statusline cache Claude Code updates on every response (`~/.claude/orca-usage-cache.json`), so no probes are made.
  - When a local proxy config is present, this cache is not used (the session's start label can differ from the account that served it).
  - A cached value lower than what is already known for the same window (same reset time) is treated as stale and dropped.
  - Usage history rows record their collection source (`probe` direct query, `proxy` response headers, `statusline` cache).
- **Attribution scope and measurement limits**: Sessions launched with `cct` on this machine and requests through the local proxy (including other machines) are attributed by account; usage outside the proxy such as web or app shows up only as utilization.
  - The utilization header is in 1% steps, so a single rise carries the fractional remainder from the previous interval (at most 1 percentage point per boundary).
  - If any proxy request finished in a rise interval, usage outside the proxy (web, app) in that interval counts toward those requests.
  - Only a rise with no finished request goes to external usage.

### Project names and source tables

- **Path grouping**: The detail view's "by project" breakdown and session table group by full folder path and show a readable name. Subfolders fold into their repo or workspace, and different repos sharing a final folder name stay separate. A session started in a bot's folder or workspace keeps counting for that bot or workspace even after changing folders.
- **Orca integration**: If you use Orca (an IDE that runs multiple agents), the dashboard reads `~/.orca` (change with `--orca-dir`) read-only to show bot names, task names, and which bot started a worker. Seen names stay in the dashboard DB so a deleted bot still appears marked "(지워짐)". Without Orca, names come from paths alone, and full folder paths stay in the local DB (`600`) and are not sent in responses.
- **Requests without a transcript**: Proxied requests count for the project of the calling session (or its parent session). A `claude -p` that kept no transcript shows the calling bot or workspace name with "헤드리스" (headless).
- **Source tables**: Older requests whose session is unknown appear by source with an evidence grade (실측 measured, 추정 estimated, 모름 unknown) when a source table exists, or as "대화 기록 없음" (no transcript) with the tool name otherwise.
  - The path is `~/.local/share/cct-attribution/<name>/attribution.jsonl` (change with `--sources-dir`).
  - Each line holds one request (`key` = `r:<request-id>`, `source`, `source_name`, `grade`, `bot`, `bot_grade`).
  - The grade of the source and the grade of the calling bot appear separately.

### Outside service logs

Usage by an outside service that uses a cct account token (for example, a claude CLI launched by a memory server) can be attributed to that account with real token counts.<br>
When the service writes the two items below under `~/.claude/cct-services/<name>/` (`<name>` matches `[a-z0-9_-]{1,32}`, directories `700`, files `600`), the dashboard (path changed with `--services-dir`) reads them and shows the share as `<name> · 서비스` in the "source" bar.

- **`projects/**/*.jsonl`**: Claude Code transcript format.
  - Allowed keys are only top-level `type`, `timestamp`, `sessionId`, `requestId`, `uuid`, `isApiErrorMessage`, `error`, `model`, `costUSD`, `cwd`, `gitBranch`, `quotaLimits` (inside: `rateLimitType`, `resetsAt`), plus `message.id`, `message.model`, and `message.usage`.
  - Do not include body text (`content`, `toolUseResult`, `aiTitle`, and similar fields).
  - Keep the original line order and produce the same copy from the same source every time.
- **`sessions.jsonl`**: Format `{"ts":<epoch>,"session_id":"<ID>","label":"<label>","origin":"svc:<name>"}`.
  - Lines whose `origin` does not match their own folder name are dropped.
  - Pick the label from `assign.jsonl` below (by session start time) when present, otherwise match the token with `cct label-of`.

### Service account assignment

A service can use an account chosen in cct instead of a fixed token.<br>
When the service creates `<name>/auth/` (directory `700`), it signals that it accepts account assignment; cct never creates this folder.<br>
Choose the account with `cct svc-use <name> <label>` or the `<name>: <label>` button at the top of the dashboard (edit mode).

- **`auth/token` (`600`)**: One line containing the chosen account's setup-token. cct writes a temporary `.token.XXXXXX` in the same folder and replaces the file atomically with `mv`. The service reads this file on every call, and `--clear` removes it so the service returns to its own default.
- **`assign.jsonl` (`600`)**: Appends `{"ts":<epoch>,"label":"<label>"}` on every assignment and `{"ts":<epoch>,"label":null}` on clear. No token is written, and the service uses these records to attribute each session to the account active at that time.
- **Status checks and principles**: `cct svc-ls` matches `auth/token` against the wallet and shows `ok` (match), `unmatched` (differs from the wallet, such as after re-issuing), or `unset` (nothing assigned). Because `cct add` does not update `auth/token`, reassign when you see `unmatched`. cct never switches a service's account based on utilization.
- **429 fallback (optional, off by default)**:
  - Enabling it with `cct svc-fallback <name> on` (or "429 때 폴백 순서 따르기" in the button menu) creates `<name>/fallback` (`600`, content `on <epoch turned on>`).
  - Detecting the 429 is the service's responsibility. A service-side watcher that sees a 429 in its own logs calls `cct svc-429 <name> <label> <429 time>`.
  - cct acts only when the report belongs to the current assignment (same label as the last assignment line, that label's token equals `auth/token`, and the 429 is at least 30 seconds after both the assignment and the time fallback was turned on), recording the failed label in cct fallback blocks (shared with cct runs; one background probe extends it to the reset time).
  - cct moves `auth/token` to the next account in the fallback order and appends `{"ts","label","reason":"rate_limit","from":"<failed label>"}` to `assign.jsonl`.
  - If every candidate is blocked, the service stays on its current account. After moving to the next account, it does not automatically move back when the first account's reset time passes.
- **Serialization and record rules**:
  - Assigning, toggling fallback, and fallback switches are serialized by the single cct fallback lock. One service folder is assumed to be used with one wallet.
  - If the same session ID also appears in `cct-sessions.jsonl`, the human record wins.
  - Service records never move the "tracking started" point earlier.
  - Symlinks are not followed at any level.
- **Known limits**:
  - A 429 within 30 seconds of the start of an assignment is ignored because it may come from a call started on the old token. Conversely, a call started on the old token that logs a 429 more than 30 seconds later can trigger one extra switch.
  - Right after a switch, the service's own fallback (such as another LLM) may take requests briefly.
  - A large clock difference between the service and the host can make the check wrong.
  - The account detail view looks only at service sessions that started no earlier than one day before the query range (assuming each service session is one short call).
  - Lines written with a label later renamed via `cct rename` are not followed (the same holds for `cct-sessions.jsonl`).

### Security, probe cost, and screenshots

By default the dashboard binds to `127.0.0.1` and is read-first, and token values never appear on screen, in responses, or in logs.<br>
Usage queries are real API calls and consume a small amount of quota. An account that just went through the local proxy shows values from those response headers and is not probed again.<br>
Screen layout, probe cost, always-on setup, and GPT, Grok, and Antigravity integration and caveats are in [dashboard/README.md](dashboard/README.md).

<details>
<summary>400px mobile and edit mode</summary>

![400px mobile](dashboard/screenshots/mobile-400.png)

![Edit mode](dashboard/screenshots/write-mode-1400.png)

</details>

Every screenshot is a fixture-mode (`--fake`) demo, and the account labels are neutral fixture names.

## Portability and the OSS boundary

Real credentials live only outside the repository in `~/.claude/tokens.env` (or `CCT_ENV_FILE`).<br>
The public repository contains no real wallet, and cloning it grants access to no account.<br>
`.gitignore` and the installer's global ignore entries reduce accidents rather than act as a security boundary, so keeping credential files out of Git remains the user's responsibility.

When moving the wallet to another environment, use an encrypted channel such as a password manager's secure file transfer.

```sh
mkdir -p ~/.claude
# restore tokens.env from the password manager to ~/.claude/tokens.env
chmod 600 ~/.claude/tokens.env
cct doctor
```

Do not move the wallet through plaintext cloud sync, chat, email, or a Git commit.<br>
The file format is one `CCT_TOKEN_<LABEL>=<SETUP_TOKEN>` entry per line; `<SETUP_TOKEN>` in examples is a placeholder, not a real credential.

## Storage, backup, and locking

- **Atomic replacement and backup**: `add`, `rm`, and `rename` write a mode-`600` temporary file in the same directory and finish with an atomic `mv`. Before modifying an existing wallet, cct creates a mode-`600` rolling backup at `tokens.env.bak`. Only one backup is kept, so store any longer-term archive in separate encrypted storage.
- **Lock serialization (`tokens.env.lock/`)**: Concurrent mutations are serialized by a `tokens.env.lock/` directory.
  - If the PID in valid owner metadata is alive, the lock is always busy regardless of the recorded epoch's age.
  - The next mutation can reclaim a lock only when owner metadata is valid, its PID is dead, and the observed owner still matches during removal.
  - The epoch is diagnostic timing data, not a timeout or reclamation condition.
  - `cct doctor` only reports the condition and never recovers or modifies files.
- **Transactions and rollback**: Removing or renaming the active account handles wallet and active-state changes as one recoverable transaction. If the active-state write fails, cct restores the wallet from the verified backup.

If the wallet is damaged, confirm first that no cct mutation is still running, then restore the backup.

```sh
cp ~/.claude/tokens.env.bak ~/.claude/tokens.env
chmod 600 ~/.claude/tokens.env
cct doctor
```

## Threat model and operational security

- **Token sensitivity**: Treat a setup-token with the same sensitivity as an account password. Revoke or reissue an exposed token for that account and replace it with `cct add <label>`.
- **Plaintext storage and disk encryption**: For portability, the wallet is stored in plaintext. Mode `600` limits ordinary access by other local users, but does not stop administrators, malware, a compromised account, or disk theft. Pair it with at-rest encryption such as macOS FileVault, Linux full-disk encryption, or Windows BitLocker.
- **Backup protection**: `tokens.env.bak` is as sensitive as the primary wallet. Protect it the same way in backups, snapshots, and diagnostic bundles.
- **Outside service token copy**: For a service assigned with `cct svc-use`, `~/.claude/cct-services/<name>/auth/token` is a second plaintext copy of a wallet token read by that service (such as a container). Protect it like the wallet, and remove it with `cct svc-use <name> --clear` when not needed.
- **Remote proxies and `device_key`**: With the local proxy, remote proxies hold account tokens in memory only (never on disk).
  - The `device_key` in a machine's config is the key to receive the token set from the master, so protect it like the wallet.
  - If it leaks, revoke it with `cct proxy unpair <machine>` and reissue the account tokens that machine received.
  - The master binds only to `127.0.0.1`, and tailnet exposure uses `tailscale serve --tcp` only (never Funnel).
- **WSL2 storage location**: On WSL2, store the wallet under the Linux home directory at `~/.claude`. Avoid `/mnt/c`, where Linux `chmod 600` semantics can be weakened.
- **Preventing token exposure**: Do not expose tokens on shared computers, public CI, shell traces (`set -x`), process arguments, or logs. `status` and `doctor` neither print tokens nor validate them over the network.
- **Expiry and server-side revocation**: Expiry and server-side revocation are normal operational events. Because cct does not store OAuth refresh state or reauthenticate automatically, issue a new setup-token for the affected account.

## Out of scope by design

- **Excluded roles**: Not an OAuth refresh service, orchestrator, load balancer, or GUI.
- **Local proxy role**: Optional feature that only distributes the global account chosen by the user.
- **No automatic account selection**: Does not pick accounts by utilization; follows the user's fallback order only on a 429.
- **No required dependencies**: Requires neither macOS Keychain nor a separate runtime.

## Tests

Tests use no network.<br>
Shell tests run in a `mktemp` HOME with a fake `claude`, and dashboard tests run in fixture mode only, making zero real account calls.

```sh
shellcheck cct.sh install.sh tests/cct_test.sh cct-token.sh cct-session-hook.sh cct-fallback.sh cct-call.sh
zsh -n cct.sh
bash tests/cct_test.sh all                     # all shell behavior
uv run --with pytest pytest dashboard/tests -q # dashboard server and screen
uv run --with pytest pytest tests/proxy_test.py -q   # local proxy (fake upstream, loopback only)
uv run --with pytest pytest tests/repo_test.py -q    # repo rules (docs and lists agree, nothing private)
```

- **Pass status (2026-12-07, macOS)**: 1,391 of 1,392 shell checks, all 171 dashboard tests, and all 19 proxy tests passed. The one failure is an existing `runtime` check in an environment whose login shell config changes PATH.
- **Windows check**: Windows Task Scheduler registration is verified on real machines only, not in CI.
- **CI runs**: GitHub Actions (`.github/workflows/test.yml`) runs static checks and shell, proxy, and dashboard tests on macOS and Ubuntu on every push and PR.
- **Partial runs**: Pass a suite name, such as `bash tests/cct_test.sh install` or `bash tests/cct_test.sh fallback`, to run only that suite.

## Decisions and trade-offs

- **The dashboard calls cct directly**: The server (`dashboard/server.py`) does not reimplement wallet parsing or usage reads in Python; it runs a shell that sources `cct.sh`.<br>This keeps the query logic in one place, at the cost of starting one shell process per call.
- **The dashboard's memory is a throwaway copy (2026-12-29)**: Totals are computed in memory from the DB by re-reading only changed entries, and if the copy could be off at all, everything is dropped and read again.<br>Having no summary table in the DB avoids drift from the source, at the cost of a 2 to 4 second first read after a restart.
- **In-session utilization comes from the statusline cache (2026-09-25)**: A setup-token cannot call the usage API. Instead of probing, the dashboard attaches the cache written by Claude Code to accounts through session-hook records.
- **The fallback helper is attached only through `--settings` (2026-11-27)**: Putting it in `~/.claude/settings.json` would apply the helper to claude started outside cct. Because Claude Code uses only the last `--settings`, cct merges yours into one file.
- **Automatic switching only on a 429 (2026-11-27)**: Switching breaks the prompt cache, so resets, order changes, and utilization never move a running session. A 401 does not run the StopFailure hook (step 0 measurement), so it is handled by a forced switch.
- **The helper waits 3 seconds after its first call, with a TTL of 0 (2026-11-27)**:
  - On a 429, Claude Code does not call the helper again, and a value from a background re-call is used from the next request.
  - With TTL 0, the helper is re-called in the background on every request; the call made on the request that got the 429 reads, 3 seconds later, the new account the hook wrote, so the first retry already uses it.
  - The first choice, a 1000 ms TTL, skipped the helper when the 429 request arrived within 1 second of the previous call, so the first retry went to the old account (measured).
  - Accepted trade-off: a forced switch applies from the second request, and every request starts one helper process that waits 3 seconds (it runs in the background and does not block responses).
- **A local proxy per machine with the Mac master as single decision point (2026-12-07)**:
  - Quota is shared across machines, so choosing accounts per machine splits the UI from the quota actually spent (observed with another proxy running separately on each machine).
  - Only the master decides the global account, and remote machines only receive it.
  - Keeping tokens in memory only on remote proxies means a remote machine that restarts without the master cannot serve (the existing ssh `cct-token.sh` route also fails without the Mac).
  - Because the conversation log `requestId` equals the upstream `request-id` (measured), the dashboard attributes usage per message.
- **"Source" is the executing machine and proxy-covered time is measured from utilization rises (2026-12-08)**:
  - The session hook's SSH origin (`SSH_CONNECTION`) is inherited by daemons started from an SSH shell (the Orca server), causing agent sessions that ran on the Mac to be counted for the SSH machine.
  - A tmux session started over SSH and an inheriting daemon both have a new pty and the same value, so the hook cannot distinguish them.
  - Therefore the SSH origin no longer decides "source" and appears only as a note in the session table.
  - Proxy-covered shares split rises of the response utilization header instead of a tokens-per-1% estimate: the observation time is the response start (log time minus response time), equal or lower headers (late headers from concurrent requests) are ignored, and a new reset time starts a new window.
  - The weight is API-equivalent cost (cache writes at the 1h price).
  - On one account (41 rises grouped five at a time into 8 intervals), the coefficient of variation of "weight per 1%" was 0.26 for raw tokens and 0.11-0.14 for cost; raw tokens are dominated by cache reads (97% of tokens) priced at 0.1x.
- **Not shipped as a Claude Code plugin (2026-09-25)**: cct must modify shell startup files and environment variables before claude starts, which does not fit the plugin model.

## Related projects

- [smartthink](https://github.com/Bkankim/smartthink): A Claude Code plugin that arms a session with only the mental-model references your task needs before you start. Install it from the [bkankim-plugins](https://github.com/Bkankim/bkankim-plugins) marketplace.

## License

MIT - [LICENSE](LICENSE)
