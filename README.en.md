# cct - Portable Claude Account Wallet

[한국어](README.md) · **English**

[![cct dashboard](dashboard/screenshots/desktop-1400.png)](#dashboard-optional)

<sub>The optional [local dashboard](#dashboard-optional) - a fixture-mode demo with neutral fixture labels. cct itself is a shell tool.</sub>

Authenticate each Claude account once with `claude setup-token`, register the long-lived token in a local wallet, and explicitly select an account with `cct <label>` whenever you need it. Move the wallet securely to use Claude Code in a new environment without repeating browser OAuth login for every account.

**Works on macOS, Linux, and WSL2.** It is not a proxy, orchestrator, or load balancer. The user chooses which account a session starts on, and also sets the order it falls back through when that account gets a 429 (usage limit) ([Account fallback](#account-fallback)).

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

The installer places `cct.sh` at `~/.claude/cct.sh` and the fallback helper `cct-fallback.sh` next to it (mode `700`, before the launcher), and adds a `source` line to the Bash or Zsh startup file. It creates a mode-`600` wallet template only when one is missing. Reinstalling does not overwrite an existing `tokens.env`, backup, active label, or in-progress lock/temp file. Git ignore rules are appended without replacing the user's existing configuration.

## Quick start

Authenticate each account once in a trusted environment and register its setup-token.

```sh
claude auth login --claudeai  # confirm the account shown in the browser
claude setup-token            # copy the issued value
cct add work                  # paste it into the hidden prompt

cct work                      # explicitly select and launch the work account
cct personal                  # switch to the personal account
```

A `setup-token` is the current mechanism for long-lived use, but its lifetime and permanence are not guaranteed. Observed lifetime and provider policy can change. If a token expires, is revoked, or policy changes, issue a new token for that account and replace it with `cct add <label>`.

## Commands

| Command | Behavior |
|---|---|
| `cct [claude args...]` | Launch the sticky active label, or `CCT_DEFAULT_LABEL` (default `main`) when none is active |
| `cct <label> [claude args...]` | Launch that account and forward all Claude arguments |
| `cct run <label> [claude args...]` | Launch even a reserved label such as `rm` |
| `cct use <label>` | Switch accounts without launching claude. Changes the active (sticky) label and, when this machine is the local proxy master, also the global account on every machine and running sessions in helper mode. In that case a blocked account is refused |
| `cct active` | Show the current active label |
| `cct refresh` | Apply an active-label switch made in another terminal to this shell |
| `cct off` | Clear active state and cct auth variables from this shell |
| `cct ls` / `cct list` | List registered accounts (no token values) |
| `cct add <label>` | Register or replace a setup-token (hidden input) |
| `cct rm <label> [--force]` | Remove an account after a `[y/N]` prompt |
| `cct rename <old> <new>` | Rename a label without touching the token |
| `cct status` | Wallet path/mode/count, active/default label, Claude version (offline) |
| `cct doctor` | Diagnose wallet, permissions, backup, lock, and shell as `PASS/WARN/FAIL` (offline) |
| `cct check [label]` | Validate token(s) with a real call |
| `cct fp [label]` / `cct who [label]` | Detect duplicate accounts from real-call fingerprints |
| `cct usage [--json] [label\|--all]` | Subscription 5h/7d/7f utilization and reset time (probe: about 33 tokens). `--json` prints one JSON line per label (NDJSON) |
| `cct label-of < token` | Print which wallet label the token on stdin belongs to, label only (offline). Used to attribute an outside service's logs to an account |
| `cct svc-use <service> <label\|--clear>` | Set or clear the account an outside service uses (offline). See the `auth/` convention under "Outside services" below |
| `cct svc-ls [--json]` | List services that accept an account and the label each one uses, with state `ok`, `unmatched`, or `unset` and whether 429 fallback is on (offline) |
| `cct svc-fallback <service> on\|off` | Turn on or off moving a service to the next account in the cct fallback order when it gets a 429 (offline, off by default) |
| `cct svc-429 <service> <label> <epoch>` | A service-side watcher reports a 429 on that label. When fallback is on and the report belongs to the current assignment, the service moves along the fallback order (one probe) |
| `cct fallback [--json]` | Fallback order (included, excluded, blocked with release time) and running sessions launched by cct (offline) |
| `cct fallback order <label>... \| --reset` | Include only the given labels, in that order, and exclude the rest / include everything in name order |
| `cct fallback switch <label> <run-id>... \| --all` | Force running sessions onto that account (breaks their prompt cache) |
| `cct fallback unblock <label>` | Clear a block |
| `cct proxy [state [--json]]` | Local proxy and global account state (optional feature, offline) |
| `cct proxy use <label>` | The same switch as `cct use`. Writes the global state even without a proxy config, and skips only the active label when `CCT_STICKY=0` |
| `cct proxy pair <machine> --master <URL> --out <file>` / `unpair <machine>` / `devices [--json]` | Issue, revoke, and list remote machine keys |
| `cct proxy install` / `uninstall` | Register or remove this machine's proxy service (macOS launchd, Linux systemd user) |
| `cct proxy restart` | Hand over to new code without cutting requests in flight (macOS, Linux) |
| `cct proxy history [lines]` | History of global account switches (JSONL, 20 lines by default, newest last) |
| `cct help` | Built-in help |

Labels use lowercase ASCII letters, digits, and underscores only: `[a-z0-9_][a-z0-9_]*`.<br>
Subcommand names (including `fallback` and `proxy`) cannot be registered as new labels. Launch a `fallback` or `proxy` label registered earlier with `cct run <label>`.

**Exit codes** are `0` success, `1` runtime failure (missing account or token, cancellation, storage failure, invalid token, `fallback switch` to a blocked account, a run skipped because it is not running), and `2` usage or label-format error (including unknown or duplicate labels in `fallback order`). Launch commands (`cct`, `cct <label>`, `cct run`) return claude's own exit code. Four exceptions: `cct doctor` returns `1` on any FAIL; `cct check` returns `2` when the token is missing or no account is registered, and all-label mode returns `1` if any label fails; `cct fp`, `cct who`, and `cct usage` report a missing token or failed probe in their output only and return `0`. `cct label-of` returns `0` on a match, `1` on no match (also when the wallet is missing or empty), `2` on a usage error, and `3` when the wallet cannot be read (a symlink or not a regular file). `cct svc-use` returns `0` on success, `1` on failure (no token for the label, the service has no `auth/` or it is a symlink, a write failed, the fallback lock is busy), and `2` on a usage or format error. `cct svc-fallback` is the same (`1` when the target is not a regular file). `cct svc-429` returns `0` when handled (switched, stayed, off, ignored), `1` on failure (unreadable wallet, lock, blocked record, token or assignment write failed), and `2` on a usage or format error. `cct use` and `cct proxy use` return `0` on success or when that account is already global, `1` on failure (no token, a blocked account on the proxy master, lock or write failed, `CCT_STICKY=0` for `cct use`), and `2` on a format error. `cct proxy pair` returns `1` when `--out` already exists, `unpair` returns `1` for an unknown machine, and `install` returns `1` when uv is not found or the service registration fails.

### Defaults and environment variables

`cct <label>` turns the following on by default; each can be changed with an environment variable.

| Variable | Default | Effect |
|---|---|---|
| `CCT_STICKY` | `1` | Remember the selected account in the current shell and the active file (mode `600`), so plain `claude` and new terminals keep using it. `0` skips persisting |
| `CCT_ACTIVE_FILE` | `cct-active` next to `tokens.env` | Active-label file path |
| `CCT_DEFAULT_LABEL` | `main` | Label used when nothing is active |
| `CCT_SKIP_PERMS` | `1` | Launch claude with `--dangerously-skip-permissions` |
| `CCT_CLAUDE_FLAGS` | none | Extra claude flags (space-separated) |
| `CCT_DISABLE_WEB_FEATURES` | `1` | Block nonessential web calls (Advisor, error reporting); auto-update and feature-flag evaluation keep working |
| `CCT_FIX_ONBOARDING` | `1` | Fix `hasCompletedOnboarding` in the Claude config so an env-token launch skips the login wizard. Missing, symlinked, or malformed configs are left alone and the file mode is preserved |
| `CCT_GJC_WARN` | `1` | Warn (never delete) when gjc's stored anthropic credentials would override the env token |
| `CCT_FALLBACK_SCRIPT` | `~/.claude/cct-fallback.sh` | Fallback helper path. If it is missing or not executable, cct warns once and launches the old way, without fallback |
| `CLAUDE_CODE_API_KEY_HELPER_TTL_MS` | `0` (for claude launched by cct only) | How often Claude Code calls the helper again. `0` re-calls it in the background on every request. Above 0 the retry after a 429 can still go to the old account, so the launch warns |
| `CCT_FALLBACK_DEBUG` | `0` | `1` writes labels, times, and reasons only (no tokens) to `<wallet>.fallback/debug.log` |
| `CCT_TOKEN_LOG` | `cct-token-log.jsonl` next to the wallet | Path of the `cct-token.sh` ledger. `off` disables it. Past 5MB it rotates once to `.1` |
| `CCT_PROXY` | `1` | `0` ignores the local proxy even when it is there (direct + helper) |
| `CCT_PROXY_CONFIG` | `~/.claude/cct-proxy.json` | Local proxy config path. Without the file, every proxy behavior is off |

- An already-open terminal does not follow a switch made elsewhere; run `cct refresh` in that shell.
- When applying or clearing an account, cct exports and unsets `ANTHROPIC_OAUTH_TOKEN` alongside `CLAUDE_CODE_OAUTH_TOKEN`, so env-inheriting tools (gjc, aside, ...) follow the active account.
- The web-blocking flags (`DISABLE_ERROR_REPORTING` and friends) are generic names. If you set them yourself, `cct off`, `cct rm` of the active account, `cct refresh` with no active label, and the opt-out clear them in that shell, and `cct <label>` overwrites them with `1`.<br>
  `DISABLE_TELEMETRY` is not exported. Every path that applies the active account to the current shell (shell start-up, `cct <label>`, `cct use`, `cct refresh`, `cct add` of the active label) clears it; `CCT_STICKY=0` removes it from the child claude only.<br>
  Claude Code 2.1.330 reads it as "feature-flag evaluation is off": flags use default values and taking a session started remotely is blocked. To turn it off for one run, put it on claude itself: `DISABLE_TELEMETRY=1 claude ...` (2026-11-23). To turn auto-update off, set `DISABLE_AUTOUPDATER=1` yourself; cct never reads or writes it.
- For tools that take command-valued secrets instead of inheriting env, the installer ships `~/.claude/cct-token.sh` (mode `700`). It prints the active account's setup-token to stdout only, and exits non-zero with no output when there is no active account or token. Example: aside's `models.json` with `"apiKey": "!<home>/.claude/cct-token.sh"` follows the active account at call time.<br>
  Each time it hands out a token it appends one line to `cct-token-log.jsonl` next to the wallet (mode `600`): time, label, origin (`local` or `ssh:<client IP>`), and the calling program's name. It never writes the token. The dashboard uses this ledger to estimate usage that happened outside cct, per source. aside fetches a token when a session starts and again for its post-session memory pass, but not on later turns of the same session (measured 2026-11-29), so the ledger tells you when a source was active, not how many requests it made.

## Account fallback

When a Claude Code session launched by cct gets a 429 (usage limit) on its current account, it moves to the next account in the fallback order without being closed. There is no on/off switch.

- **Only a 429 triggers it.** Switching accounts breaks the prompt cache, so a running session is not moved when a reset time passes, when an earlier account frees up, or when utilization is high. A 401 (revoked token) is not switched automatically either.
- **The next account** is the first one, from the top of the fallback list at that moment, that is included, not blocked, has a token, and has a different token from the failed account. If every candidate is blocked, the session stays on its current account.
- **There is one fallback list.** By default it holds every wallet account in label name order, and the first run freezes that list into a file. An account added later with `cct add` is included at the end. Exclude or reorder accounts with `cct fallback order` or the dashboard's "fallback settings". A change does not move running sessions right away; a session uses the list as it is at its next 429.
- **Blocks**: the account that got the 429 is blocked for 30 minutes, then one background `cct usage --json` probe extends the block to the rejected window's reset time (the 7d reset when only the premium model is limited) or clears it once the probe confirms nothing is rejected: the premium probe returned 200 and the 7d window status is present. If the probe failed or the 7d window is missing, the block stays and ends at its 30-minute expiry. Replacing the token with `cct add` or running `cct fallback unblock` clears it too. If the start label is blocked, cct warns and starts on the first usable account in the list.
- **Forced switch**: `cct fallback switch <label> <run-id>...|--all`, or "force switch" on the dashboard's active card, moves running sessions to the account you choose. The first request after marking still goes to the old account; the new account takes over from the second.
- **Resume**: `cct --resume <session-id>` (or `--resume=<id>`, `-r <id>`) without a label starts on that session's last account from `cct-sessions.jsonl`. The restore applies to that launch only; the sticky active account and the shell environment stay as they were. An explicit label wins. `-c` and `--resume` without an ID do not restore.
- **Scope**: state is kept per cct launch (run). One run switching does not move another. claude started outside cct and child tools started inside a session (`claude -p`, gjc, aside) keep the start account.

How it works: when cct launches claude it adds `apiKeyHelper` (`cct-fallback.sh helper`) and a `StopFailure` hook (`cct-fallback.sh stopfail`) through `--settings`. Nothing is added to `~/.claude/settings.json`. If you pass `--settings` yourself (as an argument or in `CCT_CLAUDE_FLAGS`, JSON string or file path), cct merges it into one; if it already has an `apiKeyHelper`, cct warns and follows yours without fallback. The run ID (`CCT_RUN_ID`), the wallet path, and the helper TTL go to the claude process only and are never exported into your shell.

State lives next to the wallet file in `<wallet>.fallback/` (directory `700`, files `600`): `order` (one label per line, `-label` for excluded), `blocked` (label, release time, reason, record time, token fingerprint = first 12 hex of sha256, record ID), `renames` (rename records so `--resume` follows an old name to the new one), `runs/<run-id>` (current account, history, claude PID, folder), and `runs/<run-id>.settings.json`, which cct passes to claude with `--settings`. The settings JSON never goes into argv, so values such as a user `env` block do not show up in the process list. No state file holds a token value. Dead run files are cleaned up a day later, on `cct <label>` or `cct fallback`.

Known limits:

- Sessions started before updating cct have no fallback. Reopen them once with `cct --resume <id>`.
- The turn that got the 429 ends as failed. Sending again goes to the new account.
- A forced switch sends the first request after marking to the old account.
- A 401 (revoked token) is not switched automatically. Claude Code keeps calling the helper with growing gaps, so move the session with a forced switch.
- If a 429 and a forced switch land within a few seconds, cct can blame the wrong account and switch once more (the probe corrects the block).
- In helper mode the start screen shows "API Usage Billing". Requests still follow the subscription limits (429).
- The helper re-call behavior is undocumented in Claude Code (measured on 2.1.332, [docs/fallback-spike.md](docs/fallback-spike.md)). A new version can change how well the 3-second delay works.

## Local proxy (optional)

An optional feature that makes runtimes on several machines use one global account. Switching with the dashboard's "이 계정으로 전환" or with `cct use <label>` makes every runtime that goes through the proxy (on the Mac and on other machines) use that account from its next request, without restarting sessions. Without it installed, everything below is off and cct runs the "Account fallback" way above (direct + helper).

```sh
cct proxy install                  # register the master + local proxy on this Mac (launchd, KeepAlive)
cct use work                       # switch the active account and the global account on every machine (cct proxy use does the same)
cct proxy state                    # global account, version, and per-machine applied state
```

- **Layout.** Each machine runs `cct-proxy.py` (standard library only, `uv run --script`) on `127.0.0.1:8781`. Runtimes point `ANTHROPIC_BASE_URL` at their own machine's proxy. The proxy replaces only the incoming `Authorization` with the global account's token, forwards to `api.anthropic.com`, and streams the response through as it arrives.
- **Master.** The Mac's proxy doubles as the master (`127.0.0.1:8782`). "Which account now" lives in one place, `<wallet>.fallback/proxy` (epoch, version, label). Remote proxies hold a long-poll out to the master, receive the label and the token set, and keep them in memory only. With no master (the Mac asleep) they keep running on the last account; only switching stops.
- **429.** When the proxy gets a 429 before sending anything to the client, it resends the same request on the next account in the fallback order (the turn does not fail). It reports to the master, which records the block (same record and probe as the fallback above) and moves every machine's global account to the next one. If the global account already changed while the request was in flight, the request is resent on that account instead of the fallback order, so a late 429 does not push out the account you just chose. Only a 429 whose `anthropic-ratelimit-unified-*-status` is `rejected` counts as the account's quota running out. A 429 with no quota headers (for example, upstream rejecting an OAuth request that lacks the Claude Code identity with `rate_limit_error`) is passed back unchanged, with no block and no switch.
- **Incoming auth.** Only a wallet token (old tokens for 24 hours after a replacement) or the machine's `client_key` is accepted. An `sk-ant-api…` API key is forwarded unchanged (billed to its owner). Anything else gets 401.
- **Pinned pass-through.** With `http://127.0.0.1:8781/_cct/pass` as the base URL, the incoming wallet token is forwarded unchanged. Services whose account is chosen with `cct svc-use` use this path to keep that account (they do not follow global switches).
- **Running cct.** When the proxy healthz answers, `cct` and `cct <label>` pass `ANTHROPIC_BASE_URL` to claude and attach no helper (the account is the global one). Otherwise they start the old way. The paths that apply the active account to the shell (shell start, `cct use`, `cct refresh`) also export `ANTHROPIC_BASE_URL` while the proxy is up, so claude, gjc and `claude -p` started from that shell go through it too. Only the value cct set (the one equal to the `CCT_PROXY_URL` marker) is ever removed.
- **Remote machines.** On the Mac, `cct proxy pair <machine> --master http://<mac tailnet name>:8782 --out <file>` writes a config holding a machine key and a `client_key`; move it to that machine's `~/.claude/cct-proxy.json`. The Mac opens the master to the tailnet with `tailscale serve --bg --tcp=8782 tcp://127.0.0.1:8782`. On Windows, `uv run --script cct-proxy.py install-task` (starts at logon, restarted if it dies). Remote runtimes use the `client_key` as the API key and `http://127.0.0.1:8781` as the base URL.
- **Request log.** `~/.claude/cct-proxy-log.jsonl` (mode `600`) records time, label, token fingerprint, machine, path (no query), request-id, model, usage (cache writes as a total and the 1-hour part), the response's utilization headers, response time and client kind. No token values or bodies. The client kind is a short value taken from the request headers: Claude Code (`User-Agent: claude-cli/<version> (external, <entrypoint>)` plus `x-claude-code-session-id`) becomes `cc:<entrypoint>` (`cli`, `sdk-cli` = `claude -p`, `orca`, ...); tools that copy the Claude CLI user agent but send no session header (measured for gjc; Aside headers were not measured) share one value, `cc-compat`; anything else is the first product name in the user agent. The raw user agent and versions are never written. The session id sent by Claude Code (`sid`) and the parent session id (`parent`, below) are. Remote lines are collected on the master. The dashboard matches this log to conversation logs by request-id, so each message counts for the account and the machine that actually served it; requests without a local conversation log (other machines, aside, and so on) show as a `<machine>[ · <tool>]` share. With a proxy config present, utilization comes from the response headers and the statusline cache is not used (also when requests are sparse).
- **Why a request failed.** The line of a failed request also records the error kind (`err`): `connect:<exception name>` when the upstream could not be reached, `upstream_closed:<exception name>` when it dropped the response halfway, `client_closed` when the caller hung up, otherwise the error type the API returned (`overloaded_error` and so on). Error message text is not recorded. The dashboard's global-account menu lists the failures of the last 24 hours by kind (`client_closed` is not a failure and is left out).
- **Service log.** `~/Library/Logs/cct-proxy.log` on macOS, the journal on Linux (the temporary process of a restart writes `<config>.standby.log`): start and stop (pid, code fingerprint `build`), when and why the global account changed, and unexpected exceptions, all with a time. Clients that hang up are not logged here (only as `client_closed` in the request log).
- **Switch history.** Every change of the global account adds a line to `<wallet>.fallback/switches.jsonl` (mode `600`, last 1000 lines): time, labels before and after, reason (`use`, `rate_limit`, `wallet`, `init`) and who asked (`cli`, `session` plus its session id when switched inside a claude session, `dashboard`, `proxy` for a reported 429). Read it with `cct proxy history`.
- **Restart.** `cct proxy restart` first starts a temporary process on the new code to take new requests, lets the old process finish what it is doing (30 minutes at most), waits for the service manager to start the service again, then stops the temporary one. If the running version cannot do this (no `drain` in healthz `caps`) it changes nothing and exits `1`. Not available on Windows. `launchctl kickstart -k` and `systemctl restart` also wait for requests in flight, but only as long as the service manager allows (20 seconds by default for launchd), and new requests are refused meanwhile.
- **Parent session.** A `claude -p` started from a claude session's Bash may keep no transcript (`--no-session-persistence`), so nothing told which session called it. The session hook therefore changes the base URL in that session's Bash environment to `http://127.0.0.1:8781/_cct/from/<session id>` (`CLAUDE_ENV_FILE`). The proxy strips that part, writes it only to `parent` in the log, and sends the original path upstream. Direct calls do not use this URL, so the mark never leaves the machine, and `ANTHROPIC_CUSTOM_HEADERS` is not touched. It is added only in sessions that use the local proxy URL set by cct, and only when the running proxy says it knows the path (`from` in healthz `caps`). Limits: calls that do not go through Bash (MCP servers, hooks) and tools that set their own base URL have no parent.
- **One switch.** `cct use`, `cct proxy use`, the dashboard card's "이 계정으로 전환" and the proxy menu are the same switch. Under one fallback lock it changes the global account (version+1, reason `use`), marks running helper-mode sessions (started while the proxy was down) for a forced switch, then writes the active (sticky) label. A blocked account changes nothing. This machine counts as the master when the config file exists and `"master"` is `"local"` or missing (the same default as `cct-proxy.py`). On remote machines and machines without the proxy only the active label changes, as before. If the proxy process is down, the state file is still written (the proxy uses that account when it comes back) and cct says so. The command answers after the proxy has applied the new account, so a request started after the answer uses it. The wait ends after about 5 seconds; if the proxy or another connected machine has not applied it by then, cct says so (the exit code stays `0`). Launching `cct <label>` does not move the global account (scripts and services call it often; the account should not flap).
- **Fallback versus manual switches.** A late 429 report for the previous account after a manual switch blocks only that account and does not move the global account. A 429 for the newly chosen account reported with a version from before the switch is dropped. From the next 429 on, the fallback order applies.
- **Interrupted requests.** A request cut off while its body is being sent is not forwarded (400). The same applies when no body bytes arrive for 30 seconds or the whole body takes over 10 minutes. If the client disconnects at the start of the response, the proxy reads only up to the first event carrying input usage (or the rest of a non-streaming body, at most 30 seconds), logs it, and closes the upstream connection.
- **Turning it off.** `cct proxy uninstall` (removes the service, keeps the config as `.bak`); for one shell, `export CCT_PROXY=0` then `cct refresh`.

Known limits:

- A remote proxy that restarts while the master is away has no tokens and cannot serve (503). It recovers as soon as the Mac is back.
- After a proxy restart, a session started with a token that was replaced earlier gets 401. Reopen the session.
- If the proxy is removed for good after a shell started, plain `claude` in that shell fails to connect. Run `cct refresh` or open a new shell.
- The Linux systemd service has not been measured on a real machine.
- Runtimes a switch does not reach: services pinned with `cct svc-use` (they keep their account), and tools that already hold a token without going through the proxy (gjc, `claude -p` and the like started from a shell opened before the proxy or with `CCT_PROXY=0`; they change after `cct refresh` or a restart). After a switch the dashboard shows these notes in a toast and in the proxy menu.

## Dashboard (optional)

`dashboard/` holds a local web dashboard that shows wallet state on one screen: per-account 5h/7d/7f utilization and reset times, GPT/Grok/Antigravity subscription usage, API-equivalent cost of GPT and Antigravity requests by project and model with the bot that started them, cost per workspace across all three services, and local token and cost totals, with `cct doctor` diagnostics shown only when something is wrong. It is vanilla HTML/CSS/JS plus a standard-library Python server, with no build step and no external resources.

```sh
uv run --script dashboard/server.py --port 8790          # real wallet
uv run --script dashboard/server.py --fake --port 8799   # fixture mode (zero real probes)
```

Clicking an account card opens its detail view: per-window utilization, limit-hit times, per-session and per-request tokens with API-equivalent cost, model and project breakdowns, and where the usage came from. The "where" bar on cards and the detail view splits a window's utilization into the share used before tracking started, per-machine shares, sources estimated from the `cct-token.sh` ledger ("장부 추정"), and the rest ("그 외": web, app, anything outside cct). "Where" is the machine that ran the request (shown by its alias when the local table `~/.claude/cct-device-names.json` has one). Where the local proxy log covers a window, each rise of the response utilization header is split over the requests that finished since the previous rise, by machine and tool, in proportion to API-equivalent cost: a measured share (solid). Before that, shares are estimated from this machine's log tokens divided by tokens per 1% (hatched, "(추정)"). Sessions in this machine's conversation logs count for this machine even when driven over SSH; the session table only notes "SSH 표시 <machine>". Plans without a 5h limit (accounts whose latest probe has no 5h window) are split by the 7-day window and get a plan badge on their card. Accounts are told apart by `~/.claude/cct-session-hook.sh`, which the installer registers under SessionStart in `~/.claude/settings.json`. For every session launched through `cct` it appends `{time, session id, label, origin}` to `~/.claude/cct-sessions.jsonl` (mode `600`); it never writes tokens or conversation content. To skip registration, run `CCT_NO_SESSION_HOOK=1 bash install.sh`. Entering an account's monthly subscription price on the detail page shows this month's API-equivalent cost as a multiple of it. For accounts with a running session, utilization is taken from the statusline cache Claude Code updates on every response (`~/.claude/orca-usage-cache.json`), so no probe calls are made. With a local proxy config present this cache is not used (the session's start label can differ from the account that served it). A cached value lower than what is already known for the same window (same reset time) is treated as stale and dropped. Usage history rows record their source (`probe` direct query, `proxy` response headers, `statusline` cache). Sessions launched with `cct` on this machine and requests through the local proxy (other machines included) are attributed; web, app and other usage outside the proxy shows up only as utilization. Limits of the measured part: the header is in 1% steps, so one rise carries the fractional remainder of the previous interval (at most 1 point per boundary), and if any proxy request finished in a rise interval, usage outside the proxy (web, app) in that interval is counted for those requests. Only a rise with no finished request goes to the rest.

**Project names.** The detail view groups usage by the full folder path and shows a readable name. Subfolders fold into their repo or workspace, and different repos whose folders share a last name stay apart. A session that started in a bot's folder or a workspace keeps counting for it after changing folders. If you use Orca (an IDE that runs several agents), the dashboard only reads `~/.orca` (change with `--orca-dir`) to show bot names, task names and which bot started a worker; names it has seen stay in the dashboard DB, so a deleted bot still shows, marked "(지워짐)". Without Orca, names come from paths alone. Full folder paths stay in the local DB (`600`) and are not sent in responses. Proxied requests with no transcript count for the project of the session that made them (or its parent session); a `claude -p` that kept no transcript shows as the calling bot or workspace plus "헤드리스" (headless). Older requests whose session is unknown are listed by source with an evidence grade (실측 measured, 추정 estimated, 모름 unknown) when a source table exists, otherwise as "대화 기록 없음 · <tool>" (no transcript). A source table is `~/.local/share/cct-attribution/<name>/attribution.jsonl` (change with `--sources-dir`), one request per line (`key` = `r:<request-id>`, `source`, `source_name`, `grade`, `bot`, `bot_grade`). The grade of the source and the grade of the calling bot are shown separately.

**Outside services.** A service that uses a cct account token (for example the claude CLI a memory server launches) can have its usage attributed to that account with real token counts. The service writes two things under `~/.claude/cct-services/<name>/` (`<name>` is `[a-z0-9_-]{1,32}`, directories `700`, files `600`); the dashboard (path changed with `--services-dir`) reads them and shows the share as `<name> · 서비스` in the "where" bar.

- `projects/**/*.jsonl`: Claude Code transcript format. Allowed keys are only the top-level `type`, `timestamp`, `sessionId`, `requestId`, `uuid`, `isApiErrorMessage`, `error`, `model`, `costUSD`, `cwd`, `gitBranch`, `quotaLimits` (inside: `rateLimitType`, `resetsAt`) and `message.id`, `message.model`, `message.usage`. No body text (`content`, `toolUseResult`, `aiTitle`, ...). Keep the original line order and produce the same copy from the same source every time.
- `sessions.jsonl`: `{"ts":<epoch>,"session_id":"<ID>","label":"<label>","origin":"svc:<name>"}`. Lines whose `origin` does not match their own folder name are dropped. Pick the label from the `assign.jsonl` record below (by session start time) when there is one, otherwise by matching the token with `cct label-of`.

**Choosing a service's account.** A service can use the account picked in cct instead of a fixed token. A service that creates `<name>/auth/` (folder `700`) accepts an account; cct never creates that folder. Pick the account with `cct svc-use <name> <label>` or with the `<name> · <label>` button at the top of the dashboard (edit mode).

- `auth/token` (`600`): the chosen account's setup-token on one line. cct writes a temporary `.token.XXXXXX` in the same folder and replaces the file with `mv`. The service reads the file on every call. `--clear` removes it (the service goes back to its own default).
- `assign.jsonl` (`600`): every choice appends `{"ts":<epoch>,"label":"<label>"}`, and every clear appends `{"ts":<epoch>,"label":null}`. No token is written. The service uses these records to attribute each session to the account in use at that time.
- `cct svc-ls` matches `auth/token` against the wallet: `ok` (match), `unmatched` (differs from the wallet, for example after re-issuing), or `unset` (nothing chosen). `cct add` does not update `auth/token`, so choose again when you see `unmatched`.
- cct never switches a service's account based on utilization.
- **429 fallback (optional, off by default).** `cct svc-fallback <name> on` (or "429 때 폴백 순서 따르기" in the button menu) creates `<name>/fallback` (`600`, content `on <epoch turned on>`). Detecting the 429 is the service's job: a service-side watcher that sees a 429 in its own logs calls `cct svc-429 <name> <label> <429 time>`. cct acts only when the report belongs to the current assignment (same label as the last assignment line, that label's token equals `auth/token`, and the 429 is at least 30 seconds after both the assignment and the time fallback was turned on). It then records the failed label as blocked in the cct fallback state (shared with cct runs; one background probe extends it to the reset time) and moves `auth/token` to the next account in the fallback order. `assign.jsonl` gets `{"ts","label","reason":"rate_limit","from":"<failed label>"}`. If every candidate is blocked, the service stays. It never moves back when the reset time passes.
- Assigning, turning fallback on or off, and fallback switches are serialized by the one cct fallback lock. One service folder is assumed to be used with one wallet.
- Known limits: a 429 within 30 seconds of the start of an assignment is ignored (it may come from a call that started on the old token). Conversely, a call that started on the old token and logs a 429 more than 30 seconds later can cause one more switch. Right after a switch, the service's own fallback (another LLM, for example) may take requests for a while. A large clock difference between the service and the host can make the check wrong.

If the same session ID is also in `cct-sessions.jsonl`, that (human) record wins. Service records never move the "tracking started" point earlier. Symlinks are not followed at any level. Limits: the account detail only looks at service sessions that started no earlier than one day before the query range (service sessions are assumed to be one short call each). Lines written with a label that was later renamed with `cct rename` are not followed (the same holds for `cct-sessions.jsonl`).

It binds to `127.0.0.1` and is read-first by default, and token values never appear on screen, in responses, or in logs. Usage reads are real API calls that consume a little quota. An account that just went through the local proxy shows the values from that response's headers and is not asked. Screen layout, probe cost, always-on setup, and the GPT/Grok/Antigravity integration and caveats are in [dashboard/README.md](dashboard/README.md).

<details>
<summary>400px mobile and edit mode</summary>

![400px mobile](dashboard/screenshots/mobile-400.png)

![Edit mode](dashboard/screenshots/write-mode-1400.png)

</details>

Every screenshot is a fixture-mode (`--fake`) demo; the account labels are the neutral fixture names.

## Portability and the OSS boundary

Real credentials live only outside the repository in `~/.claude/tokens.env` (or `CCT_ENV_FILE`). The public repository contains no real wallet, and cloning it grants access to no account. `.gitignore` and the installer's global ignore entries reduce accidents; they are not a security boundary, and users remain responsible for never adding credential files to Git.

Move the wallet through an encrypted channel such as a password manager's secure file transfer.

```sh
mkdir -p ~/.claude
# restore tokens.env from the password manager to ~/.claude/tokens.env
chmod 600 ~/.claude/tokens.env
cct doctor
```

Do not use plaintext cloud sync, chat, email, or a Git commit to move the wallet. Its line format is `CCT_TOKEN_<LABEL>=<SETUP_TOKEN>`; `<SETUP_TOKEN>` is an obvious placeholder, not a credential.

## Storage, backup, and locking

`add`, `rm`, and `rename` write a mode-`600` temporary file in the same directory and finish with an atomic `mv`. Before changing an existing wallet, cct creates a mode-`600` rolling backup at `tokens.env.bak`. Only one rolling backup is retained; keep any longer-term copy in separate encrypted storage.

Concurrent mutations are serialized by a `tokens.env.lock/` directory. If the PID in valid owner metadata is alive, the lock is always busy regardless of the recorded epoch's age. The next mutation can reclaim a lock only when the owner metadata is valid, its PID is dead, and the observed owner still matches during removal. The epoch is diagnostic timing data, not a timeout or reclamation condition. `cct doctor` only reports the condition; it never recovers or modifies files.

If the wallet is damaged, first make sure no cct mutation is still running, then restore the backup.

```sh
cp ~/.claude/tokens.env.bak ~/.claude/tokens.env
chmod 600 ~/.claude/tokens.env
cct doctor
```

Removing or renaming the active account treats wallet and active-state changes as a recoverable transaction. If the active-state write fails, cct restores the verified wallet backup.

## Threat model and operational security

- Treat a setup-token with the same sensitivity as an account password. Revoke or reissue an exposed token for that account, then replace it with `cct add <label>`.
- Portability uses a plaintext wallet. Mode `600` limits ordinary access by other local users, but it does not stop administrators, malware, a compromised user account, or disk theft. Pair it with at-rest encryption such as macOS FileVault, Linux full-disk encryption, or Windows BitLocker.
- `tokens.env.bak` is as sensitive as the primary wallet. Protect it in backups, snapshots, and diagnostic bundles.
- For a service chosen with `cct svc-use`, `~/.claude/cct-services/<name>/auth/token` is a second plaintext copy of a wallet token, read by that service (a container, for example). Protect it like the wallet, and remove it with `cct svc-use <name> --clear` when it is not needed.
- With the local proxy, remote proxies hold account tokens in memory (never on disk). The `device_key` in a machine's config is the key to receive the token set from the master, so protect it like the wallet. If it leaks, revoke it with `cct proxy unpair <machine>` and reissue the account tokens that machine received. The master binds only to `127.0.0.1`; tailnet exposure is only through `tailscale serve --tcp` (never Funnel).
- On WSL2, keep the wallet under the Linux home directory at `~/.claude`. Avoid `/mnt/c`, where Linux `chmod 600` semantics may be weakened.
- Do not expose tokens on shared computers, public CI, shell traces (`set -x`), process arguments, or logs. `status` and `doctor` neither print tokens nor validate them over the network.
- Expiry and server-side revocation are normal operational events. cct does not store OAuth refresh state or reauthenticate automatically, so issue a new setup-token for the affected account.

## Intentional non-goals

cct is not an OAuth refresh service, orchestrator, load balancer, or GUI. The local proxy is optional and only hands out the global account the user chose. It does not pick accounts by utilization. It follows the fallback order the user set, and only on a 429. It also requires neither macOS Keychain nor a separate runtime.

## Tests

Tests use no network.<br>
Shell tests run in a `mktemp` HOME with a fake `claude`; dashboard tests run in fixture mode only, so they make zero real account calls.

```sh
shellcheck cct.sh install.sh tests/cct_test.sh cct-token.sh cct-session-hook.sh cct-fallback.sh cct-call.sh
zsh -n cct.sh
bash tests/cct_test.sh all                     # all shell behavior
uv run --with pytest pytest dashboard/tests -q # dashboard server and screen
uv run --with pytest pytest tests/proxy_test.py -q   # local proxy (fake upstream, loopback only)
uv run --with pytest pytest tests/repo_test.py -q    # repo rules (docs and lists agree, nothing private)
```

On 2026-12-07 on macOS, 1,391 of 1,392 shell checks, all 171 dashboard tests, and all 19 proxy tests passed (the one failure is an existing `runtime` check in an environment whose login shell config changes PATH). Windows Task Scheduler registration is checked on real machines only, not in CI.<br>
GitHub Actions (`.github/workflows/test.yml`) runs the static checks and the shell, proxy and dashboard tests on macOS and Ubuntu for every push and PR.<br>
Pass a suite name, such as `bash tests/cct_test.sh install` or `bash tests/cct_test.sh fallback`, to run only that suite.

## Decisions and trade-offs

- **The dashboard calls cct directly.** The server (`dashboard/server.py`) does not reimplement wallet parsing or usage reads in Python; it runs a shell that sources `cct.sh`.<br>This keeps that logic in one place, at the cost of one shell process per call.
- **The dashboard's memory is a copy it can throw away (2026-12-29).** Totals are computed in memory from the DB, re-reading only the parts that changed; whenever the copy might be off, it is dropped and read again.<br>There is no summary table in the DB that could drift from the source, at the cost of a 2 to 4 second first read after a restart.
- **In-session utilization comes from the statusline cache (2026-09-25).** A setup-token cannot use the usage API, so instead of probe calls the dashboard attaches the cache Claude Code writes to accounts through the session-hook records.
- **The fallback helper is attached only through `--settings` (2026-11-27).** Putting it in `~/.claude/settings.json` would make the helper override claude started outside cct. Claude Code uses only the last `--settings`, so cct merges yours into one.
- **Automatic switching only on a 429 (2026-11-27).** A switch breaks the prompt cache, so resets, order changes, and utilization never move a running session. A 401 does not run the StopFailure hook (step 0 measurement), so it is handled by a forced switch.
- **The helper waits 3 seconds after its first call, with a TTL of 0 (2026-11-27).** On a 429 Claude Code does not call the helper again, and a value from a background re-call is used from the next request. With TTL 0 the helper is re-called in the background on every request; the call made on the request that got the 429 reads, 3 seconds later, the new account the hook wrote, so the first retry already uses it. The first choice, a 1000 ms TTL, skipped the helper when the 429 request came within 1 second of the previous call, and the first retry went to the old account (measured). Accepted cost: a forced switch applies from the second request, and every request starts one helper process that waits 3 seconds (it runs in the background and does not block responses).
- **A local proxy per machine, the account decided only on the Mac master (2026-12-07).** Quota is shared across machines, so picking the account per machine splits the UI from the quota actually spent (seen with another proxy that runs separately on each machine). The global account is decided in one place and remote machines only receive it. Remote proxies keep tokens in memory only, so a remote machine that restarts without the master cannot serve (the current ssh `cct-token.sh` route also fails without the Mac).<br>The conversation log `requestId` equals the upstream `request-id` (measured), so the dashboard attributes per message.
- **"Where" is the machine that ran the request; proxy-covered time is measured from utilization rises (2026-12-08).** The session hook's SSH origin (`SSH_CONNECTION`) is inherited by daemons started from an SSH shell (the Orca server), so agent sessions that ran on the Mac were counted for the SSH machine. A tmux session started over SSH and an inheriting daemon both have a new pty and the same value, so the hook cannot tell them apart. The SSH origin therefore no longer decides "where" and is only a note in the session table. Proxy-covered shares split rises of the response utilization header instead of a tokens-per-1% estimate: the observation time is the response start (log time minus response time), equal or lower headers (late headers from concurrent requests) are ignored, and a new reset time starts a new window. The weight is API-equivalent cost (cache writes at the 1h price). On one account (41 rises grouped five at a time into 8 intervals) the coefficient of variation of "weight per 1%" was 0.26 for raw tokens and 0.11-0.14 for cost; raw tokens are dominated by cache reads (97% of tokens) priced at 0.1x.
- **Not shipped as a Claude Code plugin (2026-09-25).** cct must change shell startup files and environment variables before claude starts, which does not fit the plugin model.

## Related projects

- [smartthink](https://github.com/Bkankim/smartthink) - a Claude Code plugin that arms the session with only the mental-model references your task needs before you start. Install it from the [bkankim-plugins](https://github.com/Bkankim/bkankim-plugins) marketplace.

## License

MIT - [LICENSE](LICENSE)
