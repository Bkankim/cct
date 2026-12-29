# Changelog

## Unreleased - local proxy

- **Dashboard: cost per task across Claude, GPT and Antigravity.** The new "작업별 비용" button next to the cost heading opens
  a table with one line per Orca workspace: task name, the bot that started it, Claude, GPT, Antigravity and the total
  (API-equivalent), for 24 hours, 7 days and 30 days, largest first. What a session in a workspace started (headless
  runs, codex, agy) counts for that workspace.
  - What a bot spent outside any workspace is one "작업 없음" line per bot. Requests with neither a folder nor a caller
    stay on one "모름" line at the bottom and are not spread over the others.
  - Amounts tied to a caller by estimate are in the total and also shown as "그중 추정 $n". Models without a price show tokens only.
  - Nothing is counted again: each column adds up to the detail pages it comes from. The Claude column is the sum of the
    account pages, so it differs from the cost on the first screen, which counts only this machine's transcripts.
  - The GPT and Antigravity pages used "추정" for two things. An estimated token count now reads "토큰 수 어림", and an
    estimated caller reads "누가 불렀는지 추정".
  - New file `dashboard/work.py` (keep it next to `server.py`) and new endpoint `GET /api/work`.
- **Dashboard: the same detail page for Antigravity, and who called codex and agy.** The Antigravity card now opens tables
  by project and by model for 24 hours, 7 days and 30 days, read from the agy conversation files on this machine. An
  answer that is written to several files is counted once. Costs are API-equivalent at Google's published Standard
  prices; a model without a price shows "단가 없음".
  - Workspace and repo rows on the GPT and Antigravity pages show the bot that started them, like the Claude pages do.
    A caller that was only matched by time is marked "(추정)"; when there is no candidate or more than one, the bot is
    left out. The foot of the page counts measured, estimated and unknown requests.
  - New optional wrapper `cct-call.sh`: `cct-call.sh codex exec ...` records the time, the calling Claude session, the
    process id and the tool name in a private file, then becomes the tool with `exec`. Arguments and prompts are never
    recorded, and a failed record does not stop the command. The installer does not install it.
  - The line under the per-project title that listed where the tokens were matched is gone from these pages.
  - New file `dashboard/callers.py` (keep it next to `server.py`), new options `--agy-dir`, `--call-log` and
    `--call-words`; `--no-tokens` turns all of it off. The first start reads the Claude transcripts once in the background.
- **Dashboard: refresh shows new values sooner, and asks less.** Times are from the press to the new value on screen
  (median, real browser, upstream replaced by a stand-in with measured response times).
  - A full refresh of ten accounts: 4,028 ms to 1,462 ms, and each account appears as soon as it answers. One account:
    2,028 ms to 1,381 ms. GPT 2,015 to 665 ms, Grok 2,016 to 1,390 ms, Antigravity 6,029 to 4,945 ms. What is left is
    the other side's response time.
  - 5h and 7d values of requests that went through the local proxy appear without a press, about 0.2 s after the
    request is logged (about 18 s before). The headers carry no 7f value, so the card keeps the last one and states
    its age. An account is not asked again when 5h and 7d are under a minute old and 7f is recent enough (15 minutes
    for a full refresh, 1 minute when you press the card); that press ends in about 13 ms, but it is rare.
  - An account with a rejected token is skipped by full and automatic refreshes until the wallet file changes, a day
    passes, or you press that card.
  - While you use the page, GPT, Grok and Antigravity are read ahead every 2 minutes, at most 80 reads a day and
    never more than the probes skipped that day, with growing gaps after failures. Probes that use account quota are never read ahead.
  - Each window keeps the time it was measured, so a late answer no longer replaces a newer value. New endpoint
    `GET /api/watch`; `POST /api/refresh` also returns `live`, `held` and `done`.
- **Dashboard: see which bot, workspace and model used a GPT account.** Click a GPT card to open its detail page: a table
  by project (bot, workspace with its task name, repo), a table by model, and 24-hour, 7-day and 30-day periods. The
  numbers come from the opencodex request log and the codex session files on this machine, which are only read, never
  changed. Requests from other machines, the web or the app are not in them, and the page says so.
  - Costs are API-equivalent at OpenAI's published Standard prices, shown only on the card of the account that was used,
    and never added to the Claude totals. A model without a known price shows "단가 없음", not $0.
  - A request is tied to a card by the weekly limit's reset time, without opening any credential file. When there is no
    evidence, or the evidence disagrees, it is listed under "GPT · 계정 모름" instead of being guessed.
  - What could not be read is shown as "못 읽음", and requests without a token count as "토큰 기록 없음", not as zero.
  - New file `dashboard/calls.py` (keep it next to `server.py`), new options `--codex-log` and `--codex-dir`;
    `--no-tokens` turns this off too.
- **Dashboard: the per-project panel starts with the bars.** The line under its title that added up requests with no
  transcript by evidence grade is gone. The small text under each bar (calling bot, task name, amounts per grade)
  and the server responses are unchanged.
- **Dashboard: much faster, and it says when a value is old.** Usage is folded into 15-minute cells in memory and only
  the cells a write touched are read again; finished responses are kept and answered with 304 while nothing changed.
  Measured on one machine with 480k transcript rows and 315k proxy rows (median): the largest account detail went from 2,771 ms to
  0.3 ms, the 30-day token totals from 109 ms to 0.4 ms, the first account card in the browser from 134 ms to 7 ms.
  Totals and counts are unchanged. The first read after a restart still takes 2 to 4 s; it runs in the background at
  start. The HTML page alone takes about 1 ms longer because it now carries the first screen's data.
  If one source fails, the rest keeps updating and the top bar names the part that is old and its age.
  If `cct ls` times out, the page says it could not read the account list and retries at once; before, it said that no
  account was registered.
  Pressing a switch shows `전환 중` at once, but the card turns active only after the server confirms it; a switch
  pressed during another job waits up to 10 s, then is dropped with a notice. The session list loads its first 10
  rows and shows the count and cost of the rest. A hidden tab stops polling. New files `dashboard/cells.py` and
  `dashboard/published.py` (keep them next to `server.py`).
