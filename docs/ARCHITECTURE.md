# Architecture and data rules

```mermaid
flowchart LR
  Browser[Thai Next.js UI] --> Gateway[Caddy or Nginx]
  Gateway --> API[FastAPI]
  Gateway --> Web[Next.js standalone]
  API --> PG[(PostgreSQL)]
  API --> Redis[(Redis wakeups / login limits)]
  Worker --> PG
  Worker --> Redis
  Worker --> Local[Ollama / Mock]
  Worker --> Cloud[Configured Cloud adapter]
  Bot[aiogram private bot] --> PG
  Bot --> Redis
```

Authenticated transaction, proposal/chat-action confirmation and statement-import confirmation routes post through the ledger service after validating workspace access and explicit user confirmation. AI modules have no posting tools. AI text/JSON/images are untrusted data. Pydantic constrains extracted fields; extra output fields cannot create accounts, select financial accounts, grant permissions or trigger actions. Human confirmation supplies transaction fields and resolves workspace-local account IDs anew.

```mermaid
erDiagram
  users ||--o{ memberships : belongs
  workspaces ||--o{ memberships : has
  workspaces ||--o{ accounts : owns
  workspaces ||--o{ entries : owns
  entries ||--|{ lines : balances
  accounts ||--o{ lines : receives
  workspaces ||--o{ proposals : reviews
  proposals |o--o| entries : confirms
  attachments |o--o{ proposals : evidence
  attachments |o--o{ messages : chat_images
  workspaces ||--o{ conversations : scopes
  users ||--o{ conversations : owns
  conversations ||--o{ messages : stores
  workspaces ||--o{ providers : configures
  workspaces ||--o{ ai_connections : owns
  ai_connections ||--o{ providers : authenticates
  workspaces ||--o{ statement_imports : previews
  entries ||--o{ statement_rows : imported_as
  workspaces ||--o{ jobs : queues
  users ||--o{ sessions : authenticates
  users ||--o{ telegram_links : links
```

Workspace scoping is explicit in every query. Cross-entity tenant references have composite foreign keys on `(id, workspace_id)`. There is no implicit global workspace state on the backend. Provider API keys never leave the backend and are decrypted only immediately before the configured HTTP request.

The PostgreSQL ledger has deferred balance checks at commit, immutable entry/line triggers, and a transaction identity guard preventing line appends to an earlier journal. The application serializes financial writes using a workspace lock and commits before returning success. Journal posting must run in the outer DB transaction: the insertion guard compares the entry's `xmin` with `(pg_current_xact_id()::xid)`; posting inside a database savepoint is not supported. Workers use savepoints for proposal processing only, and never post journals.

Database jobs form a durable outbox. Redis carries instant wakeups (`sf:wakeup`) and ephemeral streaming/stop signals, not user content; browser SSE tabs multiplex over a single per-process Redis pattern subscription (`_StreamHub`, `psubscribe('sf:chat-live:*')`) with a per-user connection cap (`MAX_SSE_PER_USER=8`) instead of opening one pub/sub socket per tab. Workers poll as a fallback and claim jobs across `AI_WORKERS` threads (1–8, default 2) using connection-scoped PostgreSQL advisory locks keyed per job (`job:{id}`) and per chat room (`room:{cid}`), allowing different rooms and workspaces to run concurrently without holding a workspace write lock or an open PostgreSQL transaction during LLM I/O (buffered room context snapshots keep `db.dirty` empty so connections stay `IDLE` until the final fence). Before committing any chat answer or draft, the worker takes a short atomic final fence (`Workspace FOR UPDATE`, `ai_epoch`, membership, room/job existence, latest user turn and durable stop check). As of `v0.3.2` (`ai_epoch_room_isolation` and `v032_indexes_and_guards`), `chat_actions` and `chat_preferences` no longer bump `workspaces.ai_epoch`, and hot-path tables carry explicit composite indexes for worker/cleanup/auth queries. After completion/failure, job payloads are cleared; normal chat messages and receipt attachments remain durable. The system does not promise exactly-once calls to external models after a worker crash, but a model call cannot post money.

Amounts are signed integer satang: debit positive, credit negative. Account balances use debit minus credit, reversing normal display for liability/income/equity. Reports derive from immutable ledger entries/lines and exclude opening/transfer/card payment from income/expense totals. Month boundaries use Asia/Bangkok and transaction dates are local calendar dates. No exchange rates or multi-currency conversion.

