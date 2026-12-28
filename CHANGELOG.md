# Smart Finance releases

## v0.3.5 — UI Polish: ChatDraftCard, 276px Sidebar, AI Inbox UX & Service Pinning

### Included

- **`ChatDraftCard` Fix & Polish:** Fixed the vertical 140px gap bug caused by `flex: 1 1 140px` inside a column flex container (`.draft-item-desc`), grouped date/amount/remove actions cleanly on the right with `tabular-nums`, added semantic badge colors (`expense`, `income`, `transfer`/`card_payment`), and added a row-height regression check in `frontend/e2e/upgrades-v03.spec.ts`.
- **Consistent `276px` Sidebar:** Widened the finance sidebar (`.sidebar` / `.main`) from `216px` to `276px` to match the AI Chat history rail (`.chat-history`), eliminating cramped navigation labels and layout jump when switching views.
- **`AI Inbox` UX Overhaul:** Added a compact split composer with a slip dropzone (desktop side-by-side layout; compact `54px` horizontal tap bar on mobile `<= 700px`), enabled page-level `Cmd+V` / `Ctrl+V` image pasting without focusing the textarea first, added `Cmd+Enter` / `Ctrl+Enter` submission, and fixed the floating search icon in the review filter bar (plus `.ai-clear-key` row alignment).
- **Pinned Services (`/services`):** Added a Pin button on each service card (stored locally in `localStorage` under `sf-pinned-services-v1`, no DB migration) that moves pinned cards to a dedicated **ปักหมุดไว้** section at the top of the page. Updated the statement import card copy to reflect `CSV · XLSX · PDF`.
- **Version Sync:** Bumped `backend/app/main.py`, `frontend/package.json`, and `frontend/package-lock.json` to `0.3.5`.

### Install or upgrade

- No backend logic, database migration, or `.env` changes compared to `v0.3.4`.
- Prebuilt multi-arch (`linux/amd64` + `linux/arm64`) public images are tagged on GHCR as `:v0.3.5`, `:0.3.5`, and `:latest`.

## v0.3.4 — Standalone Docker Compose Guide, Env Hardening & Version Sync

### Included

- **Standalone Docker Compose:** Added [`deploy/docker-compose.standalone.yml`](deploy/docker-compose.standalone.yml) using Docker Compose v2.24.4+ inline `configs:` for Caddy so users can deploy Smart Finance with a single `docker-compose.yml` + `.env` (no `git clone` required; works directly in CLI, Portainer, and Dockge). Validated automatically in CI via `docker compose config -q`.
- **Docker Compose Documentation:** Expanded `README.md` with standalone quickstart, copy-paste YAML for Portainer/Dockge, optional profiles (`telegram`, `local-ai`), reverse proxy / HTTPS guidance (`TRUSTED_PROXY_IPS`, `compose.https.yaml`, `APP_DOMAIN`), upgrade, and PostgreSQL backup commands.
- **`.env.example` & Secret Generation:** Reorganized `.env.example` with documented defaults and added `SF_IMAGE_TAG` and `APP_DOMAIN`. Updated `scripts/configure.py` to also auto-generate `REDIS_PASSWORD` for new installations, aligned the default `TRUSTED_PROXY_IPS` fallback in `backend/Dockerfile` to `127.0.0.1,172.16.0.0/12`, and updated the CI Playwright rate-limit reset command to authenticate with `REDISCLI_AUTH` when `REDIS_PASSWORD` is set.
- **Version Sync:** Bumped `backend/app/main.py`, `frontend/package.json`, and `frontend/package-lock.json` to `0.3.4` so the in-app version badge matches the release tag.

### Install or upgrade

- No database migrations or breaking `.env` changes compared to `v0.3.3` (existing `.env` files continue to work without modification).
- Prebuilt multi-arch (`linux/amd64` + `linux/arm64`) public images are tagged on GHCR as `:v0.3.4`, `:0.3.4`, and `:latest`.

## v0.3.3 — Public Open-Source Release & Decoupled Deployment

### Included