- **Dashboard: labels that match the numbers, and a detail page you can read on a phone.**
  - A GPT account with only a weekly limit now shows it as 7d. Before, the first window was always called 5h. Windows
    are named by the length the response reports; a stored value is corrected at the next usage check.
  - Accounts measured by the 7-day window no longer say 5h in the analysis section, and their window table shows the end date.
  - One name for one thing: "그 외" (was also "바깥"), and "7일 프리미엄 (7f)" (was also "7일 Opus"). The collapsed
    hidden-accounts line counts "토큰 무효" and "조회 실패" separately.
  - On narrow screens each row of the window and session tables is stacked, so end times, session ids and costs are no
    longer cut off. Titles, the subscription form and the chart buttons no longer break or leave their card.
  - Shares that round to 0% stay in the bar but not in its legend, large amounts have thousands separators, a card says
    why `강제 전환` is off, and four accounts are laid out two by two.
- **Dashboard: a session started from a bot folder that two bots used in turn now always names the bot of that time.**
  Before, the name depended on which request was looked up first. Costs were not affected.
- **Less wasted usage, and no missing readings treated as good.**
  - `cct use` and `cct proxy use` answer after the proxy has applied the new account (about 0.4 s, at most about
    5 s). Before, a request started right after the answer could still go to the old account and write its prompt
    cache there. If the proxy or another connected machine has not applied the switch in time, cct says so.
  - A switch made while the proxy was reading the previous state is no longer missed. Before, the proxy could stay on
    the old account until the next change.
  - A 429 that arrives after the global account changed is retried on the current account, not on the first account
    in the fallback order, so it no longer overrides the account you just chose.
  - The usage probe asks for 1 output token instead of 32, and a 401 is no longer followed by a second call with
    the same rejected token. The dashboard says "토큰 무효" (invalid) only for 401; other failures say "조회 실패".
  - A probe response without any utilization window (for example a 529) is now `no_response`, not `ok`. A 429 block
    is cleared only when the probe confirmed it (premium probe 200 and a 7d window status), and dashboard alerts
    stay on for windows that were not measured. `cct check` with no registered accounts returns `2` instead of `0`.
  - The proxy does not forward a request whose body was cut off or stalled, and logs the input usage of a request
    whose client disconnected before the first event.
  - The request log records the 1-hour part of cache writes (`cw1h`), and the dashboard prices it at the 1-hour
    rate. Log lines written before this keep their previous (5-minute) price, so past totals do not change.
- **Dashboard: project names you can recognise.** The per-project table in the account detail used the last folder
  name only, so subfolders split into separate rows and different repos with the same folder name were merged.
  It now groups by full path: a workspace shows as `repo / workspace` with its task name and the bot that started
  it, a bot folder shows the bot's current name, and names stay after a bot or workspace is deleted. Sessions keep
  counting for the bot or workspace they started in. Rows that used to be `-` (proxied requests with no transcript)
  now say so and name the tool. The table can be expanded past the top 8. Names come from `~/.orca` when it exists
  (read only, `--orca-dir`); without it, from paths. On the next start all transcripts are read once more to fill in
  the full path; costs do not change. New file `dashboard/projects.py` (keep it next to `server.py`).
- **Calls without a transcript are traced to the session that made them.** The proxy log now records the session id
  Claude Code sends (`sid`) and the parent session (`parent`). The session hook adds the parent to the base URL in a
  session's Bash environment (`/_cct/from/<session id>`); the proxy strips it, so it is never sent to Anthropic.
  Direct calls carry no mark and `ANTHROPIC_CUSTOM_HEADERS` is left alone. In the account detail, helper calls count
  for their session's project and a `claude -p` that kept no transcript shows under the calling bot or workspace.
  Older requests can be listed by source with an evidence grade from a source table (`--sources-dir`). Update the
  proxy before the hook (`install.sh` copies both; restart the proxy). Older proxies on other machines keep working.
- **Logs: fewer false alarms, more of what was missing.**
  - Dashboard alerts no longer turn on and off when parallel responses report slightly different usage, or when a
    long response ends after newer ones: values are ordered by when the headers arrived and settled over 2 minutes.
    A cleared alert records the current value, or that the window was reset, and alerts of idle accounts end with
    their window.
  - A rejected token (HTTP 401) is now its own state, `token_invalid`, in `cct usage`, on the card and in alerts.
    `no_response` now means only that usage could not be measured, and the card no longer suggests replacing the token for it.
  - The dashboard log leaves out successful reads and closed browser tabs; it adds start (commit) and stop, slow
    reads, scan summaries and skipped broken lines. Repeated usage lookups in the run log fold into one line a day.
  - The proxy's service log no longer prints a traceback when a client hangs up; its lines now have a time, and it
    records start, stop, and why the global account changed.
  - The proxy's request log records why a request failed (`err`, kind only), including failed connections to the API,
    and is kept to 20 MB instead of 5 MB. The dashboard's global-account menu lists the last 24 hours by kind.
  - New `cct proxy history`: when the global account changed, from what to what, why, and who asked.
  - Sessions started by Orca and token requests from daemons are no longer recorded as SSH just because the daemon
    inherited `SSH_CONNECTION`.
- **`cct proxy restart` changes the proxy's code without cutting requests in flight** (macOS, Linux). The version
  running now must already know how to finish its requests, so the first update to this version still needs a
  normal restart.
- **Dashboard: a shorter main screen.** The order is now account cards, providers, cost, then folded details.
  Removed: the active-account tile, the switch suggestion, the next-reset tile, the reset timeline, the alert
  tile and strip, the server address and version, and the footer. The server still evaluates alerts and
  sends macOS notifications. The active account's card always comes first (the saved card order is unchanged)
  and stands out more. Today, 7-day and 30-day cost sit in one block with the daily chart, and the period
  picker no longer changes those three numbers. Diagnostics appear as one expandable line only when `cct doctor`
  reports a problem or returns nothing. The per-model token table, the run log and probe counts are folded.
  Org and token-check status moved to the account detail page; an invalid token still shows on the card, and
  the hidden-accounts row shows failed probes. Disconnecting a provider is now in the card's menu.
  The four provider cards sit in one row on wide screens and drop to two columns, then one, before text is cut off.
- **Dashboard: prices for Opus 5.6 and Sonnet 5.6** (https://platform.claude.com/docs/en/about-claude/pricing,
  checked 2026-12-27). Without their own entries they were silently priced as Opus 5 and Sonnet 5, so Opus 5.6
  was too high on every token type and Sonnet 5.6 on cache reads. On the next start, stored usage is re-priced
  in place, each row at its own model's price; other models' prices are unchanged.