Security & threat limits: TOTP two-step verification with single-use recovery codes (constant-time comparison), remote session and Telegram link revocation (including automatic Telegram unlink on password reset and optional unlink on password change), optional SMTP email verification/recovery (leased outbox outside DB locks), configurable chat retention (7/30/90 days plus 24-hour temporary rooms), strict CSP and `Permissions-Policy` web headers, disabled API docs by default (`ENABLE_API_DOCS=false`), and v2 PBKDF2-600k encrypted offline vaults with non-extractable `CryptoKey` caching, 10-minute idle auto-lock, and cross-tab `vaultEpoch` race guards are implemented. Docker Compose isolates `postgres` and `redis` (`--maxmemory-policy noeviction`) on an `internal` network separate from the `edge` proxy network. Remaining limits: the server/database administrator is trusted; database role ownership bypasses any application restriction. No database-level RLS, tamper-proof external audit sink or formal penetration test is delivered. Uvicorn enables `--proxy-headers` scoped strictly to `TRUSTED_PROXY_IPS` (default `127.0.0.1,172.16.0.0/12`, narrowed to loopback + Docker bridge; widen only if a trusted LAN reverse proxy sits in front) so login IP limits reflect the real client behind Caddy/Nginx while ignoring spoofed headers from untrusted peers.

