# Microservices Shop

A small online-shop backend split into four Python (FastAPI) services behind an API gateway, with a shared library, one Postgres server (a database and role per service), and Prometheus + Grafana for monitoring. It is a portfolio project that demonstrates service boundaries, gateway concerns (auth, rate limiting, circuit breaking), a cross-service order flow with compensation, and observability.

## Architecture

```mermaid
flowchart LR
  C[Client] -->|HTTP :8080| G[gateway]
  G -->|/api/auth| A[auth]
  G -->|/api/products| K[catalog]
  G -->|/api/orders| O[orders]
  O -->|reserve / release stock| K
  A --- DA[(auth DB)]
  K --- DK[(catalog DB)]
  O --- DO[(orders DB)]
  P[Prometheus] -.scrapes /metrics.-> G & A & K & O
  GR[Grafana] --> P
```

Only the gateway publishes an application port. Postgres is not published at all; Prometheus and Grafana are bound to `127.0.0.1`.

## Services

| Service | Responsibility | Own database |
|---|---|---|
| `gateway` | Single entry point: JWT check, rate limit, circuit breaker, routing, request IDs, metrics | none |
| `auth` | Register, login (JWT), current user, user/role admin | `auth` |
| `catalog` | Products CRUD, stock, internal reservation API used by orders | `catalog` |
| `orders` | Create/pay/cancel orders, status flow, compensation on failure | `orders` |
| `common/` | Shared library: settings, JWT, JSON logging, request context, health, Prometheus middleware, DB helpers | n/a |

## Gateway features

- Route table: `/api/auth`, `/api/products`, `/api/orders` mapped to upstreams; longest-prefix match; paths with `.`/`..` segments rejected.
- JWT verification at the edge. Public: `POST /api/auth/register`, `POST /api/auth/login`, and `GET/HEAD/OPTIONS` on `/api/products`. Everything else needs a bearer token.
- Token-bucket rate limiting (429), per client.
- Circuit breaker per upstream (closed / open / half-open), fast 503 while open.
- Upstream timeout, request body size limit, `X-Request-ID` propagated and returned.
- `/internal/*` routes of the services are not exposed through the gateway.
- Aggregated `/health` and cheap `/livez`; `/metrics`.

## Endpoints through the gateway (`http://localhost:8080`)

| Method and path | Auth | Notes |
|---|---|---|
| `POST /api/auth/register`, `POST /api/auth/login` | public | login returns a JWT |
| `GET /api/auth/me` | user | |
| `GET /api/auth/users`, `PUT /api/auth/users/{id}/role` | admin | |
| `GET /api/products`, `GET /api/products/{id}` | public | paginated list |
| `POST/PATCH/PUT/DELETE /api/products[/{id}]` | admin | |
| `POST /api/orders` | user | reserves stock in catalog; 409 if insufficient, 503 if catalog down |
| `GET /api/orders`, `GET /api/orders/{id}` | user | own orders (admin sees all) |
| `POST /api/orders/{id}/pay`, `POST /api/orders/{id}/cancel` | user | cancel releases stock |
| `PUT /api/orders/{id}/status` | admin | validated against the status graph |
| `GET /health`, `GET /livez`, `GET /metrics` | public | on the gateway itself |

Order status flow: `pending -> confirmed -> paid -> shipped -> delivered`; `confirmed`/`paid` may go to `cancelled`; `pending` may go to `failed`.

Example:

```bash
curl -s -X POST localhost:8080/api/auth/login -H 'content-type: application/json' \
  -d '{"email":"admin@example.com","password":"<ADMIN_PASSWORD>"}'
curl -s localhost:8080/api/products
```

## Run with Docker Compose

```bash
cp .env.example .env        # then replace every CHANGE_ME value
docker compose up --build -d   # or: make up
curl localhost:8080/health
```

Prometheus: http://localhost:9090 - Grafana: http://localhost:3000 (user `admin`, password `GRAFANA_ADMIN_PASSWORD`).

### Environment variables