- **Dashboard: estimated prices are labelled.** A model without its own price entry is still priced at the closest
  older version and still counted in every total, but the cost block and the account detail page now name it and
  the price used, and its rows in the model table, model bars and request list say so. IDs that only add a date,
  `-0`, `-latest` or `[1m]` are the same version and are not labelled. With no estimates the screen is unchanged.
  Adding the price entry re-prices stored usage on the next start and removes the label. Opus 4.1 and Sonnet
  4.5/4.6 got their own entries (same prices as before). Also fixed: a dated `claude-fable-5-2026...` ID was
  priced as Fable 5.2.
- **Dashboard: `CCT_DEFAULT_LABEL` reaches cct.** The server passes this one variable from its own environment to
  cct, so installs whose default label is not `main` no longer get a permanent `default: unresolved label`
  failure in diagnostics. Set it in the launchd plist's `EnvironmentVariables`. Nothing else is inherited.
- **Dashboard: refresh no longer blocks.** The refresh buttons (all accounts, per account, GPT/Grok cards)
  start collection in the background and return at once, like the Antigravity card already did; other buttons
  stay usable meanwhile. The page follows each refresh to its end and reports whether it succeeded or failed,
  with the failed labels or the reason. Only one account collection runs at a time: pressing another account
  refresh meanwhile starts nothing (`started: false`) and says so. Disconnecting or reconnecting a GPT/Grok card
  during a lookup discards that lookup's late usage and rotated tokens. Removing, renaming or
  overwriting an account is refused (409) while it is being probed. `state` now carries
  `refresh_started_at`, `refreshed_at` (last collection in which at least one account succeeded),
  `refreshing_labels` and `refresh_failed`, and the header's last-refresh time ignores failed probes.
- **Dashboard: new color roles.** Surfaces and text are neutral dark gray. The primary color (sky) marks the
  active account and main actions, the secondary color (lavender) data and the normal state (usage bars, cost
  bars, the 5h line), and yellow and red warning and critical. Charts that compare two series use sky for the
  second one. State no longer depends on color alone: warning shows ▲ and
  critical shows ■ on meters, badges, alert pills and the account detail page. Text meets WCAG AA contrast, and small text that was
  dimmed with opacity no longer is. The layout is unchanged except for a slightly wider window-label column.
- **Dashboard: an Antigravity card.** The providers row shows Google Antigravity quota for both model
  groups (5h and 7d used percent, reset times). The server runs the installed, unmodified CLI
  (`agy usage --json`) and never reads its token files or keychain entries; usage only, no login,
  account switching or proxy link. Reads run in the background, share one run and have a
  20 s limit. Not installed, login needed, timeout and unexpected output are shown separately, and the
  last good values stay visible with their time. `--agy` sets the binary path (default: `PATH`, then
  `~/.local/bin/agy`); `--no-providers` turns the card off too. The server now also cleans up on SIGTERM.
- **Dashboard: a second GPT card.** The providers row now has two GPT cards (`openai`, `openai-2`), each
  linked by OAuth to its own ChatGPT account, so two accounts' usage shows side by side (usage only; no
  Codex CLI switching or proxy link). The existing providers file loads into the first card unchanged.
  Linking an account that is already linked in the other card is refused with 409, and starting a GPT
  login while the other card's login is pending returns 409 `port_busy` without breaking that login;
  a pending card has a "취소" (cancel) button that ends its login. A full usage refresh now keeps
  going past a failing card, and an OAuth error callback is accepted only with the matching `state`.
