<div align="center">
  <img src="frontend/public/icon-192.png" alt="Smart Finance icon" width="80" />
  <h1>Smart Finance</h1>
  <p><strong>A self-hosted, Thai-first personal finance app with a double-entry ledger and AI assistant.</strong></p>
  <p>Ask where your money went, turn a payment slip into a draft, or import bank statements — and review every change before it touches your books.</p>

  <p>
    <a href="https://github.com/SurakTH/smart-finance/actions/workflows/pipeline.yml"><img src="https://github.com/SurakTH/smart-finance/actions/workflows/pipeline.yml/badge.svg" alt="CI status" /></a>
    <a href="https://github.com/SurakTH/smart-finance/releases"><img src="https://img.shields.io/github/v/release/SurakTH/smart-finance?include_prereleases&label=release&color=2e7d5b" alt="Latest release" /></a>
    <img src="https://img.shields.io/badge/docker-amd64%20%7C%20arm64-2496ED?logo=docker&logoColor=white" alt="Docker multi-arch" />
    <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT License" /></a>
  </p>

  <p>
    <a href="#highlights">Highlights</a> ·
    <a href="#meet-the-assistant">AI Assistant</a> ·
    <a href="#explore-the-app">Features</a> ·
    <a href="#how-it-works">How It Works</a> ·
    <a href="#quick-start">Quick Start</a> ·
    <a href="#documentation">Docs</a> ·
    <a href="docs/README.md">คู่มือภาษาไทย</a>
  </p>
</div>

<p align="center">
  <img src="docs/media/assistant-review.webp" alt="Smart Finance AI Chat showing a ฿75 coffee expense draft waiting for confirmation" width="900" />
  <br />
  <sub><em>A sample ฿75 coffee expense draft in Web Chat, waiting for explicit confirmation before posting to the ledger.</em></sub>
</p>

---

## Highlights

- **Double-entry THB ledger** — Integer satang accounting with immutable journal entries, corrections, reversals, and full revision history.
- **Thai-first AI assistant & slip OCR** — Ask questions backed by SQL evidence or prepare drafts from text and payment slips; every write requires explicit human confirmation.
- **Deterministic statement imports** — Import CSV, XLSX (multi-sheet auto-detection), and text-based/password-protected PDF statements with duplicate detection and zero AI calls.
- **Web PWA & Telegram Pro bot** — Dedicated mobile-friendly chat with encrypted offline vault, plus a Telegram bot with native `/` commands, HTML budget progress bars, live streaming, and inline action keyboards.
- **Self-hosted & private by design** — Run locally with Ollama or bring your own OpenAI-compatible/cloud provider with encrypted backend-only API keys. Multi-arch `linux/amd64` + `linux/arm64` Docker images are published publicly on GHCR.

---

## Meet the assistant

Smart Finance pairs a conversational Thai interface with a verified accounting backend. The assistant reads posted transactions, remembers follow-up context, and prepares changes for review.

| Try saying | What happens |
| --- | --- |
| `สัปดาห์ที่แล้วใช้ไปเท่าไหร่` → `แยกตามบัญชีให้หน่อย` | Reads spending from the selected workspace and keeps the date range across follow-ups. Answers link back to underlying records. |
| `กาแฟ 75 จากเงินสด` → `จริง ๆ 80 บาท` | Prepares a draft, then updates the amount in the same conversation. Review it and type `ยืนยัน` (or click Confirm) to post. |
| Attach a slip and write `ค่าหนังสือ` | With a vision-capable model, extracts amount and date, prepares a draft, and suggests a workspace category (or asks for missing details). |
| `แก้ค่ากาแฟเมื่อวานจาก 90 เป็น 75 บาท` | Finds the posted entry, asks you to choose if multiple entries match, and shows before/after values before applying the correction. |
| `สร้างหมวดสัตว์เลี้ยง แล้วตั้งงบเดือนนี้ 2,000 บาท` | Prepares a linked management plan for review. Also supports accounts, savings goals, and recurring schedules. |

> **Note:** Model-backed interpretation and receipt reading depend on your configured model. See the [assistant guide](docs/AI_ASSISTANT.md) for supported operations and examples.

