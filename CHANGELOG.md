# Changelog

## Unreleased - local proxy

- **BREAKING: duplicate `cct` commands removed**
  - A removed name prints one line to stderr (for example `cct list 제거됨 (대신: cct ls)`), returns `2`, makes no network call, and changes no file. The names stay reserved, so they cannot become labels.

    | Removed | Use instead |
    |---|---|
    | `cct list` | `cct ls` |
    | `cct who [label]`, `cct fp [label]` | `cct usage --all` |
    | `cct check [label]` | `cct usage <label>`, `cct usage --all` |
    | `cct proxy use <label>` | `cct use <label>` |

  - **No exit code reports an invalid token now.** `cct check` returned `0` valid, `1` invalid or unavailable, `2` missing token. `cct usage` keeps returning `0` for all of these, so scripts must read `state`: `cct usage --json work | grep -q '"state":"ok"'` (`no_token`, `token_invalid`, and `no_response` are the other values).
  - `cct check` ran `claude -p` and reported any failure as an invalid token. `cct usage` calls the API directly and blames the token only on a 401. An account at its limit, an overload, or a dropped connection is not an invalid token.
  - `cct usage --all` ends with a `중복 계정` line for labels that share both the organization and the 7d reset time, with no extra calls. The same organization with a different 7d reset (a team plan) is not reported, nor is any label that could not be measured. The organization ID itself is not printed (`--json` still has it).
  - `cct use` with `CCT_STICKY=0` now switches the global account on a proxy master without writing the active file (it used to fail there). On any other machine it still returns `1` and says why.
  - Without a proxy config, no command writes the global account file ahead of time. When the proxy first starts, it takes the active account chosen with `cct use`.
  - If the proxy uses a config outside the default path, the shell also needs `CCT_PROXY_CONFIG` for `cct use` to switch the global account.
  - `cct help` no longer lists `label-of` and `svc-429`. Both still work and are documented for programs in the README's outside service sections.
  - Dashboard: "토큰 점검" now asks `cct usage --json` and shows "확인 못 함" when no verdict came back, instead of "무효" or "토큰 없음". The API name, response shape, and probe count are unchanged. The token estimate counts a check as one usage probe (33 tokens, was 1).
- **Dashboard: force switch moves into the card menu**
  - The active card's action row keeps only "갱신". `강제 전환` is now in that card's `⋯` menu, shown in edit mode only.
  - An active card whose label differs from the proxy's global account still shows "이 계정으로 전환".
  - Closing the dialog returns keyboard focus to the card's `⋯` button, and card redraws keep it there.
  - With no session to move, the dialog states which sessions qualify.
- **UI, CLI, and docs: rewrite human-readable copy with short sentences and noun-form labels**
  - Behavior, commands, options, exit codes, and JSON output are unchanged.
  - Dashboard label renames: "띄운 봇" -> "부른 봇", "어디서" -> "출처", "리셋" -> "초기화", "못 읽음" -> "읽기 실패", and detail view "지금 조회" -> "갱신".
  - Update scripts that parse human-readable `cct` output because wording changed (for example, "토큰없음" -> "토큰 없음", "활성 프로필" -> "활성 계정"). Use `--json` for machine-readable output.
  - Result lines of `cct ls`, `cct status`, `cct doctor`, and `cct svc-429` are unchanged.
- **Dashboard: per-task cost across Claude, GPT, and Antigravity**
  - The new "작업별 비용" button next to the cost heading opens a table with one row per Orca workspace.
  - Columns show task name, starting bot, Claude, GPT, Antigravity, and API-equivalent total across 24 hours, 7 days, and 30 days, largest first.
  - Child runs started by a workspace session (headless runs, codex, agy) count for that workspace.
  - Bot spending outside any workspace appears as one "작업 없음" row per bot.
  - Requests with neither a folder nor a caller stay on one "모름" row at the bottom and are not spread across other rows.
  - Amounts tied to a caller by estimate stay in the total and also show as "그중 추정 $n". Models without a price show tokens only.
  - Nothing is counted twice: each column sums to the detail pages it comes from.
  - The Claude column sums the account pages, so it differs from the first screen cost, which counts only this machine's transcripts.
  - GPT and Antigravity pages previously used "추정" for two meanings. Now an estimated token count reads "토큰 수 어림", and an estimated caller reads "누가 불렀는지 추정".
  - Adds `dashboard/work.py` (keep next to `server.py`) and `GET /api/work`.
- **Dashboard: Antigravity detail page and caller tracking for codex and agy**
  - The Antigravity card opens project and model tables for 24 hours, 7 days, and 30 days from agy conversation files on this machine.
  - An answer written to several files counts once. Costs are API-equivalent at Google's published Standard prices; unpriced models show "단가 없음".
  - Workspace and repo rows on the GPT and Antigravity pages show the starting bot, like the Claude pages do.
  - Callers matched only by time show "(추정)". When there is no candidate or more than one, the bot is left out.
  - The page footer counts measured, estimated, and unknown requests.
  - Optional wrapper `cct-call.sh` (`cct-call.sh codex exec ...`) records time, calling Claude session, process id, and tool name to a private file, then becomes the tool with `exec`.
  - `cct-call.sh` never records arguments or prompts, never stops the command on a failed record, and is not installed by the installer.
  - Removes the line under the per-project title that listed where tokens were matched on these pages.
  - Adds `dashboard/callers.py` (keep next to `server.py`) and options `--agy-dir`, `--call-log`, and `--call-words`. `--no-tokens` turns all of them off.
  - The first start reads Claude transcripts once in the background.
- **Dashboard: faster refresh and fewer probes**
  - Benchmark setup: median time from press to new value on screen in a real browser, with upstream replaced by a stand-in using measured response times.
  - Full refresh of ten accounts drops from 4,028 ms to 1,462 ms, and each account appears as soon as it answers.
  - Single-account refresh drops from 2,028 ms to 1,381 ms. Remaining time is the other side's response time.
  - Provider refresh times drop: GPT 2,015 to 665 ms, Grok 2,016 to 1,390 ms, and Antigravity 6,029 to 4,945 ms.
  - Proxied 5h and 7d values appear without pressing refresh, about 0.2 s after logging (down from about 18 s). Headers carry no 7f value, so the card keeps the last one and states its age.
  - Skips asking an account again when 5h and 7d are under 1 minute old and 7f is fresh (15 minutes for full refresh, 1 minute for a card press). That rare press ends in about 13 ms.
  - Full and automatic refreshes skip an account with a rejected token until the wallet file changes, a day passes, or you press that card.
  - While you use the page, the dashboard reads ahead for GPT, Grok, and Antigravity every 2 minutes, capped at 80 reads a day and never above probes skipped that day, with growing gaps after failures.
  - The dashboard never reads ahead with probes that use account quota.
  - Each window keeps its measurement time, so a late answer no longer replaces a newer value.
  - Adds `GET /api/watch`. `POST /api/refresh` now also returns `live`, `held`, and `done`.