- **"Switch to this account" is one switch.** `cct use <label>` (and the dashboard's card button) now
  also moves the local proxy's global account on every machine and marks running helper-mode sessions
  for a forced switch when this machine is the proxy master; before, it changed only the sticky label
  and runtimes behind the proxy kept the account a 429 fallback had moved to. `cct proxy use` does the
  same switch, including the sticky label. A blocked account is refused before anything changes. On
  remote machines and without a proxy, `cct use` behaves as before. The dashboard's `/api/use` and
  `/api/proxy/use` return `proxy`, `lines` and `notes` (runtimes the switch does not reach), shown in
  the toast and in the proxy menu; the card menu's separate "전 기기 이 계정으로" item is gone.
- **Usage history no longer mixes stale statusline values.** With a proxy config present the dashboard
  never reads the statusline cache (it used to resume when proxy traffic was idle for 10 minutes and
  wrote a session's stale value to the session's start label), and a cached value lower than a known
  value for the same window is dropped. History rows gain a `src` column (`probe`, `proxy`,
  `statusline`); existing databases are migrated once and old rows keep `src` empty.

- **"Where" is now the machine that ran the request, measured from the proxy log.** Where the local
  proxy log covers a window, the dashboard splits each rise of the response utilization header over
  the requests that finished since the previous rise, by machine and tool, weighted by API-equivalent
  cost (solid segments). Earlier parts of the window keep the tokens-per-1% estimate and are labelled
  "(추정)"; ledger-based guesses are now labelled "(장부 추정)". Conversations in this machine's logs
  count for this machine even when driven over SSH (the SSH origin can be inherited by daemons such as
  the Orca server); the session table shows it only as "SSH 표시 <machine>". New response fields:
  `origin_est`, `proxy_from` on windows and `origins_est`, `proxy_from` in `/api/split`; `origin_pct`
  now holds measured shares only.
- **The proxy records the client kind and response time.** Log lines gain `client` (`cc:<entrypoint>`
  for Claude Code, `cc-compat` for tools that copy its user agent without a session header, otherwise
  the user agent's first product name; no raw user agent, versions or session ids). The dashboard
  stores `dur_ms` and `client` and re-reads the log once to fill them for existing rows. The
  ` · 프록시` suffix is gone: proxy-only requests show as `<machine>[ · <tool>]`.
- **Short device names in the dashboard.** An optional local table, `~/.claude/cct-device-names.json`
  (`{"original name": "alias"}`, `--device-names`; example in `dashboard/device-names.example.json`),
  shortens machine names in the "where" legend and the proxy menu. Names not in the table are shown as
  before.
- **Local proxy with a Mac master (optional).** New `cct-proxy.py` (standard library only,
  `uv run --script`), installed next to `cct.sh` by `install.sh` but off until
  `cct proxy install`. Each machine runs a proxy on `127.0.0.1:8781`; it swaps only the incoming
  `Authorization` for the global account's token and streams responses unbuffered. The Mac proxy
  doubles as the master (`127.0.0.1:8782`): the global account lives in `<wallet>.fallback/proxy`
  (epoch, version, label), and remote proxies receive the label and tokens over a long-poll and
  keep them in memory only. On a 429 the proxy retries the same request on the next account in the
  fallback order before sending anything, and the master records the block (shared with cct
  fallback, one probe) and moves every machine to the next account. Only a 429 whose unified
  rate-limit status is `rejected` counts; a 429 without quota headers is passed back unchanged.
- **`cct proxy` commands.** `state [--json]`, `use <label>`, `pair <machine> --master <URL> --out
  <file>`, `unpair`, `devices [--json]`, `install`, `uninstall`. `proxy` is now a reserved word
  (launch an existing `proxy` label with `cct run proxy`; the dashboard can no longer activate,
  remove, or rename such a label).
- **cct goes through the proxy when it is up.** When the proxy healthz answers, `cct` passes
  `ANTHROPIC_BASE_URL` to claude without the fallback helper, and the shell paths that apply the
  active account export it too (marked with `CCT_PROXY_URL`, removed only when it still matches).
  Without an answer, cct starts the old way. New env vars `CCT_PROXY` and `CCT_PROXY_CONFIG`.
- **Dashboard.** A "전역 · <label>" button with per-machine status (applied / waiting / offline)
  switches the global account in edit mode (`GET /api/proxy`, `POST /api/proxy/use`). The proxy
  request log is loaded into the dashboard database; messages are attributed to the account that
  actually served them by request-id, requests without a local conversation log show as a
  "<machine> · 프록시" share, and utilization comes from response headers instead of the
  statusline cache while the proxy runs. New option `--proxy-config`.

## Unreleased - account fallback

- **Service 429 fallback.** New `cct svc-fallback <service> on|off` (off by default; the service
  button menu has a "429 때 폴백 순서 따르기" toggle and the button shows `↻` when on) and
  `cct svc-429 <service> <label> <epoch>`, which a service-side watcher calls when it sees a 429.
  When the report belongs to the current assignment (same label and token, at least 30 s after the
  assignment and after fallback was turned on), cct blocks the label in the shared fallback state
  (one probe extends it to the reset time) and moves `auth/token` to the next account in the
  fallback order, logging `{"ts","label","reason":"rate_limit","from"}` to `assign.jsonl`.
  `svc-use`, `svc-fallback` and `svc-429` now share the fallback lock, `svc-ls` reports
  `fallback` and prefers the assigned label when two labels share a token, and
  `POST /api/svc-fallback` toggles it from the dashboard.
- **Choose an outside service's account.** New `cct svc-use <service> <label|--clear>` writes the
  chosen account's setup-token to `~/.claude/cct-services/<service>/auth/token` (mode `600`,
  atomic replace) and appends `{"ts","label"}` to `assign.jsonl` (no token); it only works for a
  service that created `auth/` itself. `cct svc-ls [--json]` shows each such service's label and
  state (`ok`, `unmatched`, `unset`). The dashboard adds a `<service> · <label>` button next to
  "전체 갱신" that switches the account in edit mode (`GET /api/services`,
  `POST /api/svc-use`). The token is written with shell builtins only and never reaches the
  dashboard.
- **Dashboard: tailnet machine names.** SSH origins are named by the tailnet machine name (the
  first label of the MagicDNS name, as set in the admin console) instead of the OS host name, so a
  Windows PC shows as `home-pc` rather than `DESKTOP-XXXX`. `tailscale status` now runs with
  `TAILSCALE_BE_CLI=1`; without it the macOS app-bundle CLI tried to start its GUI under launchd,
  returned no JSON, and every SSH origin fell back to its raw IP.
- **Outside service usage.** New `cct label-of` reads a token on stdin and prints the wallet
  label it belongs to (offline; exit 0 match, 1 no match, 2 usage, 3 unreadable wallet; the
  token is handled with shell builtins only). The dashboard also reads
  `~/.claude/cct-services/<name>/` (`--services-dir`): Claude Code-format transcripts stripped
  to a key whitelist under `projects/`, plus `sessions.jsonl` mapping session IDs to labels
  with `origin: "svc:<name>"`. That usage counts toward the account with real token numbers and
  shows as `<name> · 서비스` in the "where" split. Host `cct-sessions.jsonl` records win on
  conflicts, service records never move `tracking_since`, and symlinks are never followed.
- **Dashboard: "where was it used" split.** Each account card and detail view splits the current
  window's utilization into: the share used before session tracking started, per-machine shares
  (`cct-session-hook.sh` now records `origin`: `local` or `ssh:<client IP>`, named via
  `tailscale status`), sources estimated from the `cct-token.sh` ledger, and the remaining
  outside use (web, app, anything not launched through cct). New `GET /api/split`. The window
  table shows the same split per window, and the timeline can stack bars by model or by origin,
  toggle the external estimate and the utilization line, and stacks the external estimate
  (converted to tokens) on top of the bars. The session table gains origin, project, branch, and
  an opt-in session title (`settings.show_titles`, off by default).
- **`cct-token.sh` ledger.** Every token it hands out appends `{ts, label, from, caller}` to
  `cct-token-log.jsonl` next to the wallet (mode 600, no token values, rotates once past 5MB).
  `CCT_TOKEN_LOG` changes the path; `off` disables it. Logging failures never affect the token
  on stdout.
- **Dashboard: plans without a 5h limit.** Accounts whose latest probe has no 5h window are
  computed on the 7-day window (detail, split, timeline), their 5h meter reads "해당 없음", and
  cards show a plan badge (from the monthly price setting: $100 Max, $200 Ultra; otherwise
  auto-detected). Windows that opened before tracking report that pre-tracking share separately,
  and when no closed window exists to calibrate tokens-per-percent, "outside" is shown as unknown
  instead of 0.
- **Dashboard: pricing table updated for current models** (platform.claude.com pricing,
  checked 2026-11-29). Adds Opus 5.5, Sonnet 5.5, Haiku 5.5, Fable 5.1/5.2, and the Opus/Sonnet 4.x
  lines; before this, 5.5/5.2 models were silently priced at their older prefix (Opus 5,
  Sonnet 5, Fable 5) and Haiku 5.5 had no price at all. Fixes Opus 4.8 ($5/$25, was $15/$75).
  Haiku 5.5 requests whose prompt (input + cache) exceeds 100k tokens use its long-context
  prices. On the next start, stored token rows are re-priced in place and the remaining logs are
  re-read; history whose source logs Claude Code already deleted is kept (it used to be wiped on
  every pricing or schema change). When the same request appears twice (forked subagent logs copy
  the parent's last response mid-stream), the completed one with more output tokens is kept.
  Checked 2026-11-29 against an independent recomputation from the logs: identical per model over
  29 days. Claude Code's own session counter runs about 4% higher because some background calls
  (session titles, interrupted requests) leave no usage in the logs.
- **Dashboard: "write mode" is now called "edit mode" (편집 모드).** Only the label changes; the
  `X-CCT-Write` header and the `?write=1` URL stay the same.
- **Dashboard: reorder account cards in edit mode.** Drag a card by its handle (⠿, shown only in
  edit mode; works with touch, auto-scrolls near the screen edge, `Esc` cancels) or press
  `Alt`+arrow keys on the handle; the new order is saved on drop. `···` → "카드 순서" opens a
  dialog with up/down buttons as an alternative. The order only affects the dashboard (not the fallback order or the wallet);
  labels not in the saved order follow in wallet order. New edit-gated endpoint
  `POST /api/card-order` (`{labels}` or `{reset: true}`), stored as `settings.card_order`;
  rename and rm carry it along.
- **Dashboard: hide account cards in edit mode.** The card `···` menu gets "카드 숨기기"; hidden
  accounts fold into a collapsed "숨긴 계정 N개" row and come back with "다시 보이기" in edit
  mode. Hiding is view-only: the wallet, fallback order, and auto refresh are unchanged, and
  hidden accounts are left out of the recommendation, nearest-reset tile, and reset timeline.
  The active account is always shown. New write-gated endpoint `POST /api/hide`
  (`{label, hidden}`), stored as `settings.hidden` in `cct-dash-state.json`; rename and rm
  carry the flag along.
- **Sessions launched by cct fall back to the next account on a 429.** cct now launches claude
  with `--settings` carrying an `apiKeyHelper` (`cct-fallback.sh helper`) and a `StopFailure`
  hook (`cct-fallback.sh stopfail`); nothing is added to `~/.claude/settings.json`. When the
  current account gets a 429 (`"error":"rate_limit"`), the hook blocks it for 30 minutes,
  writes the first usable account from the fallback order into the run's state before any
  network call, and a background `cct usage --json` probe then extends or clears the block. The
  helper waits 3 seconds after its first call and cct sets `CLAUDE_CODE_API_KEY_HELPER_TTL_MS`
  to 0 for that claude only (a set value is kept, with a warning above 0), so the first retry
  already uses the new account (measured on Claude Code 2.1.332, see `docs/fallback-spike.md`). Only a 429 switches automatically: resets,
  order changes, and utilization never move a running session, and a 401 is left to a forced
  switch. If every candidate is blocked the session stays put. The turn that got the 429 still
  fails; send it again.
- **New `cct fallback` command** (`show [--json]`, `order <label>... | --reset`,
  `switch <label> <run-id>... | --all`, `unblock <label>`). The default order is every wallet
  label in name order, frozen into `<wallet>.fallback/order` on first use; labels added later
  are included at the end. `fallback` is now a reserved label name (use `cct run fallback` for
  an existing label with that name).
- **Launch changes**: the run ID, absolute wallet path, active file, and helper TTL are passed to
  the claude process only (`/usr/bin/env` prefix), never exported into the shell. A blocked start
  label is replaced, with a warning, by the first usable account in the order. Without a label,
  `--resume <id>` / `--resume=<id>` / `-r <id>` starts on that session's last account from
  `cct-sessions.jsonl`. A user `--settings` (argument or `CCT_CLAUDE_FLAGS`, JSON or file) is
  merged into one and passed as a 0600 file in the run's state directory, never as JSON in argv; if it already has `apiKeyHelper`, cct warns and runs without fallback. If the
  helper is missing (`CCT_FALLBACK_SCRIPT`, default `~/.claude/cct-fallback.sh`), cct warns once
  and launches the old way. `CCT_FALLBACK_DEBUG=1` logs labels, times, and reasons only.
- **Session hook** records the run's current account (so compact/resume after a fallback do not
  re-record the start account) and fills the run's session ID and claude PID; child `claude -p`
  sessions keep recording `CCT_LABEL` and do not touch the run.
- **`cct add` / `rm` / `rename`** keep the fallback state consistent (clear the block on a new
  token, drop the label, or rename it in the order, blocks, and running runs).
- **install.sh** installs `cct-fallback.sh` (mode 700) before replacing the launcher and aborts
  without touching the launcher if that fails; the remote install now downloads four files.
  `tokens.env.fallback/` is added to the ignore lists.
- **Dashboard**: a "fallback settings" dialog (order, include, move up/down, block status,
  unblock, reset to name order, save) and a "force switch" button on the active card in place of
  the copy button (copy stays in the card menu), backed by `GET /api/fallback` and write-mode
  `POST /api/fallback/order`, `/switch`, `/unblock`. `--fake` gains a neutral fallback fixture.

## Unreleased - keep Claude Code feature flags

- **Labeled runs no longer set `DISABLE_TELEMETRY`** - Claude Code 2.1.330 treats this variable
  (like `DO_NOT_TRACK`) as "feature-flag evaluation is off". Flags then fall back to defaults
  unless `CLAUDE_CODE_GB_DISK_CACHE_WHEN_TELEMETRY_OFF` is set, and taking a session started
  remotely fails with "cannot be received while feature-flag evaluation is off". Removing the
  variable lifts that one blocker; whether flags are refreshed and remote takeover works with a
  `setup-token` token is not verified yet. The default web-feature
  block now exports only `CLAUDE_CODE_DISABLE_ADVISOR_TOOL`, `DISABLE_ERROR_REPORTING`,
  `DISABLE_BUG_COMMAND`, `DISABLE_FEEDBACK_COMMAND`, and
  `CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH`. All three default paths (`_cct_apply_env`,
  sticky rotation, `CCT_STICKY=0` launch) also unset an inherited `DISABLE_TELEMETRY`, the same
  migration as `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`, so a value left by an older cct in a
  long-lived shell does not reach the child `claude`. Every path that applies the active account
  to the current shell clears it: shell start-up, `cct <label>`, `cct use`, `cct refresh`, and
  `cct add` of the active label; `CCT_STICKY=0` removes it from the child only. Three short
  `claude -p` runs with a `setup-token` token and telemetry on exited 0, and their debug logs
  showed no 401 (only the bootstrap 403 for a token without the profile scope, which also
  appears with telemetry off). To keep telemetry off for one run, put it on `claude` itself
  (`DISABLE_TELEMETRY=1 claude ...`); in bash, a prefix on `cct` itself
  (`DISABLE_TELEMETRY=... cct <label>`) can leak the parent shell's value to the child.

## Unreleased - bento dashboard

- Dashboard: redesigned as a bento grid (6 / 4 / 2 columns). A hero row adds tiles for
  today / 7-day / window cost (7-day shows the change against the previous 7 days when
  the window covers 14+ days), active alert count, the recommended switch, the nearest
  reset with a window-elapsed ring, and a doctor summary. The active-account bar is now a
  2x2 tile; the token panel is split into a daily-cost chart and a model table.
- Dashboard: motion runs only on elements whose value changed (bar width, number count,
  sparkline redraw, alert-count bump) plus a one-time tile reveal on first load; the
  connection dot pulse is the only loop, and `prefers-reduced-motion` disables all of it.
- Dashboard: the 65/90 tick marks on meter tracks now follow the configured thresholds.
- Dashboard detail page: the 5h-window and session tables show the latest 10 rows with a
  "show N more" toggle (state kept across refreshes, reset when switching accounts); the
  5h-window table no longer drops rows past 12.
- Screenshots retaken in fixture mode with the neutral fixture labels (no blur needed).

## Unreleased - neutral default label

- The built-in default label (used when `CCT_DEFAULT_LABEL` is unset) is now `main`.
  Installs that relied on the previous built-in default should set `CCT_DEFAULT_LABEL`
  explicitly before sourcing `cct.sh`.
- Examples, docs, and test fixtures now use neutral labels (`main`, `alt1`, `alt2`, ...).
- Removed an unblurred screenshot from `dashboard/screenshots/`.

## Unreleased — per-account usage detail

- `cct <label>`, `cct run`, `cct use`, `cct refresh` and new-shell auto-load now pass
  `CCT_LABEL=<label>` alongside the token; `cct off`, removing the active account, and
  `cct refresh` with no active label clear it.
- New `cct-session-hook.sh` (installed to `~/.claude/`, mode `700`): a Claude Code
  SessionStart hook that appends `{ts, session_id, label, source}` to
  `~/.claude/cct-sessions.jsonl` (mode `600`), plus `cwd` when it can be written back
  as JSON safely. No token or conversation content, no stdout, always exit 0.
- `install.sh` registers the hook in `~/.claude/settings.json` idempotently, keeping
  existing settings. Opt out with `CCT_NO_SESSION_HOOK=1`.
- Dashboard: clicking an account card opens `#/account/<label>` backed by
  `GET /api/account?label=&days=[&session=]`: 5h windows with limit-hit time and
  external-usage estimate, 15-minute token timeline, sessions and requests, model and
  project breakdowns. The token DB schema gains `at`/`session`/`project` and
  rate-limit events; existing DBs are rescanned once.
- Dashboard: per-account monthly subscription price (`plan_usd` setting, entered on the
  detail page) shows this month's API-equivalent cost as a multiple of the plan.
- Dashboard: accounts with a running session get their 5h/7d utilization from the
  Claude Code statusline cache (session id -> label via the session hook), dated by the
  cache file's mtime and never overwriting a newer probe. No probe calls, no quota use.
- `cct doctor` accepts other `NAME=value` env lines in the wallet and counts them as
  `other key(s)` instead of failing.

## Unreleased — portable Claude account wallet

### Product contract

cct is now documented as a **Portable Claude Account Wallet / 휴대용 Claude 계정
지갑**. Authenticate each Claude account once with `claude setup-token`, keep the
long-lived tokens in a local wallet outside Git, and explicitly switch with
`cct <label>` on macOS, Linux, or WSL2. It is not a proxy, orchestrator,
automatic router, or load balancer.

Setup-token lifetime and provider policy may change; this release does not promise
a fixed lifetime or permanent access. Expired, revoked, or exposed credentials must
be reissued for that account and replaced with `cct add <label>`.

| Command | Contract |
|---|---|
| `cct [claude args...]` | Launch the sticky active label, or the default label |
| `cct <label> [claude args...]` | Explicitly select an account and forward Claude arguments |
| `cct run <label> [claude args...]` | Explicitly launch a label even when it is a reserved command |
| `cct ls` / `cct list` | List account labels without token values |
| `cct add <label>` | Register or replace a setup-token through hidden input |
| `cct rm <label> [--force]` | Confirm and remove an account |
| `cct rename <old> <new>` | Rename an account without changing token bytes |
| `cct status` | Show local wallet and Claude metadata without network access |
| `cct doctor` | Report deterministic local `PASS/WARN/FAIL` health checks |
| `cct check [label]` | Validate token(s) through a real Claude call |
| `cct fp [label]` / `cct who [label]` | Compare account fingerprints through a real call |
| `cct usage [--json] [label\|--all]` | Show subscription 5h/7d/7f(premium) utilization and reset from real-call rate-limit headers; `--json` emits one JSON object per label |
| `cct use <label>` | Switch the sticky active label without launching claude |
| `cct active` | Show the sticky active label |
| `cct refresh` | Re-apply the on-disk active label to the current shell environment |
| `cct off` | Clear sticky state and current-shell cct auth variables |
| `cct help` | Show the built-in command contract |

General command errors use `1` for runtime/state failure and `2` for usage or label
errors. `check` uses `0` for valid, `1` for invalid/unavailable, and `2` for a
missing token. `doctor` uses `0` when there is no FAIL, `1` for health failures,
and `2` for invocation misuse.

### Changed

- **Web-feature block preserves auto-update** - the labeled `cct <label>` web-feature
  block no longer exports `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`, which also disabled
  Claude Code auto-update. It now sets the narrower `DISABLE_TELEMETRY`,
  `DISABLE_ERROR_REPORTING`, `DISABLE_BUG_COMMAND`, and `DISABLE_FEEDBACK_COMMAND`
  (alongside the unchanged `CLAUDE_CODE_DISABLE_ADVISOR_TOOL` and
  `CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH`), so nonessential web calls stay blocked
  while auto-update keeps working. `CCT_DISABLE_WEB_FEATURES=0` still opts back in. Every
  path that applies a label - the default web-feature block, the `CCT_DISABLE_WEB_FEATURES=0`
  opt-out, and the `cct off`/`cct refresh`/`cct rm` clears - also unsets any inherited
  `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`, so a stale flag left by an older cct in a
  long-lived shell can no longer leak into the child process and keep auto-update off.
- **Flag ownership note** - `DISABLE_TELEMETRY`, `DISABLE_ERROR_REPORTING`,
  `DISABLE_BUG_COMMAND`, and `DISABLE_FEEDBACK_COMMAND` are generic Claude Code variable
  names, so if you set the same variables yourself, `cct off`, `cct rm` of the active account,
  `cct refresh` with no active label, and `CCT_DISABLE_WEB_FEATURES=0` clear them in that shell,
  while a sticky label launch (`cct <label>`) overwrites the same variable with `1` even if you
  had set it to a different value. To turn auto-update off on purpose, set `DISABLE_AUTOUPDATER=1`
  yourself; cct never reads or writes it.

### Wallet safety

- All wallet mutations use a mode-`600` same-directory temporary file and atomic
  replace, with a mode-`600` rolling backup at `tokens.env.bak`.
- `tokens.env.lock/` serializes changes. Every live owner PID remains busy
  regardless of the recorded epoch's age. A later mutation reclaims only valid
  owner metadata whose PID is dead, after rechecking that the owner still
  matches. The epoch is diagnostic data, not a timeout; diagnostics report lock
  state without recovering or modifying it.
- `rm` and `rename` update wallet and active state as a recoverable transaction.
  An active-state failure restores the verified wallet backup.
- `status` and `doctor` are offline and redact credentials.
- Reinstall preserves the wallet, rolling backup, active state, and in-progress
  lock/temp files. Ignore coverage includes all of those credential-bearing paths.
- The plaintext wallet and backup remain password-sensitive. Use mode `600`,
  full-disk encryption, encrypted transfer such as a password manager, and never
  plaintext cloud sync or Git. On WSL2, keep them out of `/mnt/c`.

### Account lifecycle

- Added `cct run <label> [claude args...]`, including a compatibility escape for
  legacy accounts whose labels collide with commands.
- Added confirmed/forced `cct rm` and atomic `cct rename`.
- Added offline `cct status` and deterministic `cct doctor`.

### Security & correctness remediation

Verified-bug remediation across `cct.sh` and `install.sh`.

### Breaking changes

- **`cct check` exit codes** — `check` now returns a non-zero exit code on failure
  (previously always `0`). Per label: `0` valid, `1` invalid/unreachable, `2` no token.
  A full `cct check` (no label) returns `1` if **any** account has a problem, else `0`.
  Wrappers that relied on `cct check` always succeeding will change behavior.
- **Bare `cct` uses a setup-token (no keychain fallback)** — running `cct` with no label now
  injects the default label's setup-token (`CCT_DEFAULT_LABEL`, default `main`) instead of
  clearing the ambient token and falling back to the `claude` keychain / `/login` profile.
  Every `cct` entrypoint now stays on a long-lived `setup-token`, so a stale/expired keychain
  login can no longer surface as a 401. A stale exported `CLAUDE_CODE_OAUTH_TOKEN` is always
  overridden; if the default label has no token, `cct` errors out instead of using the keychain.
- **Sticky active profile (default on)** — `cct <label>` now remembers the chosen label as the
  active profile: it `export`s the token into the current shell, writes the label to a state
  file (`cct-active`, next to `tokens.env`; override with `CCT_ACTIVE_FILE`), and every new shell
  auto-loads it on source. A plain `claude` / `cc` / new terminal keeps using the last selected
  account until you run `cct <other>` or `cct off`. Bare `cct` follows the active profile (falling
  back to `CCT_DEFAULT_LABEL`). Set `CCT_STICKY=0` for the old per-process inline behavior.
- **Strict label rules** — labels must match `[a-z0-9_][a-z0-9_]*`. Dashes, uppercase
  letters, spaces, `@`, and non-ASCII labels are rejected. Labels that collide with a
  subcommand (`help ls list add run rm rename status doctor check fp who usage use off active refresh`)
  are rejected.
  `cct`, `cct check`, and `cct fp` now apply the same validation, so invalid labels cannot
  alias an existing normalized token key.
- **`use` is now a subcommand, so it is a reserved label** - `cct use <label>` switches the
  sticky active label without launching claude, which moves `use` into the reserved list:
  `cct add use` is rejected and `cct use` no longer launches that account. A legacy wallet
  that already holds a `use` label keeps its token and stays launchable through
  `cct run use`; `cct rename use <new>` restores plain `cct <label>` access.

### Migration

If your existing `tokens.env` used a dashed or uppercase label, use the normalized lowercase
key form shown by `cct ls` (for example old `a-b` becomes `ab`) or re-add the account under
a clean `[a-z0-9_][a-z0-9_]*` label.

### Fixes

- **install.sh / H1** — no longer overwrites a pre-existing global `core.excludesfile`.
  It reads the current value (guarded so `set -eu` cannot abort on the missing key),
  tilde-expands a stored `~`-path, and appends the ignore patterns to the existing file
  without changing the config; only when none is configured does it set `~/.gitignore_global`.
- **install.sh / local ignore** — no longer overwrites a pre-existing
  `~/.claude/.gitignore`; required patterns are appended only when missing.
- **install.sh / global ignore idempotence** — `tokens.env` and `.claude/tokens.env` are
  checked independently, so partial pre-existing ignore files are completed without
  duplicate lines.
- **install.sh / N1** — picks the fallback shell rc from `$SHELL` (`zsh` → `~/.zshrc`,
  else `~/.bashrc`), guarded for `set -u`, so a fresh zsh machine with no rc files gets the
  `source` line where zsh actually reads it.
- **cct.sh / N5** — `cct add` no longer prints success when the write fails; it creates the
  token-file directory, and gates every success message on the real write result.
- **cct.sh / H2** — the `cct add` update path `chmod 600`s the temp file before `mv`, closing
  the brief world-readable window on multi-user hosts.
- **cct.sh / N3** — a CRLF-pasted token is normalized before duplicate detection and storage,
  so the duplicate-account warning is not silently skipped.
- **cct.sh / N6** — `cct check` probes the real `claude` binary (resolved via `type -P` /
  `whence -p`), immune to a user-defined `claude` shell function/alias, and reports cleanly
  if `claude` is not on `PATH`.
- **cct.sh / set -u** — `cct` and `cct check` can be called without positional arguments
  in `set -u` shells.
- **cct.sh / errexit + pipefail** — expected empty/missing states such as no token,
  no matching label, no duplicate token, or no `claude` binary now print their diagnostics
  instead of aborting early in shells that enable `set -e` or `pipefail`.

### Added

- **Dashboard provider tracking (GPT·Grok, dashboard v0.3.0)** - the local dashboard can now
  track ChatGPT/Codex (OpenAI) and SuperGrok (xAI) subscription usage next to the Claude
  wallet. Unconnected providers show an OAuth onboarding card (logo + connect button);
  signing in runs the same public PKCE browser flow the official Codex/Grok CLIs use
  (one-shot loopback callback on `localhost:1455` / `127.0.0.1:56121`), stores tokens only
  in `~/.claude/cct-dash-providers.json` (mode 600, rotating refresh persisted immediately),
  and renders 5h/7d (GPT) and weekly-credit (Grok) meters. Usage reads are metadata GETs
  (zero quota consumed) against unofficial internal endpoints and may break if provider
  policy changes; disable with `--no-providers`.
- **Environment knobs** — `CCT_SKIP_PERMS=0` disables `--dangerously-skip-permissions`;
  `CCT_CLAUDE_FLAGS` passes extra flags to `claude`; `CCT_DEFAULT_LABEL` (default `main`) is the
  fallback label for a bare `cct`; `CCT_STICKY=0` disables the sticky active profile;
  `CCT_ACTIVE_FILE` overrides the active-profile state path.
- **`cct active` / `cct off`** — show or clear the sticky active profile.
- **`cct refresh`** — re-apply the on-disk sticky active label to the current shell,
  so an already-open terminal follows a switch (or `cct off`) made in another terminal.
- **`cct use <label>`** - switch the sticky active label without launching claude, for
  dashboards, scripts, and any caller that only wants to change accounts. It reuses the
  label-launch path exactly: wallet lock, "account changed during selection" guard, and
  atomic mode-`600` replace of `cct-active`, then applies the token to the current shell.
  Requires sticky; with `CCT_STICKY=0` it refuses with `1` because nothing would be stored.
  Missing token or a held lock returns `1` and leaves the previous active state untouched.
- **`cct usage`** — show subscription usage (5h/7d window utilization, reset time,
  time remaining) from `/v1/messages` rate-limit headers via a 1-token probe.
  Setup tokens lack the `user:profile` scope, so the official `/api/oauth/usage`
  endpoint returns 403; response headers are the only usage window available.
  Also renders the premium (fable/opus) 7-day window as a `7f` gauge: the
  `7d_oi` headers only appear on a premium-model probe with Claude Code
  emulation (system prompt + beta + UA), costing ≤32 premium tokens per check;
  on 429 the command falls back to the standard probe and marks `7f` as denied.
- **`cct usage --json`** - machine-readable usage for scripts and dashboards: one JSON
  object per label (NDJSON) on stdout, with no header line, no blank separators, and no
  ANSI. Every value is whitelisted before it reaches the line (utilization as a bare
  decimal, reset as an integer, status as `[a-z_]+`, org truncated to 8 characters, probe
  model, HTTP code), and anything that fails validation becomes `null`, so a malformed
  header can never inject a quote into the output. `probe` records the premium response
  (`premium_http`, `denied`, `fallback`) even when the standard fallback probe supplied the
  windows. Exit codes are unchanged: a missing token or failed response is reported as
  `state` (`no_token` / `no_response`) with rc `0`, and only usage or label errors return `2`.
- **Onboarding-flag guard** — before launching, cct sets `hasCompletedOnboarding` to
  true in the Claude config so an env-token launch does not trigger the interactive
  login wizard (the flag is reset by `/logout` or updates). Missing, symlinked, or
  malformed configs are left untouched and the file mode is preserved; disable with
  `CCT_FIX_ONBOARDING=0`.
- **Claude Code 2.1.185+ token-mode guard** — labeled `cct <label>` launches now
  suppress Advisor/background plugin refresh/nonessential web calls by default because
  `claude setup-token` long-lived OAuth tokens are inference-only in current Claude Code.
  Set `CCT_DISABLE_WEB_FEATURES=0` to opt back in.
- **Env-inheriting tool follow-through (gjc/aside)** — applying an account also
  exports `ANTHROPIC_OAUTH_TOKEN` with the same value (cleared on `off`/`refresh`/
  active `rm`; mirrored on `add` rotation and non-sticky inline launches), so tools
  that inherit the environment follow the active cct account. A guard warns on
  switch/refresh when gjc still holds active stored anthropic credentials in its
  agent.db, because stored credentials beat env tokens there; it never deletes them.
  Disable with `CCT_GJC_WARN=0` (DB path override for tests: `CCT_GJC_DB`). The guard
  opens the DB read-only through the system sqlite3 (`/usr/bin`, `/bin` — no PATH
  shims) and rejects dash-prefixed DB paths so they cannot be parsed as options.
- **Token bridge for command-valued secrets** — the installer ships
  `~/.claude/cct-token.sh` (mode `700`, same safe install ceremony as the launcher).
  It prints the active profile's setup-token to stdout and exits non-zero with no
  output when absent, so tools like aside (`models.json`
  `"apiKey": "!<home>/.claude/cct-token.sh"`) follow the active cct account at call
  time. Honors `CCT_ENV_FILE`/`CCT_ACTIVE_FILE` overrides and rejects invalid labels.
- **Test suite** — `tests/cct_test.sh` (behavioral, no network, fake `claude` shim).