**Web & Telegram.** Use Web Chat to paste images, follow streamed replies with optional collapsible Thinking, edit drafts inline on `ChatDraftCard`, stop generation, search saved rooms, or start a temporary chat. A linked Telegram bot shares the workspace's Chat routing with native `/` commands (`/menu`, `/balance`, `/summary`, `/budget`, `/recent`, `/inbox`, `/workspace`, `/new`, `/stop`, `/help`, `/unlink`), instant SQL views, HTML replies with budget bars, live streaming with a stop button, uncompressed receipt document uploads, and inline approval keyboards. *(Telegram messages and images pass through Telegram's servers.)*

---

## Explore the app

<p align="center">
  <img src="docs/media/dashboard.webp" alt="Smart Finance dashboard showing monthly spending, income and net balance with synthetic data" width="900" />
</p>

| Area | What you can do |
| --- | --- |
| **Transactions & accounts** | Record income, expenses, opening balances, transfers, and credit-card payments. Correct or reverse posted entries with a full audit trail. |
| **Dashboard & insights** | Browse monthly cash flow and current balances. Analyze today, yesterday, this week, or custom ranges by category/account with period comparisons and drill-downs. |
| **Planning** | Set category budgets and savings goals. Recurring schedules prepare proposals for review in AI Inbox. |
| **Statement import & export** | Import CSV, XLSX (multi-sheet with auto header detection), or text-based PDF (optional password) statements, map columns, review duplicates, confirm in batch, and export CSVs. |
| **Workspaces, security & offline** | Separate personal and shared workspaces via membership checks. Includes TOTP 2FA, recovery codes, remote session/Telegram revocation, and an encrypted PWA offline vault (PBKDF2). |

<details>
<summary><strong>See the AI Inbox receipt review screen</strong></summary>
<br />
<p align="center">
  <img src="docs/media/receipt-review.webp" alt="AI Inbox review showing a synthetic ฿125 slip with editable amount, date, account and category" width="850" />
</p>
</details>

---

## How it works

### The model reads and proposes. The application verifies and posts.

```mermaid
flowchart LR
    UI[Web Chat or Telegram] --> Worker[Assistant worker]
    Worker <--> Model[Configured AI model]
    Worker --> Tools[Scoped read & draft tools]
    Tools -->|Read posted data| Ledger[(PostgreSQL ledger)]
    Tools --> Review[Review draft]
    Review --> Confirm[User confirmation]
    Confirm --> Posting[Validated posting]
    Posting --> Ledger
```

- **SQL-grounded financial answers.** The model calls scoped tools for balances (`as_of`), totals, budgets, transactions, insights, trends, rankings, and a deterministic `calculate` tool. The backend enforces workspace isolation, computes monetary figures in SQL, and attaches verified Evidence Cards.
- **Hybrid harness profiles (`auto | standard | compact`).** `standard` uses an 8-tool static catalog, KV-cache-safe prefixes, parallel read calls, and direct vision for large/cloud models. `compact` uses a lean catalog with `load_toolkit`, sequential tool calls, Smart Numeric Guardrails, 2-stage receipt OCR, and draft completion guards for Ollama and small local models.
- **Interactive drafts & atomic posting.** Drafts persist across follow-ups. Web Chat renders `ChatDraftCard` with inline quick-edit (description, amount, date, account, category/destination, batch item removal) and quick-reply chips; Telegram offers inline confirmation, clarification, and Inbox approval keyboards. Amounts are stored as integer satang, and only an authenticated user confirmation writes to the ledger.
- **Configurable provider routing.** Connect Ollama, Gemini, OpenRouter, Groq, or any OpenAI-compatible endpoint. Share a connection across Chat and Extract profiles, configure `harness_profile`, fallback order, timeouts, retries, Thinking, temperature, and output limits. API keys are encrypted on the backend, and the workspace Cloud AI toggle governs hosted routes.

---

## Quick Start

Requires Docker with **Compose v2.24.4+**. Prebuilt multi-arch images (`linux/amd64` + `linux/arm64`) are published publicly on GHCR — **no login required**.

### Option A: Standalone Docker Compose *(Recommended — no `git clone`)*

Works directly with Docker Compose CLI, **Portainer**, or **Dockge** using a single `docker-compose.yml` + `.env`:

```bash
mkdir smart-finance && cd smart-finance
curl -fsSL https://raw.githubusercontent.com/SurakTH/smart-finance/main/deploy/docker-compose.standalone.yml -o docker-compose.yml
curl -fsSL https://raw.githubusercontent.com/SurakTH/smart-finance/main/.env.example -o .env

# Generate required secrets (POSTGRES_PASSWORD, ENCRYPTION_KEY, REDIS_PASSWORD)
python3 -c "
import base64, os, secrets
from pathlib import Path
p = Path('.env')
t = p.read_text()
t = t.replace('POSTGRES_PASSWORD=\n', f'POSTGRES_PASSWORD={secrets.token_hex(32)}\n', 1)
t = t.replace('ENCRYPTION_KEY=\n', f'ENCRYPTION_KEY={base64.urlsafe_b64encode(os.urandom(32)).decode()}\n', 1)
t = t.replace('REDIS_PASSWORD=\n', f'REDIS_PASSWORD={secrets.token_hex(32)}\n', 1)
p.write_text(t)
os.chmod(p, 0o600)
"

docker compose pull
docker compose up -d --wait --wait-timeout 180
docker compose exec api python -m app.bootstrap
```

Pin a specific release anytime by setting `SF_IMAGE_TAG=v0.3.4` in `.env` (defaults to `latest`). The `migrate` service automatically runs `alembic upgrade head` before `api` and `worker` start.

<details>
<summary><strong>Copy-paste standalone <code>docker-compose.yml</code> (Portainer / Dockge)</strong></summary>