- **Dashboard: GPT account detail page**
  - Click a GPT card to open project (bot, workspace with task name, repo) and model tables for 24-hour, 7-day, and 30-day periods.
  - Reads local opencodex request logs and codex session files read-only, never modifying them.
  - Excludes requests from other machines, the web, or the app, and the page says so.
  - Costs are API-equivalent at OpenAI's published Standard prices, appear only on that account's card, and never add to Claude totals. Unpriced models show "단가 없음", not $0.
  - Matches each request to a card by the weekly limit's reset time without opening credential files. Missing or conflicting evidence goes under "GPT · 계정 모름" instead of guessing.
  - Unreadable records show "못 읽음", and requests without a token count show "토큰 기록 없음", not zero.
  - Adds `dashboard/calls.py` (keep next to `server.py`) and options `--codex-log` and `--codex-dir`. `--no-tokens` turns this off too.
- **Dashboard: simplified per-project panel header**
  - Removes the line under the per-project title that summed requests with no transcript by evidence grade, so the panel starts with the bars.
  - Keeps the small text under each bar (calling bot, task name, amounts per grade) and all server responses unchanged.
- **Dashboard: in-memory cell cache and stale-data notices**
  - Folds usage into 15-minute memory cells and re-reads only cells touched by a write. Finished responses stay cached and return 304 while unchanged.
  - Median times on one machine (480k transcript rows, 315k proxy rows): largest account detail 2,771 ms to 0.3 ms, 30-day token totals 109 ms to 0.4 ms, first browser card 134 ms to 7 ms.
  - Totals and counts stay unchanged. The first read after restart still takes 2 to 4 s and runs in the background at start. The HTML page takes about 1 ms longer because it carries first-screen data.
  - If one source fails, the rest keeps updating and the top bar names the stale part and its age.
  - If `cct ls` times out, the page reports it could not read the account list and retries at once instead of saying no account is registered.
  - Pressing a switch shows `전환 중` at once and activates the card only after server confirmation. A switch pressed during another job waits up to 10 s, then drops with a notice.
  - The session list loads the first 10 rows and shows the count and cost of the rest. Hidden tabs stop polling.
  - Adds `dashboard/cells.py` and `dashboard/published.py` (keep next to `server.py`).
- **Dashboard: accurate window labels and mobile-readable detail page**
  - GPT accounts with only a weekly limit now show it as 7d instead of always naming the first window 5h.
  - Windows take their name from the length the response reports; stored values correct at the next usage check.
  - Accounts measured by the 7-day window no longer say 5h in the analysis section, and their window table shows the end date.
  - Unifies labels to "그 외" (was also "바깥") and "7일 프리미엄 (7f)" (was also "7일 Opus"). The collapsed hidden-accounts line counts "토큰 무효" and "조회 실패" separately.
  - Narrow screens stack each row of the window and session tables so end times, session ids, and costs are not cut off. Titles, the subscription form, and chart buttons no longer break or leave their card.
  - Shares rounding to 0% stay in the bar but leave the legend. Large amounts get thousands separators, cards state why `강제 전환` is off, and four accounts display two by two.
- **Dashboard: deterministic bot names for shared bot folders**
  - Sessions started from a bot folder used by two bots in turn now always name the bot of that time instead of depending on which request was looked up first.
  - Costs were not affected.
- **Switch timing, probe accuracy, and 1-hour cache pricing**
  - `cct use` and `cct proxy use` answer after the proxy applies the new account (about 0.4 s, at most about 5 s), and cct reports if the proxy or another connected machine does not apply it in time.
  - Before, a request started right after the answer could still go to the old account and write its prompt cache there.
  - Switches made while the proxy reads the previous state are no longer missed, so the proxy does not stay on the old account until the next change.
  - A 429 arriving after the global account changed retries on the current account, not the first fallback account, so it no longer overrides your chosen account.
  - The usage probe requests 1 output token instead of 32 and skips a second call with the same rejected token after a 401. The dashboard says "토큰 무효" (invalid) only for 401 and "조회 실패" for other failures.
  - Probe responses without a utilization window (for example, 529) now report `no_response`, not `ok`. `cct check` with no registered accounts returns `2` instead of `0`.
  - A 429 block clears only when confirmed by a probe (premium probe 200 and a 7d window status). Dashboard alerts stay on for windows that were not measured.
  - The proxy drops forwarding for requests with cut-off or stalled bodies and logs input usage when a client disconnects before the first event.
  - The request log records 1-hour cache writes (`cw1h`) for 1-hour dashboard pricing. Prior log lines keep their previous 5-minute price, so past totals do not change.
- **Dashboard: full-path project grouping and recognizable names**
  - The account detail per-project table now groups by full path instead of only the last folder name, preventing subfolder splits and same-name repo merges.
  - Workspaces show as `repo / workspace` with task name and starting bot, bot folders show the bot's current name, and names persist after a bot or workspace is deleted.
  - Sessions keep counting for the bot or workspace they started in. Rows that used to be `-` (proxied requests with no transcript) now say so and name the tool.
  - The table expands past the top 8 rows. Names come read-only from `~/.orca` (`--orca-dir`) when present, otherwise from paths.
  - On the next start, the dashboard reads all transcripts once more to fill full paths without changing costs. Adds `dashboard/projects.py` (keep next to `server.py`).
- **Proxy attribution for transcript-less calls**
  - The proxy log now records the Claude Code session id (`sid`) and parent session (`parent`).
  - The session hook adds the parent session id (`/_cct/from/<session id>`) to the base URL in a session's Bash environment. The proxy strips it so Anthropic never receives it.
  - Direct calls carry no mark, and `ANTHROPIC_CUSTOM_HEADERS` stays untouched.
  - Account detail counts helper calls for their session's project and lists transcript-less `claude -p` calls under the calling bot or workspace.
  - You can list older requests by source with an evidence grade from a source table (`--sources-dir`).
  - Update the proxy before the hook (`install.sh` copies both; restart the proxy). Older proxies on other machines keep working.
