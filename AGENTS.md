# Viewer agent instructions

These instructions apply to the repository. Read [the AI development guide](docs/ai-development.md)
for the task-to-file map, then read the relevant domain document before editing.

## Project and source of truth

- Vue 3 / TypeScript frontend, FastAPI / Python 3.12 backend, asynchronous SQLite, plugin registry.
- Production and development entry point: `viewer.py`; Windows wrappers: `start.bat`, `build.bat`;
  Linux/macOS wrappers: `start.sh`, `build.sh`.
- Code and executable tests define current behavior. Documentation describes contracts; dated
  reports describe only the recorded run. Do not treat historical results as current validation.
- Keep the requested scope. Follow the user's branch and commit instructions. Do not push,
  publish, or shut down the computer unless the user requests it for the current task.

## Implementation boundaries

- Reuse the plugin registry, authentication dependencies, database factory, typed API client,
  shared services, and existing frontend composables. Do not create parallel infrastructure.
- Preserve permission checks and plugin availability checks at API, UI, and background entry points.
- Source login state, persistent Cookies, and online caches are server-shared; personal shelf,
  reading, and playback state are user-scoped. Do not silently change these boundaries.
- Background work owns short database sessions. Never share an `AsyncSession` between concurrent
  tasks or capture a request session in work that outlives the request. Release transactions
  before network waits. Copy source/book/chapter context for concurrent chapter work.
- Use application-owned tasks and cancellation-safe shared fetches. Cancelling a waiter must not
  cancel other waiters; synchronous source workers retain their budget until they actually exit.
- Route rule-engine browser operations through the explicit browser host. Do not special-case
  site names/domains or rewrite source rules to make a failing fixture pass.
- Preserve raw rules/responses and replay hashes. A network/HTTP/verification failure or empty
  result is not evidence of a general engine defect; confirm the upstream contract first.
- Keep credentials, Cookies, private sources, production databases, caches, and generated output
  out of commits and reports. Do not modify user runtime data while testing.

## Formatting and dependencies

- Python: Ruff 0.16.10, 88 columns, four spaces, double quotes. `backend/ruff.toml` is canonical;
  root `ruff.toml` extends it for the launcher and frontend Python harnesses.
- Frontend: Prettier 3.6.2, 100 columns, two spaces, double quotes, semicolons;
  `frontend/.prettierrc.json` is canonical. Use `<script setup lang="ts">` in Vue components.
- Use `.editorconfig` and `.gitattributes`: UTF-8/LF, with CRLF for `.bat` wrappers.
- Format owned Python and frontend source/tests/configuration. Do not bulk-format raw source
  snapshots, replay fixtures, historical reports, generated files, or upstream reference trees.
- Use pnpm 11.24.0 and `frontend/pnpm-lock.yaml`; do not create an npm lock. Keep the install
  script allowlist in `pnpm-workspace.yaml`. Backend inputs remain requirements files; install
  hash-locked runtime/development dependencies with uv. Avoid unrelated dependency upgrades.

## Verification and delivery

- Follow [the development checks](docs/coding-conventions.md#验证命令) after changes.
- Backend tests run through `backend/scripts/pytest_isolated.py`, not against production source
  state. Real source and real Chromium tests are explicit opt-ins; never count skips as passes.
- For frontend behavior changes, run unit tests, typecheck/build, and relevant browser scenarios.
  Keep stale-response, cancellation, 401, mobile layout, and media recovery contracts intact.
- For mechanical formatting, verify semantic equivalence where possible and run existing
  regressions; do not add tests that only duplicate formatting implementation.
- Update the relevant contract document when behavior or tooling changes. Report what changed,
  checks actually run, skipped checks, and remaining environment-specific validation.
