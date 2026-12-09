# Architecture

## Components

```
            +-----------+
 client --> |  gateway  |  :8080 (only published app port)
            +-----+-----+
     /api/auth    |    /api/products     /api/orders
        +---------+----------+-----------------+
        v                    v                 v
     +------+            +---------+       +--------+
     | auth |            | catalog | <---- | orders |  reserve / release (HTTP, internal)
     +--+---+            +----+----+       +---+----+
        v                     v                v
    [auth DB]            [catalog DB]      [orders DB]     (one Postgres server, three databases/roles)

 Prometheus --scrapes /metrics--> gateway, auth, catalog, orders ;  Grafana --> Prometheus
```

All containers share one compose network. Postgres, auth, catalog and orders publish no host ports.

## Request path

1. The gateway assigns or propagates `X-Request-ID`, applies the rate limiter, matches the route, and verifies the JWT unless the route/method is public.
2. The circuit breaker for the target upstream is consulted; if open the gateway answers 503 immediately.
3. The request is proxied with a timeout; the upstream also verifies the JWT itself (shared `JWT_SECRET`, `common/security.py`), so a service is not safe-by-network-position only.
4. Metrics and a JSON log line (with request id) are emitted at each hop.

## Authentication and roles

`auth` issues HS256 JWTs carrying `sub`, `email`, `role` (`user` or `admin`). Passwords use salted PBKDF2. Services authorize with `require_roles(...)`.

## Order creation (saga with compensation)

1. `orders` inserts a `pending` order.
2. For each distinct product line it calls `catalog` `POST /internal/reservations` with a deterministic reservation id (`order id + product id`). Catalog treats a repeated id as an idempotent retry.
3. All reserved: order becomes `confirmed`. Rejected (unknown product or insufficient stock): release every attempted reservation, mark `failed`, return 404/409. Catalog unreachable: same compensation, return 503.
4. Cancelling a `confirmed` or `paid` order releases its reservations.

If a release call itself fails, the order is still marked failed with a note, `orders_compensations_total{result="failed"}` is incremented, and an alert fires. Stock stays held until someone reconciles. This is the known weak point (see decisions, ADR 4).

## Data

Each service owns its schema (created at startup); no service reads another's database. Orders stores snapshots of product name and price at order time so it does not depend on catalog to display history.

## Observability

Common middleware records request count, latency histogram and in-flight gauge labelled by service and route template. The gateway adds breaker, rate-limit and auth-failure metrics; orders adds order and compensation counters. Alert rules live in `monitoring/alert_rules.yml`.

## What is not implemented

Message broker, outbox/retry for compensation, migrations, TLS, Alertmanager, tracing, Grafana dashboard JSON, shared (multi-replica) rate limit/breaker state.