- **Open-Source License:** Added the [MIT License](LICENSE) for public distribution and contribution.
- **Public CI/CD Hardening:** Removed self-hosted runner and SSH production deployment jobs from `.github/workflows/pipeline.yml` so all public CI jobs (`verify`, `build-images`, `publish`) run exclusively on GitHub-hosted runners. Updated `build-images`/`publish` to use `vars.BUILD_ARCH` (defaulting to `arm64`).
- **Release Dispatch:** Updated `.github/workflows/release.yml` to gate multi-arch GHCR release publishing on the CI `publish` job (covering `verify` and `build-images`) and optionally emit a `release-published` `repository_dispatch` event to a private deployment repository when `DEPLOY_DISPATCH_TOKEN` and `DEPLOY_OPS_REPO` secrets are configured.
- **Release-Tag Deployment Support & Docs Cleanup:** Added optional `DEPLOY_IMAGE_REF` validation to `scripts/deploy_local.py` (defaulting to `GITHUB_SHA`) so downstream private deployment workflows can pull multi-arch release tags cleanly while archiving the exact commit SHA. Updated `README.md`, `docs/CICD.md`, and sanitized example IP addresses and paths in documentation and tests.

### Install or upgrade

- No application code, database migration, or `.env` changes compared to `v0.3.2`.
- Prebuilt multi-arch (`linux/amd64` + `linux/arm64`) public images are published on GHCR as `:v0.3.3`, `:0.3.3`, and `:latest` for use with `SF_IMAGE_TAG=v0.3.3 docker compose -f compose.yaml -f compose.release.yaml up -d --no-build`.

## v0.3.2 — Deep Audit Hardening, Concurrency Stability & Surgical Frontend Refactor

### Included

