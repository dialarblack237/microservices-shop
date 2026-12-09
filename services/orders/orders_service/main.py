"""Orders service application factory."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Callable, TypeVar

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from prometheus_client import Counter
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from common.db import check_db, get_db, make_engine, make_session_factory
from common.health import install_health
from common.jsonlog import configure_logging
from common.observability import install_observability
from common.security import ROLE_ADMIN, ROLE_USER, Principal, require_roles

from . import flow
from .catalog_client import CatalogClient, CatalogError, CatalogRejected, ReservedLine
from .config import Settings
from .models import Base, Order, OrderItem
from .schemas import OrderCreate, OrderOut, StatusUpdate

log = logging.getLogger("orders")
T = TypeVar("T")


async def run_db(factory: sessionmaker[Session], fn: Callable[..., T], *args) -> T:
    """Run a synchronous DB unit of work in a worker thread with its own session."""

    def _call() -> T:
        with factory() as session:
            return fn(session, *args)

    return await run_in_threadpool(_call)


def reservation_id(order_id: int, product_id: int) -> str:
    return f"order-{order_id}-{product_id}"


def merge_lines(order: OrderCreate) -> list[tuple[int, int]]:
    """Merge duplicate product lines, keeping first-seen order."""
    merged: dict[int, int] = {}
    for item in order.items:
        merged[item.product_id] = merged.get(item.product_id, 0) + item.quantity
    return list(merged.items())


# ---- synchronous DB units of work -------------------------------------------------------------
def _create_pending(db: Session, user_id: str) -> int:
    order = Order(user_id=user_id, status=flow.PENDING)
    db.add(order)
    db.commit()
    return order.id


def _confirm(db: Session, order_id: int, lines: list[ReservedLine]) -> OrderOut:
    order = db.get(Order, order_id)
    for line in lines:
        order.items.append(OrderItem(product_id=line.product_id, product_name=line.product_name,
                                     unit_price_cents=line.unit_price_cents, quantity=line.quantity,
                                     reservation_id=line.reservation_id))
    order.total_cents = sum(l.unit_price_cents * l.quantity for l in lines)
    order.status = flow.CONFIRMED
    db.commit()
    return OrderOut.model_validate(order)


def _fail(db: Session, order_id: int, reason: str) -> None:
    order = db.get(Order, order_id)
    order.status = flow.FAILED
    order.failure_reason = reason[:500]
    db.commit()


def _visible(db: Session, order_id: int, principal: Principal) -> Order | None:
    """Ownership check: admins see everything, users only their own. Others get None (-> 404)."""
    order = db.get(Order, order_id)
    if order is None or (not principal.is_admin and order.user_id != principal.sub):
        return None
    return order


def _prepare_cancel(db: Session, order_id: int, principal: Principal) -> list[str]:
    order = _visible(db, order_id, principal)
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    if not flow.can_transition(order.status, flow.CANCELLED):
        raise HTTPException(status_code=409, detail=f"Order in status '{order.status}' cannot be cancelled")
    return [i.reservation_id for i in order.items]


def _set_status(db: Session, order_id: int, status: str) -> OrderOut:
    order = db.get(Order, order_id)
    order.status = status
    db.commit()
    return OrderOut.model_validate(order)


def create_app(settings: Settings | None = None, catalog_transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    configure_logging("orders", settings.log_level)
    engine = make_engine(settings.database_url)
    Base.metadata.create_all(engine)
    catalog = CatalogClient(settings.catalog_url, settings.jwt_secret, settings.catalog_timeout, catalog_transport)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        await catalog.aclose()

    app = FastAPI(title="Orders service", version="1.0.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = make_session_factory(engine)
    app.state.jwt_secret = settings.jwt_secret
    app.state.catalog = catalog
    metrics = install_observability(app, "orders")
    install_health(app, "orders", {"database": check_db(engine)})
    factory = app.state.session_factory

    orders_total = Counter("orders_created_total", "Order creation attempts by result", ["result"],
                           registry=metrics.registry)
    compensations = Counter("orders_compensations_total", "Stock release compensations by result", ["result"],
                            registry=metrics.registry)
    customer = require_roles(ROLE_USER, ROLE_ADMIN)

    async def compensate(reservation_ids: list[str]) -> list[str]:
        """Release every reservation we may hold. Returns ids that could not be released."""
        failed: list[str] = []
        for rid in reservation_ids:
            try:
                await catalog.release(rid)
                compensations.labels("released").inc()
            except CatalogError:
                log.error("compensation failed, manual reconciliation needed", extra={"reservation_id": rid})
                compensations.labels("failed").inc()
                failed.append(rid)
        return failed

    async def fail_order(order_id: int, reason: str, attempted: list[str]) -> str:
        unreleased = await compensate(attempted)
        if unreleased:
            reason += f" (stock release failed for: {', '.join(unreleased)})"
        await run_db(factory, _fail, order_id, reason)
        return reason

    @app.post("/orders", response_model=OrderOut, status_code=201)
    async def create_order(body: OrderCreate, principal: Principal = Depends(customer)):
        lines = merge_lines(body)
        order_id = await run_db(factory, _create_pending, principal.sub)
        attempted: list[str] = []
        reserved: list[ReservedLine] = []
        try:
            for product_id, qty in lines:
                rid = reservation_id(order_id, product_id)
                attempted.append(rid)  # recorded first: a timed-out call may still have reserved
                reserved.append(await catalog.reserve(rid, product_id, qty))
            order = await run_db(factory, _confirm, order_id, reserved)
        except CatalogRejected as exc:
            reason = await fail_order(order_id, f"catalog rejected reservation: {exc.detail}", attempted)
            orders_total.labels("rejected").inc()
            code = 404 if exc.status_code == 404 else 409
            return JSONResponse({"detail": exc.detail, "order_id": order_id, "failure_reason": reason}, status_code=code)
        except CatalogError as exc:
            reason = await fail_order(order_id, f"catalog unavailable: {exc}", attempted)
            orders_total.labels("catalog_unavailable").inc()
            return JSONResponse({"detail": "Catalog service unavailable, order not placed", "order_id": order_id,
                                 "failure_reason": reason}, status_code=503)
        except Exception:
            log.exception("unexpected error creating order", extra={"order_id": order_id})
            await fail_order(order_id, "internal error while saving order", attempted)
            orders_total.labels("error").inc()
            raise HTTPException(status_code=500, detail="Internal error, order not placed") from None
        orders_total.labels("confirmed").inc()
        log.info("order confirmed", extra={"order_id": order_id, "total_cents": order.total_cents})
        return order

    @app.get("/orders", response_model=list[OrderOut])
    def list_orders(
        status: str | None = Query(default=None),
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        principal: Principal = Depends(customer),
        db: Session = Depends(get_db),
    ):
        if status is not None and status not in flow.ALL_STATUSES:
            raise HTTPException(status_code=422, detail="Unknown status")
        stmt = select(Order)
        if not principal.is_admin:
            stmt = stmt.where(Order.user_id == principal.sub)
        if status:
            stmt = stmt.where(Order.status == status)
        rows = db.scalars(stmt.order_by(Order.id.desc()).limit(limit).offset(offset))
        return [OrderOut.model_validate(o) for o in rows]

    @app.get("/orders/{order_id}", response_model=OrderOut)
    def get_order(order_id: int, principal: Principal = Depends(customer), db: Session = Depends(get_db)):
        order = _visible(db, order_id, principal)
        if order is None:
            raise HTTPException(status_code=404, detail="Order not found")
        return order

    @app.post("/orders/{order_id}/pay", response_model=OrderOut)
    def pay_order(order_id: int, principal: Principal = Depends(customer), db: Session = Depends(get_db)):
        order = db.get(Order, order_id)
        if order is None or order.user_id != principal.sub:  # only the owner pays
            raise HTTPException(status_code=404, detail="Order not found")
        if not flow.can_transition(order.status, flow.PAID):
            raise HTTPException(status_code=409, detail=f"Order in status '{order.status}' cannot be paid")
        order.status = flow.PAID
        db.commit()
        return order

    async def do_cancel(order_id: int, principal: Principal) -> OrderOut:
        rids = await run_db(factory, _prepare_cancel, order_id, principal)
        try:
            for rid in rids:
                await catalog.release(rid)
        except CatalogError as exc:
            log.error("cancel aborted, stock release failed", extra={"order_id": order_id, "error": str(exc)})
            raise HTTPException(status_code=503, detail="Could not release stock, order not cancelled") from None
        orders_total.labels("cancelled").inc()
        return await run_db(factory, _set_status, order_id, flow.CANCELLED)

    @app.post("/orders/{order_id}/cancel", response_model=OrderOut)
    async def cancel_order(order_id: int, principal: Principal = Depends(customer)):
        return await do_cancel(order_id, principal)

    @app.put("/orders/{order_id}/status", response_model=OrderOut)
    async def update_status(order_id: int, body: StatusUpdate, principal: Principal = Depends(require_roles(ROLE_ADMIN))):
        if body.status == flow.CANCELLED:
            return await do_cancel(order_id, principal)

        def _advance(db: Session) -> OrderOut:
            order = db.get(Order, order_id)
            if order is None:
                raise HTTPException(status_code=404, detail="Order not found")
            if not flow.can_transition(order.status, body.status):
                raise HTTPException(status_code=409, detail=f"Cannot move order from '{order.status}' to '{body.status}'")
            order.status = body.status
            db.commit()
            return OrderOut.model_validate(order)

        return await run_db(factory, _advance)

    return app
