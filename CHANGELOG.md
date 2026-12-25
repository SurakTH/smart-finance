# Smart Finance releases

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