- **Security, Auth & Account Controls:** Disabled `/docs` and `/openapi.json` by default (`ENABLE_API_DOCS=false`), added strict `Content-Security-Policy` (preserving non-`'unsafe-inline'` CSP on `/offline.html`), `Permissions-Policy`, and non-duplicated `X-Frame-Options: DENY` headers across FastAPI, Next.js, Caddy (`?Header`), and Nginx (`always;`), with PII-free structured 500 error logs. Added `AI_PRIVATE_ENDPOINTS=auto|allow|strict` (default `auto` permits LAN/Docker/Tailscale when `ALLOW_REGISTRATION=false`, enforces `strict` public-only when `ALLOW_REGISTRATION=true`), `AI_ALLOWED_HOSTS` allowlist, NAT64 `64:ff9b::/96` blocking, fixed IPv6 loopback `::1` ordering, and per-user probe rate limiting. Added constant-time `hmac.compare_digest` for recovery codes, `locked_account()` concurrency guards on workspace creation, bounded sessions (50/user), workspace (200/user), account (200/workspace), pending proposal (500/workspace), and pagination (`page <= 10000`) caps, whitespace-only name rejection, and clean cascade deletion of `AISettings` + expired `LinkCode` on workspace removal. Password reset now always revokes all linked Telegram accounts (`TelegramLink` + `LinkCode`), password change includes a `revoke_telegram` option (default on), and Account Security lists linked Telegram workspaces with per-workspace unlink (`GET /auth/telegram-links`, `DELETE /auth/telegram-links/{wid}`).
- **DB Indexes, Ledger, Parsers & Export Hardening:** Added reversible Alembic migration `v032_indexes_and_guards` introducing 17 hot-path indexes across 12 tables (`email_tokens`, `sessions`, `link_codes`, `telegram_links`, `memberships`, `ai_usage`, `jobs`, `proposals`, `goal_movements`, `conversations`, `entry_revisions`, `statement_imports`) and updating PostgreSQL `sf_line_same_transaction()` to compare `xmin` against `(pg_current_xact_id()::xid)`. Fixed reversed `opening` balance re-creation in `ledger.py`. Added `defusedxml==0.7.1`, true streaming decompressed byte counting for XLSX zip-bomb defense, streaming `csv.reader` row bounds, killable `multiprocessing` (`spawn`) subprocess isolation with `Semaphore(2)` + 25s hard-kill timeout for PDF/XLSX parsing, `anyio.to_thread` offload for PIL image normalization before DB locks, `math.isfinite` guard against `Infinity`, safer Thai footer regex (`หมายเหตุ`), `header_row` in `parse_csv`, expanded amount/date formats (`THB` prefix, Unicode minus, `YYYY/MM/DD`, ISO timestamps, compact Thai Buddhist dates), per-`(workspace_id, user_id)` 20-preview cap, batched 2-query `duplicates_batch()` eliminating N+1 duplicate lookups, and Unicode whitespace/`|` formula-injection guards in CSV exports. Refactored `email_recovery.deliver_once()` to guard crash-replay attempts and lease outside DB locks, and eliminated N+1 queries in `corrections.history()`.
- **AI Runtime, Worker Concurrency & Streaming:** Added reversible Alembic migration `ai_epoch_room_isolation` removing the `sf_ai_epoch` trigger from `chat_actions` and `chat_preferences` so unrelated room/preference writes no longer invalidate in-flight AI turns. Kept PostgreSQL connections `IDLE` during LLM I/O via detached room snapshots with diff-merged final context persistence and per-turn `httpx.Client` isolation, increased PG pool (`pool_size=10, max_overflow=20, pool_recycle=1800`), added deep-copied `TurnContext` attempt resets, replaced per-request `chat_stop` daemon threads with a singleton `_StopDispatcher` (`psubscribe`) + expiry & startup race guards, replaced per-tab SSE Redis pubsub sockets with an in-process `_StreamHub` SSE Multiplexer + `MAX_SSE_PER_USER=8` and 2s auth TTL, fixed `_finalize_error` workspace-locked race/recovery ordering, and expanded `worker.cleanup_once()` to purge expired `Session`, `LinkCode`, old `EmailToken`, 30d terminal `TelegramDelivery`, 30d rejected `Proposal.attachment_id` links, and unreferenced orphan `Attachment` blobs. Added multi-entity `account_ids`/`category_ids` SQL filters and true `COUNT(*)` in `assistant_finance.read`, immediate retry break on `BudgetExceeded`, zero unbilled estimated output cost on pre-response failures, bounded 3-month `finance_analyses` & skipped `analysis_snapshot` on single-day queries, compact-mode UUID stripping & full `_simplify_schema`, cached `_NO_STREAM_OPTIONS_PROVIDERS`, partial prose preservation on non-tool `output_limit`/`timeout`, preserved `receipt_*` fields across batch & `direct_vision` paths, `allow_inf_nan=False` + magnitude/string bounds & `decimal.Overflow`/`ROUND_CEILING` fixes in `assistant_calculator`, bulk prefetch in `reconcile_statement` (removing ~2,500-query N+1), recurring Inbox override + confirm staleness checks, and removed verified dead legacy code.
- **Telegram Bot Hardening:** Added `linked_readonly()` + `asyncio.to_thread()` across bot handlers including `/start` & `/unlink` and resolved `cb:ws:` AB-BA workspace lock deadlocks; registered `ACTIVE_STREAM_JOBS` before awaiting Telegram replies; fixed `claim_for_job()` backoff, transient stream-claim release (`release_stream_claim`), `stopping` preview handling, `stop_active_job()` lock ordering, and incremental `advance_stream_part()` multi-chunk delivery; shared bot-level `AsyncRedis` client; added `/tmp/sf-telegram-heartbeat` freshness liveness; escaped status labels + reserved HTML headroom + `strip_html_tags()` plain-text fallback + entity-safe Markdown/truncation + shared `split_thought_blocks(..., streaming=True)` stripping; wired pinned `choice_id` (`telegram_choice_ids`) end-to-end; preserved confirm buttons on transient delivery races; added 8 MB bounded download buffer; signaled `chat_stop` on `/new`/`/reset`/`/stop`; and replaced `logging.disable(CRITICAL)` with a token-redacting log filter.
- **Surgical Frontend & PWA Refactor:** Introduced persistent Next.js App Router `(app)/layout.tsx` shell (`dynamicParams = false` + custom Thai `app/not-found.tsx` + `app/error.tsx` + `Suspense` around `<Finance />`), migrated all components onto centralized `lib/api.ts` (with global 401 handler and abort-safe `AbortError` propagation) and `lib/format.ts`, extracted `TransactionDialog` (kept open until refresh settles, in-modal `role="alert"`, Escape guard while busy, focus restore, comma-tolerant baht input) and `ChatComposer` (isolated typing state without erasing mid-flight input), added route scroll-to-top, URL `?workspace=`/`?conversation=` and `TransactionsExplorer` search-param sync, ungated non-dashboard routes from `/dashboard`, deduplicated focus/visibility workspace refreshes, fixed mobile history drawer `inert` + post-render focus restore, preserved live stream draft across server `reconnect` with exponential backoff + online auto-reconnect + `completedThoughts` cleanup, fixed Safari `.ai-more-menu` outside-click, Android UA detection, mobile `.bottom-nav` badge, `StatementImportPage` stale-response race & file input reset, `globals.css` `@layer base` form resets + `.skip-link` + `--foreground` + disabled cursor + legible micro text, and raised Next.js/React semver floors (`next@^16.4.0`, `react@^19.3.0`). Upgraded offline vault to PBKDF2 600k (v2, v1 read-compatible) with non-extractable `CryptoKey` caching, 10-minute idle auto-lock, and cross-tab `vaultEpoch` race guards; updated SW (`sf-public-v6`) with `{ignoreSearch: true}` offline shell matching and split `manifest.webmanifest` `any`/`maskable` icons.
- **Infra & Deployment:** Split Docker Compose `edge` and `internal` networks, narrowed default `TRUSTED_PROXY_IPS` to `127.0.0.1,172.16.0.0/12`, switched Redis to `maxmemory 128mb` + `--maxmemory-policy noeviction` + auto-injected `REDIS_PASSWORD` into `REDIS_URL`, added loopback `:8081` Caddy HTTPS healthcheck, heartbeat-verified Telegram healthcheck, and `mem_limit`/`pids_limit`, enabled `--proxy-headers --forwarded-allow-ips`, fixed `compose.nginx.yaml` `!override` and Nginx `$remote_addr` + SSE/probe/import timeouts + `server_tokens off` + HSTS, added `pg_restore --list` integrity check & `BACKUP_RETENTION_DAYS=14` auto-pruning in `scripts/backup.sh`, preserved running `ollama` (`--profile local-ai`) & pruned old releases (keep 5) in `scripts/deploy.sh`, expanded `scripts/verify_restore.py` (`link_codes` & `harness_profile`), `scripts/check_operations.sh`, CI `bash -n` script checks, and fixed atomic `0600` SSH key creation in `scripts/ci_deploy.py`.
- **Verification:** Verified with **928/928** PostgreSQL 17 backend tests (including 18 regression tests in `test_audit_hardening_v032.py`), 2-step Alembic `downgrade`/`upgrade` roundtrip (`v032_indexes_and_guards` + `ai_epoch_room_isolation`), **5/5** deployment helper tests, TypeScript check (`tsc --noEmit`), Next.js production build, **56 passed + 1 skipped** Desktop and **57 passed** Mobile Playwright E2E tests (**113 passed, 1 skipped, 0 failed**), and backup/restore verification.

