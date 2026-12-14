# Nomad_new — Enterprise Multi-Tenant B2B SaaS Platform

A production-grade, multi-tenant B2B SaaS backend and developer portal engineered with **FastAPI**, **SQLAlchemy 2.0 (Async)**, **MySQL 8.0**, **Redis 7**, **Jinja2**, and **HTMX**.

---

## 🏛️ System Architecture

```
                    ┌────────────────────────────────────────────────────────┐
                    │                      Client Tier                       │
                    └───────────┬────────────────────────────────┬───────────┘
                                │                                │
                   M2M Traffic  │                                │ Browser Session
           (X-API-Key: nmd_live_...)                    (Authorization: Bearer <JWT>)
                                │                                │
                                ▼                                ▼
┌────────────────────────────────────────────────────────────────────────────────────────────┐
│                                 FastAPI Gateway (Uvicorn)                                  │
│                                                                                            │
│   ┌────────────────────────────────────────────────────────────────────────────────────┐   │
│   │                         RequestIdMiddleware (X-Request-ID)                         │   │
│   └─────────────────────────────────────────┬──────────────────────────────────────────┘   │
│                                             ▼                                              │
│   ┌────────────────────────────────────────────────────────────────────────────────────┐   │
│   │                 Dependency Injection: get_current_auth (app/api/deps.py)           │   │
│   │  • Dual-Auth: Resolves Caller (JWT claims vs SHA-256 Key Hash)                     │   │
│   │  • Strict Tenancy: Extracts & contextvars.set(tenant_id)                           │   │
│   │  • Atomic Rate Limiting: Evaluates Redis Lua Token-Bucket (60 / 600 req/min)       │   │
│   │  • Quota Accounting: Evaluates Calendar Month Limits (10k / 500k req/month)       │   │
│   │  • Telemetry: Dispatches non-blocking UsageEvent telemetry record                  │   │
│   └─────────────────────────────────────────┬──────────────────────────────────────────┘   │
│                                             ▼                                              │
│           ┌─────────────────────────────────┴─────────────────────────────────┐            │
│           ▼                                                                   ▼            │
│   ┌───────────────────────────────┐                   ┌───────────────────────────────┐    │
│   │    REST API Routers (M2M)     │                   │    Server-Driven UI (HTMX)    │    │
│   │  • POST /auth/register        │                   │  • GET /ui/dashboard          │    │
│   │  • POST /auth/login           │                   │  • POST /ui/keys (Row Swap)   │    │
│   │  • POST /keys (Single Reveal) │                   │  • POST /ui/projects          │    │
│   │  • GET /projects (Paginated)  │                   │  • DELETE /ui/projects/{id}   │    │
│   │  • GET /reports/usage         │                   │  (Returns partial HTML via    │    │
│   │  (Returns application/json)   │                   │   Jinja2 + Tailwind CSS)      │    │
│   └───────────────┬───────────────┘                   └───────────────┬───────────────┘    │
└───────────────────┼───────────────────────────────────────────────────┼────────────────────┘
                    │                                                   │
                    ▼                                                   ▼
┌───────────────────────────────────────┐           ┌────────────────────────────────────────┐
│        Redis 7 In-Memory Store        │           │           MySQL 8.0 Database           │
│  • Atomic Lua scripts                 │           │  • Shared Schema with tenant_id        │
│  • Sliding-window rate limit counters │           │  • Composite indexes:                  │
│  • Monthly calendar quotas            │           │    (tenant_id, is_deleted)             │
│  • Fail-open / Fail-closed resilience │           │    (tenant_id, created_at)             │
└───────────────────────────────────────┘           │  • Soft deletion mixins                │
                                                    └────────────────────────────────────────┘
```

---

## ⚡ Core Engineering Highlights

### 1. Dual-Authentication Strategy
- **Browser Portal Sessions (`JWT`)**: Signed using `HS256` and the server's 256-bit `SECRET_KEY`. Decodes user role (`owner`, `admin`, `member`) and associated `tenant_id`.
- **Machine-to-Machine (`API Keys`)**: Generated in high-entropy `nmd_live_<hex32>` format. Only the SHA-256 hash digest is persisted at rest. Raw keys are shown strictly once upon creation.