| Variable | Used by | Purpose |
|---|---|---|
| `JWT_SECRET` | all | HMAC secret; required when `ENVIRONMENT=production` |
| `ENVIRONMENT` | all | `production` enforces a real secret |
| `POSTGRES_PASSWORD`, `AUTH_DB_PASSWORD`, `CATALOG_DB_PASSWORD`, `ORDERS_DB_PASSWORD` | postgres, services | superuser and per-service role passwords |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | auth | bootstrap admin account |
| `SEED_DEMO_DATA` | catalog | insert demo products into an empty catalog |
| `RATE_LIMIT_CAPACITY`, `RATE_LIMIT_PER_SECOND` | gateway | token bucket size / refill |
| `BREAKER_FAILURE_THRESHOLD`, `BREAKER_RESET_SECONDS` | gateway | breaker tuning |
| `UPSTREAM_TIMEOUT` | gateway | seconds |
| `DATABASE_URL` | auth, catalog, orders | defaults to SQLite files when unset |
| `CATALOG_URL`, `CATALOG_TIMEOUT` | orders | catalog base URL / timeout |
| `AUTH_URL`, `CATALOG_URL`, `ORDERS_URL`, `MAX_BODY_BYTES`, `TRUST_PROXY`, `HEALTH_TIMEOUT` | gateway | upstreams and limits |
| `TOKEN_TTL_SECONDS`, `PASSWORD_ITERATIONS` | auth | token lifetime, PBKDF2 cost |
| `GRAFANA_ADMIN_PASSWORD` | grafana | admin password |
| `LOG_LEVEL` | all | JSON logs |

## Monitoring

- Every service exposes `/metrics`: `http_requests_total`, `http_request_duration_seconds`, in-progress gauge.
- Gateway: `gateway_upstream_requests_total`, `gateway_upstream_duration_seconds`, `gateway_circuit_breaker_state`, `gateway_circuit_breaker_rejections_total`, `gateway_rate_limited_total`, `gateway_auth_failures_total`.
- Orders: `orders_created_total{result}`, `orders_compensations_total{result}`.
- Alerts (`monitoring/alert_rules.yml`): ServiceDown, CircuitBreakerOpen, HighErrorRate, HighLatencyP95, GatewayRateLimitingHigh, GatewayAuthFailuresSpike, OrderCompensationFailed, OrderFailureRatioHigh. There is no Alertmanager, so alerts are visible in the Prometheus UI only.
- Grafana is provisioned with the Prometheus datasource and a dashboard provider, but **no dashboard JSON is included yet** (`monitoring/grafana/dashboards/` is empty).

## Testing

```bash
pip install -r requirements-dev.txt
make test            # or run the commands below
cd services/<name> && python -m pytest -q
python -m pytest -q tests
```

Counts, all passing locally on Python 3.13 (CI targets 3.12; the Dockerfiles use 3.12):

| Suite | Tests |
|---|---|
| gateway | 62 |
| auth | 27 |
| catalog | 38 |
| orders | 44 |
| root (`tests/common`, `tests/e2e`) | 46 |
| **Total** | **217** |

The e2e tests wire the real services together in-process (no Docker, no network).

## Status & limitations

- **Docker images and `docker-compose.yml` have never been run.** No Docker daemon was available when this was built. The Dockerfiles, compose file, Postgres init script and Prometheus/Grafana config are written carefully but untested end to end. The CI workflow includes `docker compose config` and image builds so the first push will show whether they work.
- Tests run against SQLite; the Postgres path (psycopg2 URLs) is untested.
- No real message broker. Services talk over synchronous HTTP; the order flow is a saga-style sequence with compensation.
- Compensation is best-effort: if the stock release call fails, the failure is logged and counted (`orders_compensations_total{result="failed"}`, alert `OrderCompensationFailed`) and needs manual reconciliation. There is no retry queue or reconciler job.
- Payment is simulated (`/pay` just changes status).
- SQLite is the default when `DATABASE_URL` is unset; schemas are created at startup with no migration tool.
- Rate limiter and circuit breaker state are in-memory per gateway process, so they are not shared across replicas.
- No TLS, no token revocation/refresh, no Alertmanager, no tracing, no Grafana dashboards yet.

## Docs

- [docs/architecture.md](docs/architecture.md)
- [docs/decisions.md](docs/decisions.md)

License: see [LICENSE](LICENSE).