### Install or upgrade

- Includes two reversible Alembic migrations (`ai_epoch_room_isolation` and `v032_indexes_and_guards`), which run automatically via the `migrate` Compose service on startup. Back up PostgreSQL and preserve `.env` (especially `ENCRYPTION_KEY`) before upgrading.
- All new `.env` options (`ENABLE_API_DOCS`, `TRUSTED_PROXY_IPS`, `AI_PRIVATE_ENDPOINTS`, `AI_ALLOWED_HOSTS`, `REDIS_PASSWORD`, `BACKUP_RETENTION_DAYS`) are optional and backward-compatible with existing `.env` files.
- Prebuilt multi-arch (`linux/amd64` + `linux/arm64`) images are tagged on GHCR as `:v0.3.2`, `:0.3.2`, and `:latest` for use with `SF_IMAGE_TAG=v0.3.2 docker compose -f compose.yaml -f compose.release.yaml up -d --no-build`.
- Settings shows `Smart Finance v0.3.2` and the short commit SHA on CI builds.

## v0.3.1 — Smooth AI Streaming, Collapsible Thinking, Smart Guardrails & Extended Timeouts

### Included

- **Dual-Channel Streaming & Collapsible Thinking UI (Web Chat):** Separated reasoning streams (`kind="thought"`) from visible answer deltas (`kind="delta"`) with a streaming tag holdback parser supporting `<think>`, `<thinking>`, `<thought>`, `<|thought|>`, `<|channel>thought...<channel|>`, template-prefilled orphan `</think>`, and structured `reasoning_content` / `reasoning` / non-encrypted `reasoning_details`. Eliminated partial tag leaks (`<thi...` snap-back), immediately resets leaked tool-call preambles on `tool_calls`, deduplicates `.thinking` and `.stream-notice` status lines, coalesces high-frequency SSE frames via `requestAnimationFrame`, and adds an optional collapsible **"ดูวิธีคิด"** accordion (collapsed by default, persisted in active room session without DB migration, excluded from Copy Answer) with a topbar toggle (`sf-show-thinking`).
- **Smart Numeric Guardrail & Non-Destructive Synthesis:** Upgraded Compact-mode `strict_numbers` (for small local models like `gemma4:e4b` and `qwen3.5:9b`) to block 100x satang-unit confusion and mismatched direct ledger claims while allowing advisory/target/budgeting baht amounts and ±1 baht rounded presentation. Fixed false positives in `claims_execution()` (Thai descriptive/advisory phrases and English savings `"saved"`) and `claims_review()` (hypothetical advice). Separated `prose_repairs` from tool `repairs` with targeted offending-amount feedback, and preserved validated partial answers with an actionable truncation notice when `output_limit` (`finish_reason == 'length'`) or `timeout` hits after SQL reads instead of silently overwriting the response with SQL fallback only.
- **Extended Local-Model Timeouts:** Expanded `Provider.timeout_seconds` upper bound from `60s` to `300s` (5 min), scaled chat & AI Lab turn deadlines dynamically (`90s–600s`), raised `worker.py` `max_job_age` to `720s`, and raised Telegram `_watch_job_stream` deadline to `600s`.
- **Telegram & Diagnostics Hardening:** Expanded Telegram `strip_thought_blocks()` to strip `<think>`, `<thinking>`, `<|channel>thought`, and orphan `</think>`, kept Telegram clean by ignoring `'thought'` preview frames (avoiding Telegram edit rate limits and 4,096-char message splitting), and added `calculate`, `reconcile_statement`, `prepare_inbox_action`, `insights`, `inbox_proposals`, and `statements` to `ai_diagnostics.py` whitelists.
- **Verification:** Verified with 909/909 PostgreSQL 17 backend tests, 5/5 deployment helper tests, TypeScript check (`tsc --noEmit`), Next.js compilation, Desktop & Mobile Playwright E2E tests (including collapsible Thinking, topbar toggle, and status deduplication), and backup/restore verification.

