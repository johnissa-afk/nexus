# NEXUS — Personal Tech Command Center

NEXUS is a local-first dashboard with six active modules:
1. JARVIS AI Assistant
2. Automation
3. Cybersecurity Center (your own devices/network only)
4. AI QA Scanner (only websites you own or are authorized to test)
5. Trading Intelligence (simulator and Alpaca paper by default; live is opt-in)
6. System Monitor

## Current milestone (v0.13.4)
- React dashboard with all six modules active. Sensitive modules stay behind
  explicit authorization, typed confirmations, or both.
- FastAPI backend with chat, conversation, telemetry, automation, security, QA,
  and trading endpoints.
- JARVIS chat against Ollama, OpenAI, or Gemini, with a server-side system prompt.
  Provider health is probed for real: a key that is missing, rejected, out of
  quota, or rate-limited is shown as unavailable instead of counted as ready.
  If a cloud engine fails, JARVIS answers with Ollama and labels the fallback.
  Replies are grounded in a compact, read-only snapshot of security findings,
  the next scheduled job, portfolio/P&L, QA scores, and system load, so questions
  about your own dashboard are answered from current data rather than guesses.
  The snapshot is cached briefly, contains no credentials or message content,
  and can be disabled with `JARVIS_LIVE_CONTEXT=false`. Confirmed actions run by
  JARVIS are recorded in local decision memory and summarized as recent history
  in later prompts; chat responses include a `timings_ms` breakdown for context
  building, model reply, and total time. The action registry, previews, intent
  suggestions, context retrieval, memory, and execution live in
  `backend/app/jarvis/`.
- Conversations and messages persisted locally in SQLite (`backend/data/nexus.db`).
- Conversation picker, new-chat, and delete controls in the JARVIS panel.
- Command palette (`Ctrl+K` or the SEARCH button): jump to any module, start a chat,
  reopen a recent conversation, search open findings, and run safe actions such as
  provider probes and local backups. Arrow keys navigate, Enter runs, Esc closes.
  Matching includes group names, so typing "findings" or "conversations" lists those
  sections even when individual titles differ.
- Local sign-in gate: first run creates one operator account, passwords are salted
  PBKDF2-SHA256 hashes, sessions are HttpOnly cookies stored in SQLite, and every API
  route plus the docs require a signed-in session. Windows Hello can be enrolled from
  Account &amp; Security and used on the login screen through WebAuthn, with the
  password kept as fallback. Nothing renders until authentication succeeds; sign-out
  is in the sidebar.
- System Monitor: live CPU, per-core load, memory, disks, network throughput, and top
  processes, sampled every 3 seconds. Read-only; telemetry stays in memory on this machine.
  Warning/critical thresholds are editable in the page and saved locally (env values only seed the first run).
