# Multi-Tenant Isolation Backend

A backend system that serves multiple client organizations ("tenants") from shared infrastructure, while guaranteeing strict data isolation, per-tenant rate limiting, usage quotas, and usage metering — the same architecture problem real B2B SaaS products (Slack, Notion, etc.) have to solve.

Built to demonstrate backend-engineering fundamentals: concurrency-safe isolation, atomic rate limiting under load, and observability — not just CRUD-with-auth.

## Features

- **Tenant provisioning** — a single API call creates a tenant and issues a unique API key
- **Data isolation** — every request is authenticated by API key, and every database query is scoped to that tenant through a single shared dependency (`get_current_tenant`). No route can bypass it, and no client input can specify another tenant's ID
- **Atomic rate limiting** — per-tenant, tier-based request limits enforced via a Redis Lua script (atomic check-and-increment), avoiding the race conditions a naive read-then-write counter would have under concurrent requests
- **Usage quotas** — monthly per-tenant call limits, enforced the same way as rate limits
- **Usage metering** — every authenticated request is logged; a `/reports/usage` endpoint aggregates it into a per-tenant, per-endpoint, per-day summary — the shape a billing system would consume
- **Structured logging** — every log line is tagged with a request ID and tenant ID for traceability
- **Health checks** — `/health` verifies real MySQL and Redis connectivity, not a hardcoded response
- **CI pipeline** — GitHub Actions runs the full automated test suite (isolation, rate limiting, provisioning, health) against a fresh MySQL/Redis instance on every push

## Tech Stack

Python · FastAPI · MySQL · Redis · Docker Compose · pytest · Locust

## Architecture

```
Client
  │  X-API-Key header
  ▼
Middleware (get_current_tenant)
  │  1. Resolve tenant from API key (401 if invalid)
  │  2. Check rate limit (Redis, atomic Lua script)
  │  3. Check monthly quota (Redis, atomic Lua script)
  │  4. Log usage event
  ▼
Route (tenant-scoped query only — no client-supplied tenant_id anywhere)
  ▼
MySQL (shared schema, tenant_id column, filtered on every query through the dependency)
```

Isolation is enforced structurally: no route ever trusts a client-supplied tenant ID — the tenant is always resolved server-side from the API key before any query runs.

## Getting Started

```bash
docker-compose up -d --build
```

This starts three containers: `mysql`, `redis`, and `api` (FastAPI on port 8000).

Create a tenant:

```bash
curl -X POST http://localhost:8000/tenants \
  -H "Content-Type: application/json" \
  -d '{"name": "Acme Corp", "tier": "free"}'
```

Use the returned `api_key` to create and list tasks:

```bash
curl -X POST http://localhost:8000/tasks \
  -H "X-API-Key: <your_api_key>" \
  -H "Content-Type: application/json" \
  -d '{"title": "My first task"}'

curl http://localhost:8000/tasks -H "X-API-Key: <your_api_key>"
```

## Running Tests

```bash
docker-compose exec api pytest tests/ -v
```

9 tests cover isolation (including a cross-tenant data-leak proof), atomic rate limiting under concurrency, provisioning, and health checks. All run automatically in CI on every push.

## Load Test Results

Ran with [Locust](https://locust.io), simulating up to 60 concurrent tenants continuously provisioning, creating tasks, listing tasks, and attempting cross-tenant reads, sustained across multiple 10+ minute runs.

**Run:** 60 concurrent simulated tenants · 45,000+ total requests across test runs

| Endpoint | Requests | Failures |
|---|---|---|
| `POST /tenants` (provision) | 60 | 0 |
| `POST /tasks` (create) | 15,198 | 0 |
| `GET /tasks` (list) | 22,974 | 0 |
| `GET /tasks` (cross-tenant isolation check) | 7,540 | 0 |
| **Aggregated** | **45,772** | **0 (0%)** |

**Correctness held completely under sustained concurrent load.** Across every run, 0 requests failed and 0 cross-tenant data leaks occurred — over 7,500 cross-tenant read attempts (one tenant's key querying data scoped to a different, randomly-selected tenant) returned zero leaked records. Rate limiting and quota enforcement stayed accurate throughout, and all 60 tenants were provisioned concurrently with no ID collisions or partial failures.

## Project Structure

```
app/
├── main.py              # FastAPI app, middleware registration, startup
├── config.py             # env/config loading
├── db.py                  # MySQL connection/session
├── models.py               # Tenant, Task, UsageEvent
├── deps.py                  # tenant resolution + isolation + rate/quota checks
├── limits.py                 # atomic Redis rate limiter & quota checker
├── logging_config.py          # structured logging, request-id middleware
├── health.py                   # GET /health
├── routes_tenants.py            # POST /tenants
├── routes_tasks.py               # POST/GET /tasks
└── routes_reports.py              # GET /reports/usage

tests/                              # isolation, rate limit, provisioning, health
loadtest/locustfile.py               # concurrent multi-tenant load test
.github/workflows/test.yml            # CI
```