### Install or upgrade

- No new database migration or `.env` schema changes compared to `v0.3.0`.
- Prebuilt multi-arch (`linux/amd64` + `linux/arm64`) images are tagged on GHCR as `:v0.3.1`, `:0.3.1`, and `:latest` for use with `SF_IMAGE_TAG=v0.3.1 docker compose -f compose.yaml -f compose.release.yaml up -d --no-build`.
- Settings shows `Smart Finance v0.3.1` and the short commit SHA on CI builds.

## v0.3.0 — Telegram Pro UX, Mobile Web Chat Fix, Quick-Edit & Multi-Format Statements

### Included

- **Telegram Pro UX:** Registered 11 native `/` commands via `set_my_commands` and `MenuButtonCommands()` (`/menu`, `/balance`, `/summary`, `/budget`, `/recent`, `/inbox`, `/workspace`, `/new`, `/stop`, `/help`, `/unlink`) with instant zero-AI-token SQL views, interactive in-place card navigation, workspace switching, and atomic AI Inbox approve/reject actions. Added Markdown-to-safe-HTML formatting (escaping, `http`/`https`-only links, lossless chunking, Unicode budget progress bars, plain-text fallback on `TelegramBadRequest`), uncompressed receipt document uploads (`image/jpeg`, `image/png`, `image/webp` ≤ 8 MB), live typing/stage/delta streaming over Redis Pub/Sub with scoped `⏹ หยุด` button, `<thought>` block stripping, and in-process `ACTIVE_STREAM_JOBS` anti-race deduplication with orphan placeholder cleanup.
- **Mobile Web AI Chat Keyboard Fix:** Pinned `.assistant-shell` to `visualViewport` (`height` + `offsetTop`, `resize`/`scroll`/`orientationchange`) with `html.chat-viewport-lock` and `env(safe-area-inset-top)` to fix iOS Safari/PWA keyboard jump and blank gap issues. Added orientation-aware baseline height detection for both iOS and Android Chrome (`interactiveWidget: "resizes-content"`) and auto-compacted non-essential composer helper chrome while the mobile keyboard is open.
- **ChatDraftCard Inline Quick-Edit:** Added `PATCH /workspaces/{wid}/conversations/{cid}/actions/{action_id}` and enriched `ui_state()` with account/category/destination metadata and `editable` flags. Users can edit description, amount, date, account, category/destination (and reason on corrections) or remove individual batch items directly on `ChatDraftCard` with zero AI calls, full `TransactionInput`/`CorrectionInput` validation, duplicate warning recalculation, and synchronized review history.
- **Deterministic XLSX & PDF Statement Imports:** Extended `/imports` beyond CSV (≤ 2 MB) to parse `.xlsx` (≤ 5 MB, multi-sheet auto-selection across cover sheets, auto header-row detection, zip-bomb bounds ≤ 30 MB / ≤ 500 entries, native Excel dates/numbers) and text-based `.pdf` statements (≤ 5 MB / ≤ 30 pages, multi-page table merging with repeated-header skip, borderless text-strategy fallback, optional `pdf_password` never persisted, scanned-PDF guard, legacy `.xls` rejection). Added mixed Excel/Thai date parsing, Thai/English month names, parenthesized negatives, `THB`/`บาท` suffixes, real row numbers, and 3-row sample previews in the UI.
- **Dependencies & Verification:** Added pinned `openpyxl==3.1.5`, `pdfplumber==0.11.9`, `pypdf==6.6.0` (plus transitive `charset-normalizer==3.5.3`, `et_xmlfile==2.0.0`, `pdfminer.six==20251230`, `pypdfium2==5.16.0`). Verified with 904/904 PostgreSQL 17 backend tests, 55/55 Desktop + 56/56 Mobile Playwright E2E tests (including zero-mock real XLSX & locked-PDF fixture uploads), backup/restore drill, and `scripts/tests`.

