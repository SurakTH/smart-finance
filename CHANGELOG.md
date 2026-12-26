# Smart Finance releases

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