- **Logs and alerts: noise reduction and failure detail**
  - Dashboard alerts order values by header arrival time and settle over 2 minutes, preventing flapping from parallel responses or slow trailing responses.
  - Cleared alerts record the current value or window reset, and alerts on idle accounts end with their window.
  - HTTP 401 now uses its own `token_invalid` state in `cct usage`, on cards, and in alerts. `no_response` means only unmeasured usage and no longer suggests replacing the token.
  - The dashboard log omits successful reads and closed browser tabs. It adds start (commit), stop, slow reads, scan summaries, and skipped broken lines.
  - Repeated usage lookups in the run log fold into one line a day.
  - The proxy service log drops tracebacks when clients hang up, adds timestamps, and records start, stop, and why the global account changed.
  - The proxy request log records failure reasons (`err`, kind only), including failed API connections, and keeps 20 MB instead of 5 MB. The global-account menu lists the last 24 hours by kind.
  - Adds `cct proxy history` showing when the global account changed, from what to what, why, and who asked.
  - Orca-started sessions and daemon token requests are no longer recorded as SSH just because the daemon inherited `SSH_CONNECTION`.
- **Zero-drop `cct proxy restart`**
  - `cct proxy restart` updates proxy code without cutting in-flight requests on macOS and Linux.
  - The running version must already support finishing its requests, so the first update to this version still needs a normal restart.
- **Dashboard: shorter main screen layout**
  - Orders the main screen as account cards, providers, cost, and folded details.
  - Removes the active-account tile, switch suggestion, next-reset tile, reset timeline, alert tile and strip, server address and version, and footer.
  - The server still evaluates alerts and sends macOS notifications.
  - Places the active account card first with stronger visual emphasis while keeping the saved card order unchanged.
  - Groups today, 7-day, and 30-day cost in one block with the daily chart; the period picker no longer changes those three numbers.
  - Shows diagnostics as one expandable line only when `cct doctor` reports a problem or returns nothing. Folds the per-model token table, run log, and probe counts.
  - Moves org and token-check status to the account detail page. Invalid tokens still show on the card, and the hidden-accounts row shows failed probes.
  - Moves provider disconnect into the card menu. The four provider cards sit in one row on wide screens and drop to two columns, then one, before text cuts off.