- Automation: run allowlisted jobs every N minutes, on chosen weekdays at a fixed
  local time, once at a specific date and time, or on a 5-field cron schedule
  (minute hour day-of-month month weekday, for example `0 9 1 * *` for 09:00 on
  the 1st of each month, in this PC's local time). Actions are system reports,
  AI prompts, security scans, authorized QA scans, local database backups,
  backup verification, and trading digests. Jobs can be edited in place (name, action, prompt/target,
  schedule, authorization). One-off jobs pause themselves after running. Jobs are
  drafts until authorized; every run is logged; only allowlisted actions exist
  (no shell commands). Success chains let one job trigger another authorized job,
  with self-links and loops rejected. Ready-made templates (daily backup, weekly
  verify, daily security scan, reports) prefill the form but still require review
  and authorization before saving. A run missed by more than 15 minutes is skipped and logged
  instead of running late (a missed one-off is paused). Run history shows each
  attempt, its duration, and output or error, and failed or skipped runs can be
  retried explicitly. Each job can also request up to 3 automatic retries after a
  failed run (default 0), waiting 1, 5, then 15 minutes between attempts; skipped
  and interrupted runs are never retried automatically, every retry is logged as
  its own attempt, and chained jobs run only after the final success. After the
  last retry fails, a failure notification is sent through the enabled channels,
  with an optional recovery notice on the next success. If the backend stops while
  a run is executing, startup marks it as interrupted rather than rerunning it;
  review the run history and start it again explicitly. A database-level claim
  prevents the same job from running twice, even across worker processes.
- Cybersecurity Center: read-only checks of this machine and your own network.
  Listening ports with owning process, LAN device inventory (new devices flagged until
  trusted), Windows posture (firewall, Defender, definitions age, pending updates,
  BitLocker volume protection, RDP state, non-default SMB shares, local administrator
  accounts, current Wi-Fi security plus router gateway/DNS, and outdated or
  end-of-life software versions via fixed PowerShell queries; BitLocker reads need an
  elevated backend. A router check opens TCP connections only to this PC's private
  default gateway on ports 23, 80 and 443 (no data sent, no login); open Telnet or
  HTTP admin ports are flagged. Unavailable checks show as unavailable and keep their
  previous findings instead of auto-resolving), and an authorized port scan limited to private ranges
  (max /24, fixed port list, hostnames rejected). Devices show reverse-DNS/NetBIOS
  names and the vendor behind their MAC, using a local copy of the public IEEE OUI
  registry (`backend/data/oui.csv`, refreshed monthly). Each device can carry a
  free-text note and lowercase tags (e.g. `work`, `office`, `guest`), both editable
  from the device row and preserved across rescans and restarts. Findings auto-resolve when the
  condition clears, and the latest snapshot survives restarts. Every scan also audits
  Windows startup entries (`Win32_StartupCommand`); new entries are flagged, and ones
  launching from temp, download, or public folders are raised to medium. Devices track
  presence: a trusted device coming back online or changing IP is reported, and offline
  devices stay in the inventory tagged OFFLINE. Schedule recurring scans with the
  `security_scan` automation action.
- AI QA Scanner: passive GET/HEAD checks for sites you own or may test. Security
  headers, TLS, links, SEO, accessibility, and performance hints. It never submits
  forms, logs in, runs JavaScript, or sends exploit payloads. Each report is
  self-contained, with PDF/HTML/Markdown export, an optional AI summary, and a
  side-by-side comparison against an earlier scan: new and fixed findings are
  listed with severity and category, the baseline can be any completed scan of
  the same start URL, and the baseline report can be reopened in one click.
- Trading Intelligence: local simulator, Alpaca paper, and opt-in Alpaca live.
  Backtests (SMA crossover, SMA crossover + trend filter, RSI mean reversion),
  charts, risk limits, stops on every entry, kill switch, and an optional
  auto-trader (SMA crossover, SMA + trend filter, or RSI mean reversion) with an
  optional market-regime filter that blocks new longs in a risk-off market. The mode
  always resets to the simulator and auto-trading to OFF
  when the backend restarts. A read-only connection test checks paper or live keys
  before you switch, a pre-flight guardrails panel names exactly what is blocking
  new orders, live mode, or the auto-trader, and a background poller toasts when
  Alpaca orders fill, cancel, expire, or are rejected. A once-per-day digest after
  the US close reports equity, day P&L, and open positions when there was activity.
  The Analytics tab reconstructs FIFO round trips from filled ledger orders and
  shows realized P&L, win rate, profit factor, expectancy, average R multiple,
  drawdown, an equity curve, and symbol/source/month/tag breakdowns; trades
  without a captured fill price are flagged as estimated. The Journal tab keeps
  a note, tags, and a 1-5 rating per closed trade, and journal tags feed the
  analytics breakdown.
- Local data backup: download a consistent SQLite snapshot, keep timestamped
  copies under `backend/data/backups` (last 10 by default), and restore a copy
  with a typed confirmation. A safety snapshot is written before every restore.
  A restore is refused while auto-trading, an automation, or a security/QA scan
  is running, and it always re-engages the kill switch so an older snapshot
  cannot silently disarm it. The Backup panel can verify any snapshot: it runs
  `PRAGMA integrity_check`, copies the file through SQLite's backup API into a
  throwaway database, and counts expected tables, proving a restore would work
  without touching live data. A weekly `backup_verify` job is created
  automatically when none exists (Sunday 03:00 local by default); delete it and
  set `NEXUS_AUTO_VERIFY_BACKUPS=false` if you do not want it. Optional AES-256-GCM encryption writes
  `.db.enc` snapshots with a per-file salt; verification, restore, and the
  backup list transparently decrypt them. Encryption covers backup snapshots;
  SQLite has no built-in encryption for the live database file. Use the Backup
  panel on the Overview page.
- Alert rules: one engine for system, security, QA, and trading signals.
  Threshold rules (for example CPU above 90% for five minutes) must stay true
  for their chosen duration and honour a cooldown; discrete events (a new LAN
  device or a stop-loss hit) fire immediately. Each rule either sends a desktop
  notification or runs one already-authorized automation. Default rules are
  seeded once and can be edited, disabled, or deleted in the Alert Rules panel.
  One-click presets (CPU, memory, disk, new device, high-risk findings, QA drop,
  stop-loss, day loss) prefill the rule form for review; nothing is created until
  you add the rule.
- Trend history: a background sampler records security findings, untrusted
  devices, QA scores, and portfolio equity every few minutes (180-day
  retention). The Trends page charts the series and compares the newest sample
  with the closest sample at or before seven days ago, so "what changed since
  last week" survives restarts. Points can also be captured on demand, and the
  full series exports as CSV (one row per sample) or JSON for the selected range.
- JARVIS actions: the assistant can trigger allowlisted work, not only answer
  questions. Available actions are already-authorized automation jobs, a
  read-only security scan, an authorized passive QA scan, a local backup,
  backup verification, and a system report. Every action needs a preview and an
  exact typed confirmation phrase (`RUN`, `SCAN`, `BACKUP`, `VERIFY`, or
  `REPORT`) before it executes. The assistant may suggest an action from an
  explicit request, but never runs one on its own, and the confirmed result is
  shown even when the conversational model is unavailable.
- Notifications: Windows toasts and an optional Telegram channel when a
  scheduled automation finishes, when an automation finally fails (after its
  automatic retries, if any), when a previously failed automation recovers,
  when a security scan finds new
  devices/ports, when a QA scan completes, and for trading events (orders,
  exits, kill switch, auto-trader changes). A Notification Center on the
  Overview page shows recent events (delivered or suppressed), per-module
  switches, quiet hours, Telegram bot settings, and per-channel test buttons.
  Settings persist in SQLite; `NOTIFICATIONS_ENABLED`,
  `TRADING_NOTIFICATIONS`, and the `TELEGRAM_*` values only seed the defaults
  on first run. Suppression never stops the underlying action.
- Settings portability: download notification preferences, monitor thresholds,
  alert rules, and automation definitions as one JSON file, then import it on
  another PC. Telegram credentials are omitted from exports unless explicitly
  requested, and are applied on import only with a second opt-in. Imports merge
  alert rules by name, never edit an existing automation, and add automations as
  unauthorized drafts so a file cannot arm a job by itself.
- Daily briefing: an Overview card with open security findings, the next
  scheduled job, portfolio equity/day P&L and positions, and the latest QA score.
  Each tile opens its module; the card refreshes every minute and on demand.
  Trading data has an 8-second timeout so a slow broker never stalls the page.

## Requirements
- Windows 11
- Python 3.11 or newer
- Node.js 20 LTS or newer
- Git (optional)

## 1. Open PowerShell in this folder

### Backend
```powershell
cd backend
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
uvicorn app.main:app --reload
```

Backend: http://127.0.0.1:8000  
API docs: http://127.0.0.1:8000/docs (after signing in)  
Health check: http://127.0.0.1:8000/api/health (after signing in)

Run the backend as administrator for complete process names and BitLocker status in security scans.

### First run

The first time you open the dashboard it asks you to create the local operator
account. Choose a username and a password of at least 8 characters. The password
is salted and hashed with PBKDF2-SHA256 before it is written to SQLite; the
plaintext is never stored or logged. Every API route, `/docs`, and `/openapi.json`
then requires a valid session cookie, so the dashboard shows a sign-in form and no
data until you authenticate. Sessions last 24 hours by default, end after 15
minutes of inactivity, and can be ended with the sign-out button at the bottom of
the sidebar. Only one local account can exist, setup is atomic so two
simultaneous first-run requests cannot create two accounts, and setup only
accepts requests from this PC. Keep the backend bound to `127.0.0.1` until the
account exists; do not expose it on the LAN with `--host 0.0.0.0` beforehand.

To reset a forgotten account (this removes the login, not your dashboard data),
stop the backend and run:
```powershell
cd backend
.\.venv\Scripts\python.exe -m app.auth reset --yes
```
The next page load returns to first-run setup.

### Windows Hello

After signing in, open **Account & security** at the bottom of the sidebar and
choose **Enable Windows Hello**. Windows asks for the PIN or biometric already
configured on this PC, and NEXUS stores only the public credential — never the
PIN. The login screen then offers **Sign in with Windows Hello**, while the
password form stays available as fallback.

Windows Hello requires a browser origin of `http://localhost:5173` (the Vite
dev server). If you serve the built `dist/` yourself on the backend port, add
`http://localhost:8000` to `NEXUS_WEBAUTHN_ORIGINS`; the example config already
does. WebAuthn does not permit IP-address relying parties, so `127.0.0.1` shows
an origin error by design. It also needs a Windows profile with Hello configured
and a TPM-backed environment; some RDP sessions and VMs cannot enroll.

### Sessions and activity

**Account & security** also lists every active sign-in with its browser, IP,
start time, last activity, and expiry. **Revoke** ends one session, and **Sign
out other sessions** ends everything except the browser you are using. Revoking
the current session returns you to the login screen.

The same panel shows recent security activity: account creation, password and
Windows Hello changes, sign-ins, failed sign-ins, sign-outs, and session
revocations. Entries contain only timestamps, IP, and a short description — never
message content or passwords. Idle sessions are deleted server-side when their
next request arrives after the idle window, so closing the laptop does not leave
an indefinitely usable cookie.

### Frontend
Open a **second** PowerShell window:
```powershell
cd frontend
npm install
npm run dev
```
Open the local URL printed by Vite (normally http://localhost:5173).

If PowerShell blocks activation, run this once in the same terminal:
```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```
Then activate the environment again.

### Tests
```powershell
cd backend
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest

cd ..\frontend
npm test
```
Tests use a throwaway database under the system temp folder; they never touch
`backend/data/nexus.db`. Coverage includes the trading risk engine and order
status alerts, schedule parsing and automation recovery, backup/restore guards,
backup verification and encrypted round-trips, alert duration/cooldown and event
dispatch, trend week-over-week deltas, JARVIS action preview/confirmation, the
authentication gate (hashing, sessions, idle expiry, throttle, password
rotation), and ARP/OUI parsing.

The frontend suite runs on Vitest with React Testing Library and jsdom. It covers
the authenticated gate (no dashboard content before sign-in), password and
first-run setup forms, automatic sign-out after the idle window, session listing
and revocation, the security activity log, and 401 handling in the API wrapper.
Use `npm run test:watch` while editing components.

### Checks and lint

`backend/requirements-dev.txt` adds Ruff to the test dependencies, and the
frontend `devDependencies` include ESLint with the React hooks and refresh
plugins. After installing both sets of dependencies, run the full quality gate
from the repository root:
```powershell
.\scripts\check.ps1
```
It runs, in order, backend lint (`ruff check .`), frontend lint (`npm run lint`),
backend tests, frontend tests, and a production frontend build. Use `-SkipTests`
or `-SkipBuild` for a faster pass while iterating; `-Python <path>` overrides the
interpreter if the backend virtual environment is not in `backend\.venv`.

Enable the repository's pre-push hook once per clone:
```powershell
git config core.hooksPath .githooks
```
The hook at `.githooks/pre-push` runs the same full `scripts/check.ps1` gate and
blocks the push when a check fails. `.github/workflows/checks.yml` defines the
same lint, test, and build jobs for GitHub Actions once this repository has a
remote.

### Packaging a release

Build a clean zip from the repository root:
```powershell
.\scripts\package-release.ps1
```
The script installs from `package-lock.json` with `npm ci`, rebuilds
`frontend/dist` from scratch, excludes `.venv`, `node_modules`, `__pycache__`,
`.env`, databases, and backups, and includes an empty `backend/data` directory
for first-run state. The output is `release/NEXUS-v<version>.zip` with a
companion `.sha256` file (both git-ignored). Pass `-OutputDirectory` to write it
somewhere else, or `-SkipInstall` when `npm ci` already ran.

Releases are reproducible: every archive entry gets the source commit time
(or `SOURCE_DATE_EPOCH` / `-SourceDateEpoch`), entries are sorted and use
forward slashes, and `BUILD-INFO.json` records version, commit, commit time,
and dirty state. Rebuilding the same commit twice produces the same SHA256.
For a tagged release use:
```powershell
.\scripts\package-release.ps1 -RequireTag
.\scripts\verify-release.ps1 -ZipPath .\release\NEXUS-v0.13.4.zip
```
`-RequireTag` refuses to build unless `HEAD` is tagged `v<version>` and the
worktree is clean. `verify-release.ps1` checks the checksum, required files,
forbidden files, fixed timestamps, and version consistency across
`BUILD-INFO.json`, `package.json`, `meta.py`, and `CHANGELOG.md`. The
`.github/workflows/release.yml` workflow runs the test suites, builds the archive
twice on a `v*` tag, verifies both, compares hashes, uploads the artifact, and
publishes a GitHub Release with the zip and checksum attached.

## Key endpoints

All `/api` routes require a signed-in session unless noted.

**Auth**
- `GET /api/auth/status` — public: whether setup is needed and whether this browser is signed in
- `POST /api/auth/setup` — public, first run only: create the single local account
- `POST /api/auth/login`, `POST /api/auth/logout` - public session start/end
- `POST /api/auth/password` - signed-in: change the password and rotate sessions
- `GET /api/auth/sessions`, `DELETE /api/auth/sessions/{id}` - list or revoke active sessions
- `POST /api/auth/sessions/revoke-others` - end every session except the current one
- `GET /api/auth/activity` - recent security events (metadata only)
- `GET /api/auth/webauthn/login/options`, `POST /api/auth/webauthn/login/verify` — public Windows Hello sign-in
- `POST /api/auth/webauthn/register/options` — signed-in: begin Windows Hello enrollment
- `POST /api/auth/webauthn/register/verify` — signed-in: finish and store the credential
- `GET /api/auth/webauthn/credentials`, `DELETE /api/auth/webauthn/credentials/{id}` — manage enrolled credentials

**Core**
- `GET /api/health` — service status and version
- `GET /api/ai/status` — which providers are configured/reachable, with cached health details (ready, missing key, quota, auth, network)
- `POST /api/ai/probe` — force a live check of every AI engine
- `GET /api/briefing` — combined security, automation, trading, and QA snapshot
- `POST /api/ai/chat` — send a message; creates a conversation if `conversation_id` is omitted
- `GET /api/conversations`, `GET /api/conversations/{id}`, `DELETE /api/conversations/{id}`
- `GET /api/monitor`, `GET /api/monitor/history`
- `GET /api/monitor/thresholds`, `PUT /api/monitor/thresholds` — read or save warning/critical limits

**Automation**
- `GET /api/automations` — jobs, engine switch state, run totals, local timezone
- `POST /api/automations` — create a job (interval, weekly time, one-off `run_at`, or 5-field cron `cron_expression`)
- `PATCH /api/automations/{id}` - rename, reschedule, authorize, enable, pause, or tune retries
- `DELETE /api/automations/{id}` — remove a job and its run history
- `POST /api/automations/{id}/run` - run an authorized job immediately
- `POST /api/automations/{id}/runs/{run_id}/retry` - re-run a failed or skipped run
- `GET /api/automations/{id}/runs` — recent runs, including output or error

**Cybersecurity**
- `GET /api/security` — overview, finding counts, latest scan snapshot
- `POST /api/security/scan` - quick scan (ports, devices, posture including BitLocker, RDP, SMB shares, local admins, Wi-Fi/router, outdated software, startup entries)
- `POST /api/security/portscan` — authorized private-range port scan
- `GET /api/security/findings?status=open|dismissed|resolved`
- `PATCH /api/security/findings/{id}` — dismiss or reopen
- `GET /api/security/devices`, `PATCH /api/security/devices/{mac}` - trust, label, note, or tag a device
- `GET /api/security/runs` — scan audit log

**AI QA Scanner**
- `POST /api/qa/scans` — start a passive scan (requires authorization)
- `GET /api/qa/scans`, `GET /api/qa/scans/{id}`
- `POST /api/qa/scans/{id}/cancel`, `DELETE /api/qa/scans/{id}`
- `POST /api/qa/scans/{id}/ai-summary` — optional summary of finding titles
- `GET /api/qa/scans/{id}/comparison?previous={id}` — new/fixed findings vs an earlier scan
- `GET /api/qa/scans/{id}/report.html|.md|.pdf` - export a client-ready report

**Trading**
- `GET /api/trading/status`, `GET /api/trading/orders?limit=20`, `POST /api/trading/mode`
- `POST /api/trading/test-connection` — read-only broker check (sim, paper, or live)
- `POST /api/trading/kill`, `PUT /api/trading/limits`
- `GET /api/trading/watchlist`
- `POST /api/trading/watchlist/{symbol}` — add a symbol
- `DELETE /api/trading/watchlist/{symbol}` — remove a symbol
- `GET /api/trading/chart/{symbol}`, `POST /api/trading/size`
- `POST /api/trading/orders/preview`, `POST /api/trading/orders`
- `POST /api/trading/positions/{symbol}/close`, `POST /api/trading/flatten`
- `POST /api/trading/backtest`
- `GET /api/trading/auto`, `PUT /api/trading/auto/config`, `GET /api/trading/auto/preview`
- `POST /api/trading/auto/enable` — enable with authorization and confirmation
- `POST /api/trading/auto/disable` — stop the auto-trader
- `GET /api/trading/analytics` — realized FIFO metrics, breakdowns, and equity curve (`broker`, `days`)
- `GET /api/trading/journal` — closed trades with journal notes (`broker`, `days`, `symbol`, `tag`, `limit`)
- `PUT /api/trading/journal/{trade_key}` — save a note, tags, and a 1-5 rating for a closed trade
- `DELETE /api/trading/journal/{trade_key}` — delete a journal entry

**Backtest strategies** (each run uses the auto-trader's managed mechanics)
- `sma_cross` — fast/slow SMA; long while fast > slow, short when allowed and fast < slow.
  Params: `fast`, `slow` (2 <= fast < slow <= 400; defaults 20/50).
- `sma_trend` — the same crossover with a trend filter: longs only while close > trend SMA,
  shorts only while close < trend SMA. Params: `fast`, `slow`, `trend` (20 <= trend <= 400;
  defaults 20/50/200).
- `rsi_reversion` — RSI mean reversion. Params: `period`, `low`, `high` (defaults 14/30/70).
- Managed mode mirrors the live auto-trader: ATR stop at `atr_mult` x ATR, target at
  `reward_risk` x the stop distance, and size = `risk_per_trade_pct` of equity divided by
  the stop distance, capped at `max_position_pct`. Signals use bars through the prior close
  and enter at the next open. If a bar touches both stop and target, the stop wins; a gap
  through the stop fills at the open and pays stop-side slippage; one action per symbol per
  bar. Parameters are judged on the last 30% out-of-sample with verdicts No edge,
  Inconclusive, or Shadow candidate (paper-trade next, never a live signal). The AUTO tab
  can run any of these three strategies with the same stops, targets, and sizing.
- Optional market filter: `market_filter` (default off), `market_symbol` (default `SPY`),
  and `market_sma` (20–400, default 200). When on, new longs are blocked unless the market
  symbol's latest completed close is above its N-day SMA. Existing longs are not exited by
  the filter, short entries are not gated, and risk-off or missing/short market history
  fails closed. Backtests align the market bar by date using the latest bar on or before each
  signal bar (no lookahead); the auto-trader applies the same check to completed daily bars.
  Its dry run and log show `blocked` with the reason (market risk-off or data unavailable).
  Use a market symbol such as `SPY` or `QQQ`, not a crypto pair.

**Data**
- `GET /api/backup` — local backup list, database size, backup directory
- `POST /api/backup` — write a timestamped snapshot to `backend/data/backups`
- `GET /api/backup/database` — download a consistent SQLite snapshot
- `POST /api/backup/restore` — replace the database from a verified local snapshot
  (requires `"confirm": "RESTORE"`; saves a pre-restore copy first)
- `POST /api/backup/verify` — integrity check plus a throwaway test restore for one
  snapshot (`filename`) or the newest one

**Alerts and trends**
- `GET /api/alerts/rules`, `POST /api/alerts/rules`
- `PATCH /api/alerts/rules/{id}` — edit, enable, or disable a rule
- `DELETE /api/alerts/rules/{id}` — remove a rule
- `GET /api/alerts/events?limit=40` — recent delivered or suppressed alerts
- `GET /api/trends?days=30` - series, latest point, seven-day baseline, and deltas
- `GET /api/trends/export.csv|.json?days=30` - download the series for offline analysis
- `POST /api/trends/capture` - record a sample immediately

**JARVIS actions**
- `GET /api/jarvis/actions` — allowlisted actions and authorized automation jobs
- `POST /api/jarvis/actions/preview` — resolve one action and its confirmation phrase
- `POST /api/jarvis/execute` — run a previewed action after the exact phrase

**Notifications**
- `GET /api/notifications?limit=30` - recent events plus current settings
- `PUT /api/notifications/settings` - master, per-module switches, quiet hours,
  Telegram bot token / chat ID and channel switch
- `POST /api/notifications/test` - force a test to `desktop` or `telegram`
  (ignores switches and quiet hours)
- `DELETE /api/notifications` - clear the history (settings are kept)

**Settings portability**
- `GET /api/settings/export?include_secrets=false` - JSON for notifications,
  thresholds, alert rules, and automation definitions (credentials opt-in)
- `POST /api/settings/import` - merge a settings file; requires `confirm: "IMPORT"`

## Environment (`backend/.env`)

Provider keys are optional; Ollama works without any. `OPENAI_API_KEY`,
`GEMINI_API_KEY`, and Ollama settings live only in the backend.

Provider health:
- `AI_FALLBACK_ENABLED=true` — on a cloud failure, answer with Ollama instead
- `AI_HEALTH_TTL_SECONDS=300` — how long a probe result is cached
- `AI_PROBE_TIMEOUT_SECONDS=10` — per-engine probe timeout

JARVIS context:
- `JARVIS_LIVE_CONTEXT=true` — ground replies in current security, scheduling,
  portfolio, QA, and system telemetry (read-only; no credentials or chat content)
- `JARVIS_CONTEXT_TTL_SECONDS=60` — how long that snapshot is cached
- `JARVIS_SYSTEM_PROMPT` — optional full prompt override; live context is still
  appended when enabled

Sign-in:
- `NEXUS_AUTH_ENABLED=true` — require the local operator login; set to `false`
  only for a trusted machine you deliberately want open
- `NEXUS_SESSION_HOURS=24` — how long a sign-in lasts
- `NEXUS_IDLE_MINUTES=15` — auto sign-out after inactivity; `0` disables it
- `NEXUS_COOKIE_SECURE=false` — set to `true` only behind HTTPS

Windows Hello:
- `NEXUS_WEBAUTHN_ENABLED=true` — allow WebAuthn platform-authenticator enrollment
- `NEXUS_WEBAUTHN_RP_ID=localhost` — relying-party ID; must match the browser host
- `NEXUS_WEBAUTHN_RP_NAME=NEXUS` — name shown by Windows
- `NEXUS_WEBAUTHN_ORIGINS=http://localhost:5173,http://localhost:8000` — accepted origins

Automation:
- `AUTOMATIONS_ENABLED=true` — global kill switch for scheduled jobs
- `AUTOMATION_TICK_SECONDS=15` — scheduler check interval

Notifications:
- `NOTIFICATIONS_ENABLED=true` — initial master switch (the Notification Center
  stores later changes in SQLite)
- `TRADING_NOTIFICATIONS=true` — initial trading switch
- `NEXUS_TOAST_APP_ID=NEXUS` — optional toast source name
- `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` — optional Telegram seed values
  (the Notification Center stores its own)
- `TELEGRAM_NOTIFICATIONS=true` — initial Telegram channel switch
- `TELEGRAM_TIMEOUT_SECONDS=10` — Bot API request timeout

Backups:
- `NEXUS_BACKUP_DIR` — where local snapshots are written (default `backend/data/backups`)
- `NEXUS_BACKUP_KEEP=10` — how many local copies to keep
- `NEXUS_BACKUP_ENCRYPTION=false` — write AES-256-GCM `.db.enc` snapshots
- `NEXUS_BACKUP_KEY` — optional urlsafe base64 32-byte key
- `NEXUS_BACKUP_PASSPHRASE` — optional passphrase (PBKDF2-SHA256, 200k rounds)
- `NEXUS_BACKUP_KEY_FILE` — key file location when neither key nor passphrase is set
  (a random key is generated once); keep it private and backed up separately
- `NEXUS_AUTO_VERIFY_BACKUPS=true` — create the weekly verify-restore job once

Alerts and trends:
- `ALERTS_ENABLED=true` — evaluate alert rules
- `ALERT_TICK_SECONDS=30` — how often threshold rules sample
- `TRENDS_ENABLED=true` — record trend points
- `TREND_TICK_SECONDS=300` — sampling interval

Security:
- `NEXUS_OUI_PATH` — where the IEEE vendor registry is cached
  (default `backend/data/oui.csv`); refreshed at most monthly, scans work offline
- `NEXUS_OUI_ENABLED=true` — set to `false` to never download the registry
- `NEXUS_OUI_MAX_BYTES=20971520` — reject downloads larger than this
- `NEXUS_OUI_MIN_ROWS=1000` — reject files without at least this many real entries

Trading:
- `SIM_STARTING_CASH=10000`
- `NEXUS_HARD_MAX_ORDER_NOTIONAL=1000` — absolute code-level per-order cap; raise
  only with a deliberate edit and restart, never from the UI
- `ALPACA_PAPER_KEY_ID`, `ALPACA_PAPER_SECRET` — paper account
- `ALPACA_LIVE_KEY_ID`, `ALPACA_LIVE_SECRET`, `TRADING_LIVE_ENABLED=false` — real money,
  separately gated; use trading-permission keys only, never withdrawal permissions

See `.env.example` for the complete list.

## Project layout
```text
NEXUS/
  backend/
    app/
      main.py            app setup, middleware, chat providers, scheduler wiring,
                         and the remaining API routes
      meta.py            app name and version shared with the health route
      runtime.py         process-local running-job state and restore lock
      routers/
        health.py        service health route
        backup.py        backup status, verify, create, download, restore routes
        notifications.py notification history, settings, test, clear routes
        alerts.py        alert rule CRUD and event history routes
        auth.py          authentication, session, activity, and Windows Hello routes
        automations.py   automation CRUD, run history, manual run, and retry routes
        ai.py            AI provider status, live probe, and chat routes
        briefing.py      combined daily briefing route
        conversations.py conversation history, detail, and delete routes
        jarvis.py        JARVIS action list, preview, and execute routes
        monitor.py       system monitor snapshot, history, and thresholds routes
        qa.py            QA scan, comparison, summary, and report routes
        security.py      security scan, finding, device, and run history routes
        settings.py      settings export and import routes
        trading.py       trading status, orders, risk, watchlist, backtest, auto, analytics, and journal routes
        trends.py        trend history, capture, and export routes
      db.py              SQLite helpers and database snapshots
      notifications.py   best-effort Windows toast alerts
      alerts.py          shared threshold/event rule engine
      trends.py          trend samples and weekly deltas
      jarvis_actions.py  compatibility shim for the JARVIS action registry
      jarvis/            JARVIS registry, previews, intent, context, memory, execution
      monitor.py         psutil telemetry
      automations.py     automation storage and scheduling
      security.py        local/network security checks
      qa.py              passive website QA scanner
      marketdata.py      Yahoo Finance quotes, bars, indicators
      backtest.py        backtest engine
      trade_journal.py   FIFO round-trip analytics and trade journal storage
      trading.py         simulator, Alpaca brokers, risk engine, auto-trader
    data/nexus.db        (created on first run; git-ignored)
    data/.gitkeep        (keeps the runtime data directory in packages)
    requirements.txt
    .env.example
  frontend/
    index.html
    package.json
    vite.config.js
    src/
      main.jsx
      App.jsx
      SystemMonitor.jsx
      Automations.jsx
      Security.jsx
      QAScanner.jsx
      Trading.jsx
      Trends.jsx
      Alerts.jsx
      JarvisActions.jsx
      styles.css
  scripts/
    package-release.ps1  clean, reproducible release zip builder
    verify-release.ps1   checksum, contents, timestamp, and version verifier
  CHANGELOG.md
  .gitignore
```

## Safety model
- System Monitor is read-only: it samples psutil counters and never changes system state.
- Automation is allowlisted and consent-based: only `monitor_report`, `chat`,
  `security_scan`, `qa_scan`, `backup`, `backup_verify`, and `trading_digest`
  actions can exist, a job must be authorized before it is enabled, and every run
  is recorded. QA scans require a target you are authorized to test. Nothing can
  execute shell commands. `AUTOMATIONS_ENABLED=false` disables scheduled runs.
  Automatic retries apply only to failed runs, respect the single-run claim, and
  never apply to skipped or interrupted runs. Pausing, deauthorizing, or lowering
  the retry limit cancels a pending retry.
- JARVIS can only request the same allowlisted actions. Each request is previewed
  first and needs an exact typed phrase (`RUN`, `SCAN`, `BACKUP`, `VERIFY`, or
  `REPORT`); suggestions never execute themselves. The assistant cannot place
  trades, read arbitrary files, run commands, or edit automations.
- Alert rules act only through desktop notifications or an already-authorized
  automation. A rule cannot create work or bypass the automation authorization gate.
- Cybersecurity scans are read-only and limited to this machine and private ranges.
  PowerShell is invoked only with fixed, hard-coded scripts. Port scans need explicit
  authorization and cannot target public addresses or hostnames.
- QA scans use plain GET/HEAD only, identify themselves, rate-limit requests, and refuse
  link-local/metadata targets (including on redirects). Only scan sites you own or are
  authorized to test.
- Trading defaults to the simulator. Paper and live keys are separate environment
  variables. Live requires `TRADING_LIVE_ENABLED=true`, a typed confirmation to switch
  mode, and a typed `LIVE` on every manual order. Every entry needs a stop; risk limits
  are capped in code; the kill switch blocks new risk. Never put exchange secrets in
  frontend code, and never use withdrawal-enabled keys. The Trade and Risk tabs show a
  pre-flight guardrail panel that names exactly what is blocking new orders, live mode,
  or the auto-trader, alongside the daily order count.
- Conversations, scan history, automation runs, and the trading ledger are stored in
  plain text in `backend/data/nexus.db` on this machine. Delete that file while the
  backend is stopped to reset local state. Backup copies contain exactly the same
  data, so keep `backend/data/backups` as private as the database itself.
- Login passwords are stored only as salted PBKDF2-SHA256 hashes. Windows Hello
  enrollment stores a public key and signature counter, not the PIN or biometric.
  WebAuthn challenges are single-use, expire after 5 minutes, and are verified
  against `localhost`; use `http://localhost:5173`, not `127.0.0.1`.
- Desktop notifications are advisory only. They use the Windows toast API through
  PowerShell and never change system state; failures are logged and otherwise ignored.
- Keep `.env` private; do not commit it.

## Troubleshooting
- `py` not found: install Python from https://www.python.org/downloads/ and enable the Python Launcher.
- `npm` not found: install Node.js LTS from https://nodejs.org/.
- Port already in use: stop the other process or run Uvicorn with `--port 8001`.
- Ollama unavailable: start it with `ollama serve` and make sure the model in
  `OLLAMA_MODEL` is installed (`ollama pull llama3.2`).
- Trading data is delayed and unofficial. A bare crypto ticker such as `BTC` is a
  US-listed ETF; use `BTC-USD` for the coin's own price.