### Install or upgrade

- No new database migration or `.env` schema changes compared to `v0.2.1`.
- Prebuilt multi-arch (`linux/amd64` + `linux/arm64`) images are tagged on GHCR as `:v0.3.0`, `:0.3.0`, and `:latest` for use with `SF_IMAGE_TAG=v0.3.0 docker compose -f compose.yaml -f compose.release.yaml up -d --no-build`.
- Settings shows `Smart Finance v0.3.0` and the short commit SHA on CI builds.

## v0.2.1 — Compact Local Harness Hardening & Guardrails

### Included

- **Compact Profile Alignment & Protocol Fixes:** Tailored `compact` system instructions (sequential single-tool calls, `load_toolkit` guidance, exact baht reporting), added `description`/`account`/`kind` hints to `draft_schema()`, fixed the dead `stream_options` fallback in `ai_errors`, supported SSE chunks with `type: null`/empty, stripped `<thought>`/`<|thought|>` tags in visible/streaming output, allowed repairable unknown-tool handling in runtime, rebuilt system prompts when fallback switches profiles, and aligned `ai_sandbox` with the production `catalog_for_profile`.
- **Profile-Aware Tiered Trust & Draft Guards:** Enforced currency/baht numeric verification (`strict_numbers`) in `compact` mode against SQL `facts`, verified payload numbers, `calculate` outputs, and user numbers (while keeping `standard` Tiered Trust relaxed); reset `structured` mode after non-500 repairs; normalized `group_by`/`bucket` with structured `FetchArgumentError`; accepted scoped workspace UUIDs in `named_references()`; added conflict-free `single_item` duplicate-root merging and `normalize_batch` shared metadata inheritance; added context-aware `promises_partial_draft`, 1-shot `check_missing_description` recheck, `other_account_id`/`category_id` state-trap prevention, and non-downgrading `receipt_reader` retries.
- **Docs & Live Evaluation:** Expanded `scripts/evaluate_small_model.py` with `--harness-profile`, `--timeout`, and `--focus v02-capabilities`; documented live `v0.2.1` benchmarks (`gemma4:e4b`, `Qwen3.5-9B-Uncensored-Aggressive`, `gemma4:26b`, and synthetic Thai beta receipts); synced `README.md` and active guides in `docs/`.

### Install or upgrade

