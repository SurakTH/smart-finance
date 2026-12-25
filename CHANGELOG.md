# Smart Finance releases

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
