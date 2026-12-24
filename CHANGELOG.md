# Changelog

All notable changes to NEXUS are recorded here. Versions match
`backend/app/meta.py` and `frontend/package.json`.

## [0.13.4] - 2026-12-23

### Added

- JARVIS intelligence layer under `backend/app/jarvis/`:
  - Action registry with per-action module, risk level, and confirmation phrase.
  - Durable decision memory in the local SQLite database (`jarvis_decisions`).
  - Read-only live context cache with recent confirmed actions and timing metrics
    returned by `POST /api/ai/chat`.
  - Confirmed-action execution that records outcomes without bypassing module
    safety checks.
- Login throttling shared by password and WebAuthn sign-in.
- End-to-end tests for automation recovery, retries, and interrupted runs.
- Paper-mode trading lifecycle and safeguard tests against the simulator and a
  mocked Alpaca paper API.
- Runtime profiling script (`scripts/profile-runtime.py`).
- Release verification script (`scripts/verify-release.ps1`), deterministic
  release archives with `BUILD-INFO.json` and SHA256 checksums, and a tag-driven
  release workflow.

### Changed

- Split large modules for maintainability: security posture, trading brokers,
  frontend trading and automation views, and the JARVIS package.
- Upgraded frontend test tooling (Vitest 5, jsdom 31).
- System Monitor caches the top-process table briefly, reducing `GET /api/monitor`
  from several seconds to tens of milliseconds after the first sample.

### Fixed

- WebAuthn login now uses the same failure throttling as password login.
- System Monitor process CPU sampling uses a single attribute pass.
- Release packaging resolves the staging root from enumerated files, so CI temp
  paths using 8.3 short names no longer produce malformed archive entry names.

## [0.12.0]

- Alerts, trends, trade journal, and expanded automation schedules.