```yaml
name: smart-finance

x-backend: &backend
  image: ${BACKEND_IMAGE:-ghcr.io/surakth/smart-finance/backend:${SF_IMAGE_TAG:-latest}}
  env_file: .env
  environment:
    DATABASE_URL: postgresql+psycopg://finance:${POSTGRES_PASSWORD:?set POSTGRES_PASSWORD in .env}@postgres:5432/finance
    REDIS_URL: ${REDIS_URL:-redis://redis:6379/0}
    REDIS_PASSWORD: ${REDIS_PASSWORD:-}
    ALLOW_REGISTRATION: ${ALLOW_REGISTRATION:-false}
    ENABLE_API_DOCS: ${ENABLE_API_DOCS:-false}
    TRUSTED_PROXY_IPS: ${TRUSTED_PROXY_IPS:-127.0.0.1,172.16.0.0/12}
    AI_PRIVATE_ENDPOINTS: ${AI_PRIVATE_ENDPOINTS:-auto}
    AI_ALLOWED_HOSTS: ${AI_ALLOWED_HOSTS:-}
  restart: unless-stopped
  security_opt: [no-new-privileges:true]
  cap_drop: [ALL]
  pids_limit: 256
  mem_limit: 1g
  extra_hosts: ['host.docker.internal:host-gateway']

services:
  postgres:
    image: postgres:17-alpine
    environment:
      POSTGRES_DB: finance
      POSTGRES_USER: finance
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:?set POSTGRES_PASSWORD in .env}
    volumes: [pgdata:/var/lib/postgresql/data]
    networks: [internal]
    security_opt: [no-new-privileges:true]
    pids_limit: 256
    mem_limit: 1g
    healthcheck:
      test: [CMD-SHELL, pg_isready -U finance -d finance]
      interval: 5s
      retries: 20
    restart: unless-stopped

  redis:
    image: redis:7-alpine
    command:
      - sh
      - -c
      - |
        if [ -n "$$REDIS_PASSWORD" ]; then
          exec redis-server --save 60 1 --appendonly yes --maxmemory 128mb --maxmemory-policy noeviction --requirepass "$$REDIS_PASSWORD"
        else
          exec redis-server --save 60 1 --appendonly yes --maxmemory 128mb --maxmemory-policy noeviction
        fi
    environment:
      REDIS_PASSWORD: ${REDIS_PASSWORD:-}
    volumes: [redisdata:/data]
    networks: [internal]
    security_opt: [no-new-privileges:true]
    pids_limit: 128
    mem_limit: 256m
    healthcheck:
      test:
        - CMD-SHELL
        - |
          if [ -n "$$REDIS_PASSWORD" ]; then
            REDISCLI_AUTH="$$REDIS_PASSWORD" redis-cli ping
          else
            redis-cli ping
          fi
      interval: 5s
      retries: 20
    restart: unless-stopped

  migrate:
    <<: *backend
    command: [alembic, upgrade, head]
    networks: [internal]
    restart: 'no'
    depends_on:
      postgres: {condition: service_healthy}

  api:
    <<: *backend
    networks: [edge, internal]
    depends_on:
      migrate: {condition: service_completed_successfully}
      redis: {condition: service_healthy}
    healthcheck:
      test: [CMD, python, -c, "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')"]
      interval: 10s
      retries: 10

  worker:
    <<: *backend
    command: [python, -m, app.worker]
    networks: [internal]
    depends_on:
      api: {condition: service_healthy}
    healthcheck:
      test: [CMD, python, -m, app.worker_health]
      interval: 10s
      timeout: 3s
      retries: 3
      start_period: 20s

  telegram:
    <<: *backend
    profiles: [telegram]
    command: [python, -m, app.bot]
    networks: [internal]
    depends_on:
      api: {condition: service_healthy}
    healthcheck:
      test: [CMD, python, -c, "import pathlib, time; cmd = pathlib.Path('/proc/1/cmdline').read_text(errors='ignore'); hb = pathlib.Path('/tmp/sf-telegram-heartbeat'); assert 'app.bot' in cmd and hb.exists() and (time.time() - hb.stat().st_mtime) < 120"]
      interval: 30s
      timeout: 5s
      retries: 3
      start_period: 15s

  ollama:
    image: ollama/ollama:latest
    profiles: [local-ai]
    volumes: [ollamadata:/root/.ollama]
    networks: [internal]
    restart: unless-stopped

  web:
    image: ${WEB_IMAGE:-ghcr.io/surakth/smart-finance/web:${SF_IMAGE_TAG:-latest}}
    environment:
      API_INTERNAL_URL: http://api:8000
    networks: [edge]
    restart: unless-stopped
    security_opt: [no-new-privileges:true]
    cap_drop: [ALL]
    pids_limit: 256
    mem_limit: 768m
    healthcheck:
      test: [CMD, node, -e, "fetch('http://127.0.0.1:3000/offline.html').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"]
      interval: 15s
      timeout: 5s
      retries: 5
      start_period: 15s
    depends_on:
      api: {condition: service_healthy}

  proxy:
    image: caddy:2-alpine
    ports: ['${BIND_ADDRESS:-127.0.0.1}:${APP_PORT:-8080}:80']
    configs:
      - source: caddyfile
        target: /etc/caddy/Caddyfile
    networks: [edge]
    security_opt: [no-new-privileges:true]
    pids_limit: 128
    mem_limit: 256m
    healthcheck:
      test: [CMD-SHELL, "wget -q --spider http://127.0.0.1:80/api/health"]
      interval: 15s
      timeout: 5s
      retries: 5
      start_period: 10s
    restart: unless-stopped
    depends_on:
      web: {condition: service_healthy}

configs:
  caddyfile:
    content: |
      {
          servers {
              trusted_proxies static private_ranges
          }
      }

      :80 {
          request_body {
              max_size 10MB
          }
          handle_path /api/* {
              reverse_proxy api:8000
          }
          handle {
              reverse_proxy web:3000
          }
          header {
              ?X-Content-Type-Options nosniff
              ?Referrer-Policy no-referrer
              ?X-Frame-Options DENY
          }
      }

networks:
  edge: {}
  internal: {}

volumes:
  pgdata: {}
  redisdata: {}
  ollamadata: {}
```

</details>

### Option B: Build from source / Git checkout

```bash
git clone https://github.com/SurakTH/smart-finance.git
cd smart-finance
python3 scripts/configure.py
docker compose up -d --build --wait --wait-timeout 180
docker compose exec api python -m app.bootstrap
```

To run prebuilt GHCR images from the cloned checkout instead of building locally:

```bash
SF_IMAGE_TAG=v0.3.4 docker compose -f compose.yaml -f compose.release.yaml pull
SF_IMAGE_TAG=v0.3.4 docker compose -f compose.yaml -f compose.release.yaml up -d --no-build --wait --wait-timeout 180
```

### Docker Compose operations

- **Optional profiles:**
  - Telegram bot (set `TELEGRAM_BOT_TOKEN` in `.env`): `docker compose --profile telegram up -d`
  - Bundled Ollama: `docker compose --profile local-ai up -d`