- **Dashboard: Opus 5.6 and Sonnet 5.6 pricing**
  - Adds prices for Opus 5.6 and Sonnet 5.6 (https://platform.claude.com/docs/en/about-claude/pricing, checked 2026-12-27).
  - Previously, they silently priced as Opus 5 (too high on all token types) and Sonnet 5 (too high on cache reads).
  - Next start re-prices stored usage in place, each row at its own model's price; other models' prices stay unchanged.
- **Dashboard: labels for estimated model prices**
  - Models without a price entry still price at the closest older version and count in all totals, while the cost block and account detail page now name the model and price used.
  - Estimated rows are marked in the model table, model bars, and request list. With no estimates, the screen is unchanged.
  - IDs adding only a date, `-0`, `-latest`, or `[1m]` count as the same version and get no estimate label.
  - Adding a price entry re-prices stored usage on the next start and removes the label.
  - Adds own entries for Opus 4.1 and Sonnet 4.5/4.6 (same prices as before) and fixes dated `claude-fable-5-2026...` IDs being priced as Fable 5.2.
- **Dashboard: `CCT_DEFAULT_LABEL` forwarding**
  - Passes `CCT_DEFAULT_LABEL` from the server environment to cct, fixing permanent `default: unresolved label` failures in diagnostics when the default label is not `main`.
  - Set it in the launchd plist's `EnvironmentVariables`. Nothing else is inherited.
- **Dashboard: non-blocking background refresh**
  - Refresh buttons (all accounts, per account, GPT and Grok cards) start collection in the background and return at once, keeping other buttons usable like the Antigravity card.
  - The page follows each refresh to completion and reports success or failure with failed labels or the reason.
  - Only one account collection runs at a time; pressing another account refresh starts nothing (`started: false`) and says so.
  - Disconnecting or reconnecting a GPT or Grok card mid-lookup discards that lookup's late usage and rotated tokens. Removing, renaming, or overwriting an account returns 409 while probed.
  - `state` adds `refresh_started_at`, `refreshed_at` (last collection where at least one account succeeded), `refreshing_labels`, and `refresh_failed`. Header last-refresh time ignores failed probes.
- **Dashboard: semantic color roles and non-color state markers**
  - Surfaces and text use neutral dark gray. Sky marks the active account, main actions, and the second series in two-series charts.
  - Lavender marks data and normal state (usage bars, cost bars, 5h line). Yellow marks warning and red marks critical.
  - State no longer depends on color alone: warning shows ▲ and critical shows ■ on meters, badges, alert pills, and the account detail page.
  - Text meets WCAG AA contrast, and small text is no longer dimmed with opacity. Layout stays unchanged except for a slightly wider window-label column.
- **Dashboard: Antigravity provider card**
  - Shows Google Antigravity quota (5h and 7d used percent, reset times) for both model groups in the providers row.
  - Runs the installed, unmodified CLI (`agy usage --json`) and never reads token files or keychain entries. Usage only: no login, account switching, or proxy link.
  - Reads run in the background, share one run, and have a 20 s limit.
  - Separately reports not installed, login needed, timeout, and unexpected output while keeping the last good values visible with their timestamp.
  - Adds `--agy` for the binary path (default: `PATH`, then `~/.local/bin/agy`). `--no-providers` turns the card off too. The server now cleans up on SIGTERM.
- **Dashboard: second GPT provider card**
  - Adds a second GPT card (`openai`, `openai-2`) in the providers row so two OAuth-linked ChatGPT accounts show side by side (usage only; no Codex CLI switching or proxy link).
  - Existing providers files load into the first card unchanged.
  - Linking an account already linked in the other card returns 409. Starting a GPT login while the other card's login is pending returns 409 `port_busy` without breaking it.
  - Pending cards show a "취소" (cancel) button to end login. Full usage refreshes continue past a failing card, and OAuth error callbacks require a matching `state`.
- **Unified account switch across sticky label, proxy, and helper sessions**
  - On the proxy master, `cct use <label>` and the dashboard card button now move the local proxy's global account on every machine and mark running helper-mode sessions for a forced switch.
  - Before, it changed only the sticky label and left proxied runtimes on a 429 fallback account. `cct proxy use` performs the same switch, including the sticky label.
  - Blocked accounts are refused before anything changes. On remote machines and without a proxy, `cct use` behaves as before.
  - `/api/use` and `/api/proxy/use` return `proxy`, `lines`, and `notes` (runtimes not reached by the switch) for the toast and proxy menu. Removes "전 기기 이 계정으로" from the card menu.
- **Usage history: isolation from stale statusline values**
  - With a proxy config present, the dashboard never reads the statusline cache (before, it resumed after 10 minutes of idle proxy traffic and wrote stale values to a session's start label).
  - Drops any cached value lower than a known value for the same window.
  - Adds a `src` column (`probe`, `proxy`, `statusline`) to history rows. Existing databases migrate once, keeping `src` empty on old rows.
- **Dashboard: proxy-measured machine and tool attribution**
  - Where the local proxy log covers a window, each response utilization-header rise splits across requests finished since the previous rise by machine and tool, weighted by API-equivalent cost (solid segments).
  - Earlier parts of the window keep the tokens-per-1% estimate labelled "(추정)", and ledger-based guesses are labelled "(장부 추정)".
  - Conversations in local logs count for this machine even when driven over SSH (daemons such as the Orca server can inherit SSH origin); the session table shows only "SSH 표시 <machine>".
  - Adds `origin_est` and `proxy_from` on windows, plus `origins_est` and `proxy_from` in `/api/split`. `origin_pct` now holds measured shares only.
- **Proxy client classification and response duration**
  - Log lines add `client`: `cc:<entrypoint>` for Claude Code, `cc-compat` for tools copying its user agent without a session header, otherwise the user agent's first product name.
  - The `client` field does not include raw user agents, versions, or session ids.
  - The dashboard stores `dur_ms` and `client` and re-reads the log once to fill existing rows.
  - Removes the ` · 프록시` suffix; proxy-only requests now show as `<machine>[ · <tool>]`.
- **Dashboard: short device names**
  - Optional `~/.claude/cct-device-names.json` (`{"original name": "alias"}`, `--device-names`) shortens machine names in the "where" legend and proxy menu.
  - See `dashboard/device-names.example.json` for an example. Names not in the table show as before.
- **Optional local proxy with Mac master**
  - Adds `cct-proxy.py` (standard library only, `uv run --script`), installed next to `cct.sh` by `install.sh` and off until `cct proxy install`.
  - Runs on `127.0.0.1:8781` on each machine, swapping only incoming `Authorization` for the global account's token and streaming responses unbuffered.
  - The Mac proxy doubles as master (`127.0.0.1:8782`) using `<wallet>.fallback/proxy` (epoch, version, label). Remote proxies receive labels and tokens over long-poll and keep them in memory only.
  - On 429, the proxy retries the same request on the next fallback account before sending anything. The master records the block (shared with cct fallback, one probe) and moves every machine to the next account.
  - Only a 429 whose unified rate-limit status is `rejected` counts; a 429 without quota headers passes back unchanged.
- **New `cct proxy` commands**
  - Adds `state [--json]`, `use <label>`, `pair <machine> --master <URL> --out <file>`, `unpair`, `devices [--json]`, `install`, and `uninstall`.
  - Reserves `proxy` as a command name. Launch an existing `proxy` label with `cct run proxy`; the dashboard can no longer activate, remove, or rename it.
- **Automatic proxy routing in `cct`**
  - When proxy healthz answers, `cct` passes `ANTHROPIC_BASE_URL` to claude without the fallback helper. Without an answer, cct starts the old way.
  - Shell paths that apply the active account export `ANTHROPIC_BASE_URL` too, marked with `CCT_PROXY_URL` and removed only when it still matches.
  - Adds environment variables `CCT_PROXY` and `CCT_PROXY_CONFIG`.
- **Dashboard: local proxy controls and log ingestion**
  - Adds a "전역 · <label>" button with per-machine status (applied, waiting, offline) to switch the global account in edit mode (`GET /api/proxy`, `POST /api/proxy/use`).
  - Loads the proxy request log into the dashboard database and attributes messages to the serving account by request-id.
  - Requests without a local conversation log show as a "<machine> · 프록시" share.
  - Reads utilization from response headers instead of the statusline cache while the proxy runs. Adds `--proxy-config`.

## Unreleased - account fallback

- **Service 429 fallback**
  - Adds `cct svc-fallback <service> on|off` (off by default) and `POST /api/svc-fallback`. The service menu gains a "429 때 폴백 순서 따르기" toggle, and the button shows `↻` when on.
  - Adds `cct svc-429 <service> <label> <epoch>` for a service-side watcher to call on a 429.
  - When the report matches the current assignment (same label and token, at least 30 s after assignment and after enabling fallback), cct blocks the label in the shared fallback state. One probe extends the block to the reset time.
  - cct then moves `auth/token` to the next account in fallback order and logs `{"ts","label","reason":"rate_limit","from"}` to `assign.jsonl`.
  - `svc-use`, `svc-fallback`, and `svc-429` share the fallback lock. `svc-ls` reports `fallback` and prefers the assigned label when two labels share a token.
- **Outside service account assignment**
  - Adds `cct svc-use <service> <label|--clear>` to atomically write the chosen setup-token (mode `600`) to `~/.claude/cct-services/<service>/auth/token`.
  - Appends `{"ts","label"}` (no token) to `assign.jsonl`. Works only for a service that created `auth/` itself, writing the token with shell builtins only so it never reaches the dashboard.
  - Adds `cct svc-ls [--json]` showing each service's label and state (`ok`, `unmatched`, `unset`).
  - The dashboard adds a `<service> · <label>` button next to "전체 갱신" to switch accounts in edit mode (`GET /api/services`, `POST /api/svc-use`).
- **Dashboard: tailnet machine names for SSH origins**
  - Names SSH origins by their tailnet machine name (first MagicDNS label set in the admin console) instead of OS host name, so a Windows PC shows `home-pc` rather than `DESKTOP-XXXX`.
  - Runs `tailscale status` with `TAILSCALE_BE_CLI=1`. Without it, the macOS app-bundle CLI tried to start its GUI under launchd, returned no JSON, and every SSH origin fell back to its raw IP.
- **Outside service usage tracking**
  - Adds offline `cct label-of` to read a token on stdin with shell builtins only and print its wallet label (exit `0` match, `1` no match, `2` usage, `3` unreadable wallet).
  - The dashboard reads `~/.claude/cct-services/<name>/` (`--services-dir`): Claude Code-format transcripts stripped to a key whitelist under `projects/`.
  - Also reads `sessions.jsonl` mapping session IDs to labels with `origin: "svc:<name>"`. Usage counts with real token numbers and shows as `<name> · 서비스` in the "where" split.
  - Host `cct-sessions.jsonl` records win on conflicts, service records never move `tracking_since`, and symlinks are never followed.
- **Dashboard: "where was it used" utilization split**
  - Account cards and detail views split current window utilization into pre-tracking share, per-machine shares, and `cct-token.sh` ledger estimates.
  - Any remaining utilization counts as outside use (web, app, anything not launched via cct). Adds `GET /api/split`.
  - `cct-session-hook.sh` now records `origin` (`local` or `ssh:<client IP>`), named via `tailscale status`.
  - The window table shows the same split per window.
  - The timeline stacks bars by model or origin, toggles the external estimate and utilization line, and stacks the token-converted external estimate on top of the bars.
  - The session table adds origin, project, branch, and an opt-in session title (`settings.show_titles`, off by default).
- **`cct-token.sh` usage ledger**
  - Appends `{ts, label, from, caller}` to `cct-token-log.jsonl` next to the wallet on every token handoff (mode 600, no token values, rotates once past 5MB).
  - `CCT_TOKEN_LOG` changes the path and `off` disables it. Logging failures never affect the token on stdout.
- **Dashboard: plans without a 5h limit**
  - Accounts whose latest probe has no 5h window compute detail, split, and timeline views on the 7-day window and read "해당 없음" on the 5h meter.
  - Cards show a plan badge from the monthly price setting ($100 Max, $200 Ultra), or auto-detected otherwise.
  - Windows opened before tracking report that pre-tracking share separately. Without a closed window to calibrate tokens-per-percent, "outside" shows as unknown instead of 0.
- **Dashboard: updated pricing table for current models**
  - Updates pricing from platform.claude.com (checked 2026-11-29), adding Opus 5.5, Sonnet 5.5, Haiku 5.5, Fable 5.1/5.2, and the Opus/Sonnet 4.x lines.
  - Previously, 5.5/5.2 models silently priced at older prefixes (Opus 5, Sonnet 5, Fable 5), and Haiku 5.5 had no price. Fixes Opus 4.8 ($5/$25, was $15/$75).
  - Haiku 5.5 requests with prompts (input + cache) exceeding 100k tokens use long-context prices.
  - Next start re-prices stored token rows in place and re-reads remaining logs while keeping history from already-deleted Claude Code logs (previously wiped on every pricing or schema change).
  - When the same request appears twice (forked subagent logs copy the parent's last response mid-stream), the dashboard keeps the completed copy with more output tokens.
  - Checked 2026-11-29 against an independent log recomputation: identical per model over 29 days.
  - Claude Code's own session counter runs about 4% higher because some background calls (session titles, interrupted requests) leave no usage in the logs.
- **Dashboard: "edit mode" label rename**: Renames "write mode" to "edit mode" (편집 모드). The `X-CCT-Write` header and `?write=1` URL stay the same.
- **Dashboard: account card reordering in edit mode**
  - Drag a card by its handle (⠿, edit mode only; supports touch, edge auto-scroll, and `Esc` cancel) or press `Alt`+arrow keys on the handle. The new order saves on drop.
  - Alternatively, open "카드 순서" from the `···` menu to reorder with up/down buttons.
  - Card order affects only the dashboard (not fallback order or wallet); unlisted labels follow in wallet order.
  - Adds edit-gated `POST /api/card-order` (`{labels}` or `{reset: true}`), stored as `settings.card_order` and preserved across `rename` and `rm`.
- **Dashboard: hiding account cards in edit mode**
  - Adds "카드 숨기기" to the card `···` menu. Hidden accounts fold into a collapsed "숨긴 계정 N개" row and return via "다시 보이기" in edit mode.
  - Hiding is view-only: wallet, fallback order, and auto refresh stay unchanged, while hidden accounts leave the recommendation, nearest-reset tile, and reset timeline.
  - The active account always stays shown.
  - Adds write-gated `POST /api/hide` (`{label, hidden}`), stored as `settings.hidden` in `cct-dash-state.json` and carried through `rename` and `rm`.
- **Automatic 429 fallback for cct-launched sessions**
  - Launches claude with `--settings` carrying `apiKeyHelper` (`cct-fallback.sh helper`) and a `StopFailure` hook (`cct-fallback.sh stopfail`), without editing `~/.claude/settings.json`.
  - On 429 (`"error":"rate_limit"`), the hook blocks the account for 30 minutes and writes the first usable fallback account into the run's state before any network call.
  - A background `cct usage --json` probe then extends or clears the block.
  - The helper waits 3 seconds after its first call, and cct sets `CLAUDE_CODE_API_KEY_HELPER_TTL_MS` to 0 for that claude only (keeping a set value and warning if above 0).
  - The first retry already uses the new account (measured on Claude Code 2.1.332, see `docs/fallback-spike.md`).
  - Only a 429 switches automatically: resets, order changes, and utilization never move a running session, and a 401 is left to a forced switch.
  - If every candidate is blocked, the session stays put. The turn that got the 429 still fails; send it again.
- **New `cct fallback` command**
  - Adds `show [--json]`, `order <label>... | --reset`, `switch <label> <run-id>... | --all`, and `unblock <label>`.
  - Default order is all wallet labels in name order, frozen into `<wallet>.fallback/order` on first use; labels added later append at the end.
  - Reserves `fallback` as a label name (use `cct run fallback` for an existing label with that name).
- **Fallback launch behavior**
  - Passes run ID, absolute wallet path, active file, and helper TTL to claude only via `/usr/bin/env`, never exporting them into the shell.
  - Replaces a blocked start label, with a warning, using the first usable account in fallback order.
  - Without a label, `--resume <id>`, `--resume=<id>`, or `-r <id>` starts on that session's last account from `cct-sessions.jsonl`.
  - Merges user `--settings` (argument or `CCT_CLAUDE_FLAGS`, JSON or file) into one 0600 file in the run's state directory, never as JSON in argv.
  - If user `--settings` already has `apiKeyHelper`, cct warns and runs without fallback.
  - If the helper script (`CCT_FALLBACK_SCRIPT`, default `~/.claude/cct-fallback.sh`) is missing, cct warns once and launches the old way. `CCT_FALLBACK_DEBUG=1` logs labels, times, and reasons only.
- **Session hook fallback awareness**
  - Records the run's current account, session ID, and claude PID so compact and resume after a fallback do not re-record the start account.
  - Child `claude -p` sessions keep recording `CCT_LABEL` and do not touch the run.
- **Fallback state sync for `cct add`, `rm`, and `rename`**
  - Keeps fallback state consistent by clearing blocks on a new token, dropping removed labels, and renaming labels in the order, blocks, and running runs.
- **Installer fallback setup (`install.sh`)**
  - Installs `cct-fallback.sh` (mode 700) before replacing the launcher and aborts without touching the launcher if that fails.
  - Remote install now downloads four files, and `tokens.env.fallback/` is added to the ignore lists.
- **Dashboard: fallback settings and force switch**
  - Adds a "fallback settings" dialog (order, include, move up/down, block status, unblock, reset to name order, save).
  - Replaces the active card's copy button with "force switch" (copy stays in the card menu).
  - Backed by `GET /api/fallback` and write-mode `POST /api/fallback/order`, `/switch`, and `/unblock`. `--fake` adds a neutral fallback fixture.

## Unreleased - keep Claude Code feature flags

- **Removal of `DISABLE_TELEMETRY` from labeled runs**
  - Labeled runs no longer set `DISABLE_TELEMETRY`. Claude Code 2.1.330 treats it (like `DO_NOT_TRACK`) as "feature-flag evaluation is off".
  - Flags then fall back to defaults unless `CLAUDE_CODE_GB_DISK_CACHE_WHEN_TELEMETRY_OFF` is set, and remote session takeover fails with "cannot be received while feature-flag evaluation is off".
  - Removing this variable lifts that one blocker; whether flags refresh and remote takeover works with a `setup-token` token is not verified yet.
  - The default web-feature block now exports only five flags: `CLAUDE_CODE_DISABLE_ADVISOR_TOOL`, `DISABLE_ERROR_REPORTING`, `DISABLE_BUG_COMMAND`, `DISABLE_FEEDBACK_COMMAND`, and `CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH`.
  - All three default paths (`_cct_apply_env`, sticky rotation, `CCT_STICKY=0` launch) unset inherited `DISABLE_TELEMETRY`, matching the `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` migration.
  - This prevents values left by an older cct in a long-lived shell from reaching child `claude`.
  - Shell start-up, `cct <label>`, `cct use`, `cct refresh`, and `cct add` of the active label clear it in the current shell; `CCT_STICKY=0` removes it from the child only.
  - Three short `claude -p` runs with a `setup-token` token and telemetry on exited 0 with no 401 in debug logs (only the bootstrap 403 for tokens without profile scope, also seen with telemetry off).
  - To keep telemetry off for one run, prefix `claude` (`DISABLE_TELEMETRY=1 claude ...`).
  - In bash, prefixing `cct` (`DISABLE_TELEMETRY=... cct <label>`) can leak the parent shell's value to the child.

## Unreleased - bento dashboard

- **Dashboard: bento grid layout**
  - Redesigns the layout as a 6, 4, or 2 column bento grid and turns the active-account bar into a 2x2 tile.
  - Adds hero tiles for today, 7-day, and window cost; 7-day cost shows change against the previous 7 days when the window covers 14+ days.
  - Adds hero tiles for active alert count, recommended switch, nearest reset with a window-elapsed ring, and doctor summary.
  - Splits the token panel into a daily-cost chart and a model table.
- **Dashboard: targeted motion and reduced-motion support**
  - Runs motion only on changed elements (bar width, number count, sparkline redraw, alert-count bump) plus a one-time tile reveal on first load.
  - The connection dot pulse is the only loop, and `prefers-reduced-motion` disables all motion.
- **Dashboard: dynamic meter threshold ticks**: The 65/90 tick marks on meter tracks now follow configured thresholds.
- **Dashboard: expandable detail tables**
  - The 5h-window and session tables show the latest 10 rows with a "show N more" toggle whose state stays across refreshes and resets on account switch.
  - The 5h-window table no longer drops rows past 12.
- **Neutral fixture screenshots**: Retakes screenshots in fixture mode with neutral fixture labels, so no blur is needed.

## Unreleased - neutral default label

- **Default label changed to `main`**
  - The built-in default label (used when `CCT_DEFAULT_LABEL` is unset) is now `main`.
  - Installs relying on the previous built-in default should set `CCT_DEFAULT_LABEL` explicitly before sourcing `cct.sh`.
- **Neutral example labels**: Examples, docs, and test fixtures now use neutral labels (`main`, `alt1`, `alt2`, ...).
- **Screenshot cleanup**: Removes an unblurred screenshot from `dashboard/screenshots/`.

## Unreleased - per-account usage detail

- **`CCT_LABEL` environment propagation**
  - `cct <label>`, `cct run`, `cct use`, `cct refresh`, and new-shell auto-load pass `CCT_LABEL=<label>` alongside the token.
  - `cct off`, removing the active account, and `cct refresh` with no active label clear it.
- **Session tracking hook (`cct-session-hook.sh`)**
  - Installs a Claude Code SessionStart hook to `~/.claude/` (mode `700`).
  - Appends `{ts, session_id, label, source}` to `~/.claude/cct-sessions.jsonl` (mode `600`), plus `cwd` when it can be written back as JSON safely.
  - Writes no token, conversation content, or stdout, and always exits 0.
- **Installer hook registration (`install.sh`)**: Registers the hook in `~/.claude/settings.json` idempotently while keeping existing settings. Opt out with `CCT_NO_SESSION_HOOK=1`.
- **Dashboard: per-account detail page**
  - Clicking an account card opens `#/account/<label>`, backed by `GET /api/account?label=&days=[&session=]`.
  - Shows 5h windows with limit-hit time and external-usage estimate, 15-minute token timeline, sessions and requests, and model and project breakdowns.
  - Adds `at`/`session`/`project` and rate-limit events to the token DB schema; existing DBs rescan once.
- **Dashboard: subscription plan multiple**: Per-account monthly subscription price (`plan_usd`, entered on the detail page) shows this month's API-equivalent cost as a multiple of the plan.
- **Dashboard: passive statusline utilization**
  - Reads 5h and 7d utilization for accounts with a running session from the Claude Code statusline cache (mapping session id -> label via the session hook).
  - Dates values by the cache file's mtime and never overwrites a newer probe. Makes no probe calls and uses no quota.
- **Extra wallet keys in `cct doctor`**: Accepts other `NAME=value` env lines in the wallet and counts them as `other key(s)` instead of failing.

## Unreleased - portable Claude account wallet

### Product contract

cct is now documented as a **Portable Claude Account Wallet / 휴대용 Claude 계정 지갑**. It is not a proxy, orchestrator, automatic router, or load balancer.

Authenticate each Claude account once with `claude setup-token`, keep long-lived tokens in a local wallet outside Git, and switch explicitly with `cct <label>` on macOS, Linux, or WSL2.

Setup-token lifetime and provider policy may change; this release does not promise a fixed lifetime or permanent access.

Reissue expired, revoked, or exposed credentials for that account and replace them with `cct add <label>`.

| Command | Contract |
|---|---|
| `cct [claude args...]` | Launch the sticky active label, or the default label |
| `cct <label> [claude args...]` | Select an account explicitly and forward Claude arguments |
| `cct run <label> [claude args...]` | Launch a label explicitly, even when it is a reserved command |
| `cct ls` / `cct list` | List account labels without token values |
| `cct add <label>` | Register or replace a setup-token via hidden input |
| `cct rm <label> [--force]` | Confirm and remove an account |
| `cct rename <old> <new>` | Rename an account without changing token bytes |
| `cct status` | Show local wallet and Claude metadata without network access |
| `cct doctor` | Report deterministic local `PASS/WARN/FAIL` health checks |
| `cct check [label]` | Validate token(s) with a real Claude call |
| `cct fp [label]` / `cct who [label]` | Compare account fingerprints with a real call |
| `cct usage [--json] [label\|--all]` | Show subscription 5h/7d/7f(premium) utilization and reset from real-call rate-limit headers; `--json` emits one JSON object per label |
| `cct use <label>` | Switch the sticky active label without launching claude |
| `cct active` | Show the sticky active label |
| `cct refresh` | Re-apply the on-disk active label to the current shell environment |
| `cct off` | Clear sticky state and current-shell cct auth variables |
| `cct help` | Show the built-in command contract |

- **General command errors**: `1` for runtime or state failure, `2` for usage or label errors.
- **`cct check` exit codes**: `0` for valid, `1` for invalid or unavailable, `2` for a missing token.
- **`cct doctor` exit codes**: `0` when there is no FAIL, `1` for health failures, `2` for invocation misuse.

### Changed

- **Auto-update preservation in web-feature block**
  - Labeled `cct <label>` runs no longer export `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`, which also disabled Claude Code auto-update.
  - Sets the narrower `DISABLE_TELEMETRY`, `DISABLE_ERROR_REPORTING`, `DISABLE_BUG_COMMAND`, and `DISABLE_FEEDBACK_COMMAND` instead.
  - Keeps `CLAUDE_CODE_DISABLE_ADVISOR_TOOL` and `CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH` unchanged, so nonessential web calls stay blocked while auto-update works.
  - `CCT_DISABLE_WEB_FEATURES=0` still opts back in.
  - Every label-applying path (default block, `CCT_DISABLE_WEB_FEATURES=0` opt-out, and `cct off`/`cct refresh`/`cct rm` clears) unsets inherited `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`.
  - This prevents a stale flag left by an older cct in a long-lived shell from leaking into child processes and keeping auto-update off.
- **Generic flag ownership**
  - `DISABLE_TELEMETRY`, `DISABLE_ERROR_REPORTING`, `DISABLE_BUG_COMMAND`, and `DISABLE_FEEDBACK_COMMAND` are generic Claude Code variable names.
  - `cct off`, `cct rm` of the active account, `cct refresh` with no active label, and `CCT_DISABLE_WEB_FEATURES=0` clear them in that shell even if you set them yourself.
  - Sticky label launches (`cct <label>`) overwrite those variables with `1` even if you set a different value.
  - To turn auto-update off on purpose, set `DISABLE_AUTOUPDATER=1` yourself; cct never reads or writes it.

### Wallet safety

- **Atomic writes and rolling backup**: All wallet mutations use a mode-`600` same-directory temporary file, atomic replace, and a mode-`600` rolling backup at `tokens.env.bak`.
- **Serialized lock handling (`tokens.env.lock/`)**
  - Serializes changes; every live owner PID stays busy regardless of the recorded epoch's age.
  - A later mutation reclaims only valid owner metadata whose PID is dead after rechecking that the owner still matches.
  - The epoch is diagnostic data, not a timeout; diagnostics report lock state without recovering or modifying it.
- **Transactional `rm` and `rename`**: Updates wallet and active state as a recoverable transaction; an active-state failure restores the verified wallet backup.
- **Offline diagnostics**: `status` and `doctor` run offline and redact credentials.
- **Safe reinstall and ignore coverage**: Reinstall preserves the wallet, rolling backup, active state, and in-progress lock/temp files. Ignore coverage includes all of those credential-bearing paths.
- **Plaintext credential handling**
  - The plaintext wallet and backup remain password-sensitive.
  - Use mode `600`, full-disk encryption, and encrypted transfer such as a password manager. Never use plaintext cloud sync or Git, and keep them out of `/mnt/c` on WSL2.

### Account lifecycle

- **Reserved-name launch escape**: Adds `cct run <label> [claude args...]`, including a compatibility escape for legacy accounts whose labels collide with commands.
- **Account removal and renaming**: Adds confirmed or forced `cct rm` and atomic `cct rename`.
- **Offline inspection and health checks**: Adds offline `cct status` and deterministic `cct doctor`.

### Security & correctness remediation

Verified-bug remediation across `cct.sh` and `install.sh`.

### Breaking changes

- **`cct check` exit codes**
  - Returns a non-zero exit code on failure (previously always `0`).
  - Per label: `0` valid, `1` invalid or unreachable, `2` no token. Full `cct check` (no label) returns `1` if **any** account has a problem, else `0`.
  - Wrappers that relied on `cct check` always succeeding will change behavior.
- **Setup-token requirement for bare `cct` (no keychain fallback)**
  - Running bare `cct` injects the default label's setup-token (`CCT_DEFAULT_LABEL`, default `main`) instead of clearing the ambient token and falling back to the `claude` keychain or `/login` profile.
  - Every `cct` entrypoint stays on a long-lived `setup-token`, so stale or expired keychain logins no longer surface as 401.
  - Always overrides a stale exported `CLAUDE_CODE_OAUTH_TOKEN`. If the default label has no token, `cct` errors out instead of using the keychain.
- **Sticky active profile (default on)**
  - `cct <label>` remembers the chosen label, runs `export` for its token in the current shell, and writes the label to `cct-active` next to `tokens.env` (override with `CCT_ACTIVE_FILE`).
  - Every new shell auto-loads it on source. Plain `claude`, `cc`, and new terminals stay on the last selected account until you run `cct <other>` or `cct off`.
  - Bare `cct` follows the active profile and falls back to `CCT_DEFAULT_LABEL`. Set `CCT_STICKY=0` for the old per-process inline behavior.
- **Strict label rules**
  - Labels must match `[a-z0-9_][a-z0-9_]*`. Rejects dashes, uppercase letters, spaces, `@`, and non-ASCII labels.
  - Rejects labels colliding with subcommands (`help ls list add run rm rename status doctor check fp who usage use off active refresh`).
  - `cct`, `cct check`, and `cct fp` share this validation, so invalid labels cannot alias an existing normalized token key.
- **Reserved `use` label**
  - `cct use <label>` switches the sticky active label without launching claude, moving `use` into the reserved list (`cct add use` is rejected and `cct use` no longer launches that account).
  - A legacy wallet holding a `use` label keeps its token and stays launchable with `cct run use`; `cct rename use <new>` restores plain `cct <label>` access.

### Migration

If your existing `tokens.env` uses a dashed or uppercase label, use the normalized lowercase key shown by `cct ls` (for example, old `a-b` becomes `ab`).

You can also re-add the account under a clean `[a-z0-9_][a-z0-9_]*` label.

### Fixes

- **install.sh / H1 (global excludesfile preservation)**
  - Reads any pre-existing global `core.excludesfile` (guarded so `set -eu` cannot abort on a missing key), tilde-expands a stored `~`-path, and appends ignore patterns without changing the config.
  - Sets `~/.gitignore_global` only when none is configured.
- **install.sh / local ignore**: Preserves any pre-existing `~/.claude/.gitignore` and appends required patterns only when missing.
- **install.sh / global ignore idempotence**: Checks `tokens.env` and `.claude/tokens.env` independently, completing partial pre-existing ignore files without duplicate lines.
- **install.sh / N1 (fallback shell rc)**
  - Picks the fallback shell rc from `$SHELL` (`zsh` uses `~/.zshrc`, else `~/.bashrc`), guarded for `set -u`.
  - Fresh zsh machines with no rc files now get the `source` line where zsh actually reads it.
- **cct.sh / N5 (`cct add` write check)**: Creates the token-file directory and gates every success message on the real write result instead of printing success when the write fails.
- **cct.sh / H2 (`cct add` temp file mode)**: The `cct add` update path runs `chmod 600` on the temp file before `mv`, closing the brief world-readable window on multi-user hosts.
- **cct.sh / N3 (CRLF token normalization)**: Normalizes CRLF-pasted tokens before duplicate detection and storage so the duplicate-account warning is not silently skipped.
- **cct.sh / N6 (real `claude` binary lookup)**
  - `cct check` probes the real `claude` binary resolved via `type -P` or `whence -p`, staying immune to user-defined `claude` shell functions or aliases.
  - Reports cleanly if `claude` is not on `PATH`.
- **cct.sh / set -u**: Allows calling `cct` and `cct check` without positional arguments in `set -u` shells.
- **cct.sh / errexit + pipefail**: Expected empty or missing states (no token, no matching label, no duplicate token, or no `claude` binary) print diagnostics instead of aborting early in `set -e` or `pipefail` shells.

### Added

- **Dashboard provider tracking (GPT and Grok, dashboard v0.3.0)**
  - Tracks ChatGPT/Codex (OpenAI) and SuperGrok (xAI) subscription usage next to the Claude wallet, rendering 5h/7d (GPT) and weekly-credit (Grok) meters.
  - Unconnected providers show an OAuth onboarding card (logo and connect button).
  - Sign-in runs the same public PKCE browser flow as official Codex/Grok CLIs with a one-shot loopback callback on `localhost:1455` / `127.0.0.1:56121`.
  - Stores tokens only in `~/.claude/cct-dash-providers.json` (mode 600), persisting rotating refresh tokens immediately.
  - Usage reads are metadata GETs (zero quota consumed) against unofficial internal endpoints and may break if provider policy changes. Disable with `--no-providers`.
- **Environment knobs**
  - `CCT_SKIP_PERMS=0`: Disables `--dangerously-skip-permissions`.
  - `CCT_CLAUDE_FLAGS`: Passes extra flags to `claude`.
  - `CCT_DEFAULT_LABEL`: Sets the fallback label for a bare `cct` (default `main`).
  - `CCT_STICKY=0`: Disables the sticky active profile.
  - `CCT_ACTIVE_FILE`: Overrides the active-profile state path.
- **Sticky profile status and reset (`cct active`, `cct off`)**: Shows or clears the sticky active profile.
- **Shell sync (`cct refresh`)**: Re-applies the on-disk sticky active label to the current shell so an already-open terminal follows a switch or `cct off` from another terminal.
- **Account switch without launching (`cct use <label>`)**
  - Switches the sticky active label without launching claude for dashboards, scripts, and any caller that only changes accounts.
  - Reuses the exact label-launch path: wallet lock, "account changed during selection" guard, atomic mode-`600` replace of `cct-active`, and applying the token to the current shell.
  - Requires sticky mode; with `CCT_STICKY=0` it refuses with `1` because nothing would be stored. A missing token or held lock returns `1` and leaves the previous active state untouched.
- **Subscription usage probe (`cct usage`)**
  - Shows subscription 5h/7d utilization, reset time, and time remaining from `/v1/messages` rate-limit headers via a 1-token probe.
  - Setup tokens lack the `user:profile` scope, so official `/api/oauth/usage` returns 403 and response headers are the only available usage window.
  - Renders the premium (fable/opus) 7-day window as a `7f` gauge. The `7d_oi` headers appear only on a premium-model probe with Claude Code emulation (system prompt, beta, UA).
  - Each premium probe costs ≤32 premium tokens. On 429, it falls back to the standard probe and marks `7f` as denied.
- **Machine-readable usage (`cct usage --json`)**
  - Emits one JSON object per label (NDJSON) on stdout with no header line, blank separators, or ANSI codes.
  - Whitelists every value before output: bare decimal utilization, integer reset, `[a-z_]+` status, org truncated to 8 characters, probe model, and HTTP code.
  - Anything failing validation becomes `null`, so a malformed header can never inject a quote into the output.
  - `probe` records the premium response (`premium_http`, `denied`, `fallback`) even when the standard fallback probe supplies the windows.
  - Exit codes stay unchanged: missing tokens or failed responses report `state` (`no_token` / `no_response`) with rc `0`, and only usage or label errors return `2`.
- **Onboarding-flag guard**
  - Sets `hasCompletedOnboarding` to true in the Claude config before launching so env-token launches skip the interactive login wizard (reset by `/logout` or updates).
  - Leaves missing, symlinked, or malformed configs untouched and preserves file mode. Disable with `CCT_FIX_ONBOARDING=0`.
- **Claude Code 2.1.185+ token-mode guard**
  - Labeled `cct <label>` launches suppress Advisor, background plugin refresh, and nonessential web calls by default.
  - Current Claude Code treats `claude setup-token` long-lived OAuth tokens as inference-only. Set `CCT_DISABLE_WEB_FEATURES=0` to opt back in.
- **Env-inheriting tool follow-through (gjc and aside)**
  - Applying an account also exports `ANTHROPIC_OAUTH_TOKEN` with the same value (cleared on `off`/`refresh`/active `rm`; mirrored on `add` rotation and non-sticky inline launches).
  - Warns on switch or refresh when gjc still holds active stored anthropic credentials in its agent.db, because stored credentials beat env tokens there; never deletes them.
  - Disable with `CCT_GJC_WARN=0` (DB path override for tests: `CCT_GJC_DB`).
  - Opens the DB read-only via system sqlite3 (`/usr/bin`, `/bin`, no PATH shims) and rejects dash-prefixed DB paths so they cannot parse as options.
- **Token bridge for command-valued secrets**
  - Ships `~/.claude/cct-token.sh` via the installer (mode `700`, same safe install ceremony as the launcher).
  - Prints the active profile's setup-token to stdout and exits non-zero with no output when absent.
  - Lets tools like aside (`models.json` `"apiKey": "!<home>/.claude/cct-token.sh"`) follow the active cct account at call time.
  - Honors `CCT_ENV_FILE`/`CCT_ACTIVE_FILE` overrides and rejects invalid labels.
- **Test suite**: Adds `tests/cct_test.sh` (behavioral, no network, fake `claude` shim).