### 2. Multi-Tenant Data Isolation
- Queries never accept `tenant_id` from client payloads.
- The `get_current_auth` dependency resolves the tenant from cryptographic credentials.
- All ORM queries in `app/services/` enforce `WHERE tenant_id = :tenant_id`.
- Database indexes are composite: `(tenant_id, is_deleted)` and `(tenant_id, created_at)` for sub-millisecond query execution.

### 3. Redis Lua Atomic Rate Limiting & Monthly Quotas
- Eliminates race conditions under high concurrency using atomic Redis Lua scripts (`EVAL`).
- Uses a **fixed-window counter** (`INCR` + `EXPIRE` per calendar minute / month), not a sliding window — simple and race-free, but allows short bursts near window boundaries. Swap in a sorted-set based sliding window in `app/core/rate_limiter.py` if that matters for your traffic pattern.
- Enforces tier-based limits:
  - **Free Tier:** 60 req/min, 10,000 requests/month.
  - **Pro Tier:** 600 req/min, 500,000 requests/month.
- Configurable **Fail-Open** (`REDIS_FAIL_MODE="open"`) to maintain uptime during transient Redis failures or **Fail-Closed** (`"closed"`) for strict billing protection.
- Standard response headers injected: `X-RateLimit-Limit`, `X-RateLimit-Remaining`, and `X-RateLimit-Reset`.

### 4. Login Brute-Force Protection
- Failed login attempts are tracked independently per-email and per-IP (Redis-backed, with an in-process fallback if Redis is down).
- Client IP is taken from `request.client.host` by default. Set `TRUST_PROXY_HEADERS=True` in `.env` **only** if the app sits behind a reverse proxy/load balancer that sets `X-Forwarded-For` itself and strips any client-supplied value — otherwise the header can be forged to dodge the per-IP lockout.

### 5. Server-Driven UI (MVT with HTMX)
- Zero JavaScript build steps, Webpack, or NPM dependencies required.
- FastAPI renders partial HTML fragments using **Jinja2**; **HTMX** swaps DOM elements dynamically (`hx-swap="outerHTML"`, `hx-swap="afterbegin"`).
- Dynamic quota progress bar changes color as thresholds are reached (Green < 80%, Amber 80–90%, Red >= 90%).

---

## 🚀 Quickstart Guide

### Option A: Running with Docker Compose (Recommended)

1. **Start all services (FastAPI + MySQL 8.0 + Redis 7):**
   ```bash
   docker-compose up --build -d
   ```
2. **Seed sample tenants, users, and projects:**
   ```bash
   docker-compose exec api python scripts/seed_data.py
   ```
3. **Open Developer Portal:**
   Visit [http://localhost:8000/ui/dashboard](http://localhost:8000/ui/dashboard)

---

### Option B: Local Virtual Environment Setup

1. **Create and activate Python 3.11 virtual environment:**
   ```bash
   python -m venv venv
   # On Windows:
   .\venv\Scripts\activate
   # On Linux/macOS:
   source venv/bin/activate
   ```
2. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```
3. **Seed demo data:**
   ```bash
   python scripts/seed_data.py
   ```
4. **Launch development server:**
   ```bash
   uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
   ```

---

## 🧪 Automated Testing Suite

Run the complete Pytest suite (tests run against an isolated in-memory async SQLite engine with mocks):

```bash
pytest -v
```

### Test Coverage Summary
- `tests/test_auth.py`: Onboarding, user registration, JWT token generation, password verification, and RBAC.
- `tests/test_api_keys.py`: SHA-256 key hashing, prefix generation, scope enforcement, and instant revocation.
- `tests/test_tenancy.py`: Verification that Tenant A cannot access, query, or delete Tenant B's data.
- `tests/test_rate_limiter.py`: Rate limit headers, quota percentages, and Redis fail-open resilience.
- `tests/test_projects.py`: Pagination calculation and soft-delete verification.

---

## 📈 High-Concurrency Load Testing

Run Locust to stress test multi-tenant throughput:

```bash
locust -f scripts/run_locust.py --host http://localhost:8000
```
Open [http://localhost:8089](http://localhost:8089) to configure concurrent users and monitor real-time RPS, p99 latency, and rate-limiting behavior.