- No new database migration or `.env` changes compared to `v0.2.0`.
- Prebuilt multi-arch (`linux/amd64` + `linux/arm64`) images are tagged on GHCR as `:v0.2.1`, `:0.2.1`, and `:latest` for use with `SF_IMAGE_TAG=v0.2.1 docker compose -f compose.yaml -f compose.release.yaml up -d --no-build`.
- Settings shows `Smart Finance v0.2.1` and the short commit SHA on CI builds.

## v0.2.0 — AI Agent Harness Overhaul

### Included

- **Hybrid Harness Profiles (`auto | standard | compact`):** Automatic profile selection per provider (`standard` for cloud/large models, `compact` for Ollama/small local models) with per-provider override in AI Settings.
- **KV-Cache-Safe Runtime, Parallel Tools & Live Streaming:** Immutable prompt/tool prefix and parallel read tool calls in `standard` mode, non-duplicated JSON-schema fallback in `compact` mode, live incremental token streaming (`delta` + `reset_draft`), and Tiered Trust grounding with verified SQL Evidence Cards.
- **7 Accounting Capability Upgrades:** Full per-category budgets and workspace snapshot context; ledger reversal (`mode="reverse"`) and cross-kind edits; historical `as_of` balances, cashflow/savings-rate analytics, 5-year ranges, rich Thai calendar parsing, and deterministic `calculate` tool; goal allocations (`allocate_goal`) and recurring rule edits (`edit_recurring`); AI Inbox confirmation/rejection in chat; read-only CSV Statement reconciliation; and opening balance creation (`kind="opening"`).
- **Adaptive Vision & Concurrency:** Single-call direct vision on `standard` models, 2-stage decoupled receipt OCR with retry caching on `compact` models, Redis `BLPOP` worker wakeup, room/job-level advisory locks with final atomic workspace commit fencing, Redis-backed stop signaling, and 5s SSE auth caching with graceful reconnects.
- **Interactive Confirmation UX:** Web `ChatDraftCard` with atomic confirm/cancel endpoints and quick-reply chips, plus Telegram inline confirmation and clarification keyboards.

### Install or upgrade

- Follow the [deployment guide](docs/CICD.md). The additive `harness_profile` migration adds `providers.harness_profile` (default `'auto'`) and runs automatically via the `migrate` Compose service on startup. Back up PostgreSQL and preserve `.env` (especially `ENCRYPTION_KEY`) before upgrading.
- Prebuilt multi-arch (`linux/amd64` + `linux/arm64`) images are tagged on GHCR as `:v0.2.0`, `:0.2.0`, and `:latest` for use with `SF_IMAGE_TAG=v0.2.0 docker compose -f compose.yaml -f compose.release.yaml up -d --no-build`. Automated production deploys continue to pin exact commit-SHA images.
- Verify that API and web images use the same tested commit. Settings shows `Smart Finance v0.2.0` and the short commit SHA on CI builds.

## v0.1.0 — Self-hosted beta

### Included

- Thai-first Web Chat and Telegram capture, with review and explicit confirmation before posting financial changes.
- Double-entry ledger, personal and shared workspaces, budgets, savings goals, recurring entries, reporting, corrections and CSV export.
- Receipt drafts and CSV statement import with duplicate review, closing balance comparison and a link to the relevant ledger entries. Workspace owners can configure AI routing, model fallbacks and usage budgets.
- Self-hosted Docker Compose deployment with AMD64 and ARM64 images.
- Authenticator-based two-step verification, single-use recovery codes, session management, and Cloud AI processing notices in Web Chat and AI Inbox.

### Compatibility and limits

- The ledger supports THB. Statement import accepts CSV for cash and bank accounts. Review transfers and card payments separately.
- AI can misread receipts or classify transactions incorrectly. Check the date, amount, account and category before confirming a draft.
- The PWA supports selected offline snapshots and drafts. Confirming ledger changes and using AI require a connection.

### Install or upgrade

- For a new installation, start with the [installation guide](README.md#install).
- For an existing installation, follow the [deployment guide](docs/CICD.md). The `account_security` migration adds session metadata and encrypted authenticator enrollment. Back up PostgreSQL and secure a separate copy of `.env` before migrating. Preserve `ENCRYPTION_KEY` so encrypted credentials and authenticator enrollments can be recovered.
- Verify that API and web images use the same tested commit. Settings shows the product version and, for CI builds, the short commit SHA.
