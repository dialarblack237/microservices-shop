# Architecture decision records

## ADR 1: Single gateway as the only public entry point
**Status:** accepted. **Decision:** clients reach services only through the gateway, which owns JWT checks, rate limiting, circuit breaking and routing. Internal endpoints (`/internal/*`) are simply not in the route table. **Consequences:** one place for edge policy and one exposed port; the gateway is a single point of failure and must be scaled horizontally in real use. Services still verify JWTs themselves (defence in depth).

## ADR 2: Database per service on one Postgres server
**Status:** accepted. **Decision:** `auth`, `catalog`, `orders` each have their own database and role, created by `postgres/init-databases.sh`. **Consequences:** no cross-service joins or shared tables, services can evolve schemas independently; one server keeps the demo cheap but is not real fault isolation. SQLite is the fallback when `DATABASE_URL` is unset, which keeps tests fast.

## ADR 3: Synchronous HTTP between services, no broker
**Status:** accepted for this scope. **Decision:** orders calls catalog over HTTP. **Consequences:** simple to run, test and debug; orders availability depends on catalog (returns 503 when it is down). A broker would decouple them but adds infrastructure that could not be verified here.

## ADR 4: Saga with best-effort compensation and idempotent reservations
**Status:** accepted, with a known gap. **Decision:** reservations use deterministic ids so retries and timed-out calls are safe; on failure orders releases everything it attempted. **Consequences:** no distributed transaction needed. Failed releases are not retried automatically; they are logged, counted and alerted for manual reconciliation. A production system would add an outbox and a reconciler.

## ADR 5: Shared `common/` library copied into each image
**Status:** accepted. **Decision:** settings, JWT, logging, health, metrics and DB helpers live in `common/` and every Dockerfile copies it (build context is the repo root). **Consequences:** less duplication and consistent behaviour; services are coupled through that library's version, which is acceptable in a monorepo.

## ADR 6: Symmetric JWT (HS256) with a shared secret
**Status:** accepted. **Decision:** one `JWT_SECRET` for issuing and verifying; production mode refuses to start with the dev default. **Consequences:** simple, but every service can mint tokens. Asymmetric keys (auth signs, others verify with a public key) would be better; also no revocation or refresh tokens.

## ADR 7: In-memory rate limiter and circuit breaker in the gateway
**Status:** accepted. **Decision:** token bucket and breaker state live in process. **Consequences:** no extra dependency and deterministic tests with an injected clock; limits apply per replica, not globally.

## ADR 8: Prometheus metrics and rule-based alerts, no Alertmanager yet
**Status:** accepted. **Decision:** every service exposes `/metrics`; alert rules are evaluated by Prometheus. **Consequences:** alerts are visible in the Prometheus UI but not routed anywhere; Grafana has the datasource provisioned but no dashboards shipped yet.
