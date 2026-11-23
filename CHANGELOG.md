# Smart Finance releases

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