Source references used for implementation: [Next installation](https://nextjs.org/docs/app/getting-started/installation), [SQLAlchemy transactions](https://docs.sqlalchemy.org/en/20/orm/session_transaction.html), [FastAPI security](https://fastapi.tiangolo.com/tutorial/security/), [Gemini compatible API](https://ai.google.dev/gemini-api/docs/openai), [Ollama compatible API](https://docs.ollama.com/api/openai-compatibility).

## Image messages

Chat uploads use a separate authenticated multipart endpoint. Each message references an attachment through `(attachment_id, workspace_id)` and keeps its caption in conversation history. The server obtains privacy from the owned conversation, never from an upload-provided override. The extract worker validates ownership and active membership, sends only the current image/caption to the configured vision provider, then inserts pending proposals and an assistant acknowledgement in one transaction. A workspace lock serializes image deduplication before insertion. Model text has no posting capability.

Before extraction creates shared Inbox evidence, image access requires the owning conversation or the uploader's pending job. Inbox proposals and their receipt evidence are shared workspace finance data, as disclosed beside the chat composer. Deleting a conversation cancels its pending jobs and removes history; shared receipt evidence is retained. Worker periodic cleanup clears `Proposal.attachment_id` on rejected proposals older than 30 days (preserving the audit row) and sweeps unreferenced orphan `Attachment` binary blobs in bounded batches.

Open chat rooms poll history independently of whether a pending job was observed, covering a worker that completes between the initial history request and the job refresh. Room polling cancels stale responses when the active room changes.


### Demand-driven Web Assistant reads

Configured Web Chat starts with bounded text history and workspace/date instructions, without eager account balances or management-plan snapshots. `lookup_workspace` uses server-bound tenant and room owner, strict typed resource/filter allowlists, literal name search and UUID keyset pages (10 default,20 max,3 resources/batch). Personal preferences are owner-scoped and keyword-filtered. `query_finance` uses active journals only, cursor pages of10 and366-day maximum ranges. Valid anchors must exist inside the current tenant and filters. Page state lives in the existing room context for15minutes and is included only on relevant follow-ups.

AI monthly reports use dedicated SQL totals and streamed group/budget hashing; output retains top20 rows per group plus complete group counts. No dashboard balances/daily/recent feed is computed. Full fingerprints include groups outside display limits, so stale analytical plans still fail confirmation. Read results are cached only in the job object for that turn. Provider calls/retries remain metered and bounded. Current attachments or short explicit/receipt-clarification follow-ups within15minutes may send image bytes, rather than automatically sending recent images with unrelated chat. This is bounded retrieval, not automatic long-term memory or a large-data latency guarantee.


### Owner-configured AI network destinations

Ollama supports a per-provider endpoint, falling back to the trusted server OLLAMA_URL when blank. Network reachability for custom/Ollama endpoints is governed by `AI_PRIVATE_ENDPOINTS` (`auto | allow | strict`, default `auto`): when `ALLOW_REGISTRATION=false` (trusted self-hosted / invited-family deployment), `auto` permits LAN, loopback, Docker names and Tailscale CGNAT destinations so owners can connect local Ollama or homelab gateways; when `ALLOW_REGISTRATION=true` (public multi-user mode), `auto` switches to `strict` (public-only unless explicitly listed in `AI_ALLOWED_HOSTS`). **Invited-owner trust boundary:** when `ALLOW_REGISTRATION=false` and `AI_PRIVATE_ENDPOINTS=auto`, any invited user who creates their own workspace becomes its owner and can probe private LAN/Docker endpoints unless the operator sets `AI_PRIVATE_ENDPOINTS=strict` (with explicit `AI_ALLOWED_HOSTS` for specific local AI hosts). Custom endpoints validate syntax and every resolved address, pin DNS, retain original Host/port and HTTPS SNI, and always reject link-local/metadata, NAT64 (`64:ff9b::/96`), unspecified, multicast and reserved destinations. Named cloud providers retain public-only resolution. All calls disable redirects and environment proxies; keys are backend-only and cleared when destination changes without a replacement key. Cloud-off still permits configured Ollama destinations, including remote machines.

### Chat cancellation

`chat_generations` stores an immutable job/room association and a durable stop flag, including after Job.payload is scrubbed. Stop authenticates the session, current membership, active workspace and room owner using a short read-only authorization snapshot like SSE. It intentionally avoids Workspace FOR UPDATE because the worker owns that lock during inference. Stop locks only the generation row, then attempts Job FOR UPDATE SKIP LOCKED to cancel queued work immediately when the workspace is free. If another room owns the workspace lock, the durable flag is acknowledged immediately and the queued job cancels itself when picked up; the stop request never waits to insert a notice through a locked workspace foreign key. Running workers poll the flag with independent short DB sessions, attempt to close an open upstream response, and lock/recheck the generation row before resolving any draft or storing the answer. The final fence is held through commit: stop wins before draft creation or returns the already committed job status. Worker savepoint rollback removes incomplete context/actions and retains usage accounting. Redis stopping/cancelled notices are ephemeral; DB status/history remain authoritative. Upstream execution/billing cancellation is not guaranteed. No new ledger-writing tool or auto-confirm path is introduced.

### Reads while inference is pending

Workspace authorization for GET/HEAD/OPTIONS checks the committed workspace, archive status and current membership without acquiring Workspace FOR UPDATE, like SSE authorization. This lets dashboard, accounts, jobs, history and settings read committed data while the worker waits on upstream headers or tokens. Mutating requests retain the workspace authorization lock and all ledger/membership write guards. Reads do not expose the worker's uncommitted drafts or usage rows. A read authorized before a concurrent membership revocation may finish; subsequent requests recheck membership. This change does not move AI inference outside its existing transaction: writes to that workspace can still wait until inference ends or is stopped.

### Current balance totals and bounded synthesis

`balances.summary` is a workspace-scoped SQL aggregate over matching asset/liability accounts and ledger lines, independent of cursor/page size, including zero-balance accounts in its count. It exposes assets, liabilities and net in integer THB satang; filter scope is explicit. Per-account rows remain paginated. Repeated cached reads stop the loop without further DB reads. A verified balance summary can produce a deterministic Thai balance reply; otherwise a final request without tools summarizes existing tool outputs. No tools returned by that final request are executed. Normal read→draft workflows still use the existing four-round loop and confirmation gate; at most one extra final text request is allowed within the existing deadline and usage reservation.

### Synthetic AI lab and diagnostics

Owner-scoped `/workspaces/{wid}/ai/tests` enqueues `ai_test`; the worker calls the configured chat providers using the production `catalog_for_profile` matching each provider's `harness_profile` (`auto | standard | compact`), substitutes fixed synthetic tool results, and validates draft arguments without invoking any ledger/action resolver. No real chat/finance context is supplied. Usage remains accounted and cloud/budget policy applies. Per-job metadata is a whitelist (up to 40 events), persisted separately from scrubbed payloads with 30-day expiry; indexed workspace/time reads return at most 50 recent jobs. Owner-only diagnostics endpoints never expose content, arguments, endpoints or encrypted keys. Worker cleanup clears expired metadata in bounded batches. The lab detects known structural and fixture-answer failures; it does not certify general model quality.

### Hybrid harness profiles (`v0.2.1`)

`providers.harness_profile` (`auto | standard | compact`, default `auto`) selects the runtime behavior per provider: `standard` for cloud/large models (static 8-tool catalog, KV-cache-safe prefix, parallel reads, direct 1-call vision, relaxed Tiered Trust) and `compact` for Ollama/small compatible models (lean catalog with `load_toolkit`, sequential tool calls, non-duplicated JSON-schema fallback, 2-stage cached receipt OCR with non-downgrading retry, Profile-Aware `strict_numbers` baht guardrail, and small-model draft completion guards). Provider fallbacks dynamically rebuild the system prompt when switching profiles. SSE streams use 5-second auth caching with graceful reconnects.

## CSV ingestion and reusable AI connections (20 October 2026)

`statement_imports` stores a user-owned normalized preview for one asset account (capped at 20 pending previews per `(workspace_id, user_id)`). Raw CSV/XLSX/PDF bytes are not retained; XLSX and PDF parsing executes inside a killable `spawn` subprocess (`Semaphore(2)`, 25s hard-kill timeout) so adversarial or malformed documents cannot pin worker threads or exhaust API memory, while CSV rows stream under strict caps. Explicit confirmation revalidates categories and batched duplicate markers (`duplicates_batch`) under the existing workspace write lock, posts the selected entries atomically and records `statement_rows` with scoped fingerprints and entry foreign keys. Replays return the saved result; changed selections after confirmation conflict. Unconfirmed previews expire after 24 hours and are removed by worker cleanup. Confirmed previews and row markers remain as import audit data. This flow never calls AI.

`ai_connections` owns one workspace endpoint and encrypted credential. Linked Provider rows retain model/task parameters, IDs, routing and usage references; their legacy credential field is empty. Every runtime/probe/lab request resolves the key from the linked workspace connection. Endpoint/kind mirrors are updated atomically for linked profiles when a connection changes. Key-only changes also advance the workspace AI epoch. The composite FK prevents connections across workspaces. Old per-model API payloads remain supported; migration keeps old connections separate to avoid merging different credentials at the same URL.