- **HTTPS & reverse proxy:**
  - Behind an existing proxy (Nginx Proxy Manager, Caddy, Traefik, Cloudflare Tunnel): forward traffic to `http://<host>:8080`, set `APP_ORIGIN=https://your-domain` and `COOKIE_SECURE=true` in `.env`, and append your proxy's IP to `TRUSTED_PROXY_IPS` if it runs on another host.
  - Built-in Caddy HTTPS (from a Git checkout): set `APP_DOMAIN=your-domain`, `APP_ORIGIN=https://your-domain`, and `COOKIE_SECURE=true`, then run `docker compose -f compose.yaml -f compose.https.yaml -f compose.release.yaml up -d --no-build --wait`.
- **Upgrade:**
  ```bash
  docker compose pull && docker compose up -d --wait --wait-timeout 180
  ```
- **Backup PostgreSQL:**
  ```bash
  docker compose exec -T postgres pg_dump -U finance -d finance -Fc > smart-finance-backup.dump
  ```
  *(From a Git checkout, `sh scripts/backup.sh` also validates the dump with `pg_restore --list` and auto-prunes old backups using `BACKUP_RETENTION_DAYS`.)*

Open [http://localhost:8080](http://localhost:8080) and sign in with the account you created during bootstrap. To configure AI, go to **บริการทั้งหมด → ศูนย์ตั้งค่า AI**, add a connection, and select a Chat model that supports tools. Enable image support for a vision-capable Chat model or configure a separate Extract profile for AI Inbox.

---

## Stack & verification

| Layer | Technologies |
| --- | --- |
| **Web** | Next.js 16, React 19, TypeScript, Tailwind CSS, Radix UI |
| **API & accounting** | FastAPI, SQLAlchemy, Alembic, PostgreSQL 17 |
| **Background work** | Redis 7, Python worker, aiogram |
| **Delivery** | Docker Compose, Caddy or Nginx, GitHub Actions, GHCR (`amd64` + `arm64`) |

- **Automated CI (`v0.3.2–v0.3.4`).** Runs on public GitHub-hosted runners: **928 PostgreSQL 17 backend tests**, **113 desktop/mobile Playwright E2E tests** (56 desktop + 57 mobile), deployment helper unit tests, standalone Compose validation, and full backup/restore verification. Releases assemble multi-arch `linux/amd64` + `linux/arm64` images on GHCR.
- **Local-model evaluations (`v0.2.1`).** Synthetic Ollama evaluations on `gemma4:e4b` (`compact`, Thinking `default`, temp `0.1`) scored **75/77 (97.4%)** on `full` (4.8s median, 0 timeouts), **42/42 (100%)** on `clarifications`, **38/39 (97.4%)** on `v02-capabilities`, and **30/32 (93.8%)** on synthetic Thai beta receipts. `Qwen3.5-9B-Uncensored-Aggressive` reached **80/82 (97.6%)** and `gemma4:26b` (`standard`) reached **74/79 (93.7%)**. See [evaluation notes](docs/SMALL_MODELS.md) for full details and limits.

---

## Documentation

| Guide | Description |
| --- | --- |
| [คู่มือภาษาไทย](docs/README.md) | Full Thai setup, demo, and feature index |
| [AI Assistant](docs/AI_ASSISTANT.md) · [AI Inbox](docs/AI_INBOX.md) | Supported chat operations, slip OCR, and Telegram Pro |
| [Statement Import](docs/STATEMENT_IMPORT.md) | Deterministic CSV, XLSX, and PDF import guide |
| [Architecture](docs/ARCHITECTURE.md) · [AI Runtime](docs/AI_RUNTIME.md) | Data model, tenant isolation, concurrency, and commit fence |
| [Model Settings](docs/MODEL_SETTINGS.md) · [AI Settings Hub](docs/AI_SETTINGS_HUB.md) | Provider connections, profiles, and tuning |
| [CI/CD](docs/CICD.md) · [Nginx](docs/NGINX.md) · [`.env.example`](.env.example) | Deployment architecture, reverse proxy, and environment variables |
| [Small Models](docs/SMALL_MODELS.md) · [Verification](docs/VERIFICATION.md) · [Roadmap](docs/ROADMAP.md) | Real-model benchmarks, test logs, and roadmap |
| [Changelog](CHANGELOG.md) | Release history and upgrade notes |

---

## Scope

Smart Finance supports THB. Receipt extraction can misread fields and cannot verify whether a payment actually settled — always review suggested amounts, dates, and categories before confirming. Offline mode covers selected encrypted snapshots and drafts; AI calls and ledger posting require server connectivity.

## License

Smart Finance is licensed under the [MIT License](LICENSE).
