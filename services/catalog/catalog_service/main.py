"""Catalog service application factory."""
from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException, Query, Response
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from common.db import check_db, get_db, make_engine, make_session_factory
from common.health import install_health
from common.jsonlog import configure_logging
from common.observability import install_observability
from common.security import ROLE_ADMIN, ROLE_SERVICE, Principal, require_roles

from .config import Settings
from .models import Base, Product, Reservation
from .schemas import (ProductCreate, ProductOut, ProductPage, ProductUpdate, ReservationOut, ReserveRequest)

DEMO_PRODUCTS = [
    ("MUG-001", "Ceramic Mug", "350ml ceramic mug", 1200, 50),
    ("TSH-002", "Logo T-Shirt", "100% cotton", 2500, 30),
    ("STK-003", "Sticker Pack", "10 vinyl stickers", 500, 200),
]


def seed_demo(app: FastAPI) -> None:
    with app.state.session_factory() as db:
        if db.scalar(select(func.count()).select_from(Product)) == 0:
            for sku, name, desc, price, stock in DEMO_PRODUCTS:
                db.add(Product(sku=sku, name=name, description=desc, price_cents=price, stock=stock))
            db.commit()


def _reservation_out(res: Reservation, product: Product) -> ReservationOut:
    return ReservationOut(reservation_id=res.id, product_id=product.id, product_name=product.name,
                          unit_price_cents=product.price_cents, quantity=res.quantity, status=res.status)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    configure_logging("catalog", settings.log_level)
    app = FastAPI(title="Catalog service", version="1.0.0")
    engine = make_engine(settings.database_url)
    Base.metadata.create_all(engine)
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = make_session_factory(engine)
    app.state.jwt_secret = settings.jwt_secret
    install_observability(app, "catalog")
    install_health(app, "catalog", {"database": check_db(engine)})
    if settings.seed_demo_data:
        seed_demo(app)

    admin_only = require_roles(ROLE_ADMIN)
    internal_only = require_roles(ROLE_SERVICE, ROLE_ADMIN)

    # ---------------------------------------------------------------- products (public read)
    @app.get("/products", response_model=ProductPage)
    def list_products(
        q: str | None = Query(default=None, max_length=100),
        in_stock: bool = False,
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        db: Session = Depends(get_db),
    ):
        stmt = select(Product)
        if q:
            like = f"%{q.lower()}%"
            stmt = stmt.where(func.lower(Product.name).like(like) | func.lower(Product.sku).like(like))
        if in_stock:
            stmt = stmt.where(Product.stock > 0)
        total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        items = list(db.scalars(stmt.order_by(Product.id).limit(limit).offset(offset)))
        return ProductPage(items=items, total=total, limit=limit, offset=offset)

    @app.get("/products/{product_id}", response_model=ProductOut)
    def get_product(product_id: int, db: Session = Depends(get_db)):
        product = db.get(Product, product_id)
        if product is None:
            raise HTTPException(status_code=404, detail="Product not found")
        return product

    # ---------------------------------------------------------------- products (admin writes)
    @app.post("/products", response_model=ProductOut, status_code=201)
    def create_product(body: ProductCreate, _: Principal = Depends(admin_only), db: Session = Depends(get_db)):
        product = Product(**body.model_dump())
        db.add(product)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(status_code=409, detail="SKU already exists") from None
        return product

    @app.patch("/products/{product_id}", response_model=ProductOut)
    def patch_product(product_id: int, body: ProductUpdate, _: Principal = Depends(admin_only),
                      db: Session = Depends(get_db)):
        product = db.get(Product, product_id)
        if product is None:
            raise HTTPException(status_code=404, detail="Product not found")
        for key, value in body.model_dump(exclude_unset=True).items():
            if value is None:
                raise HTTPException(status_code=422, detail=f"{key} may not be null")
            setattr(product, key, value)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(status_code=409, detail="SKU already exists") from None
        return product

    @app.put("/products/{product_id}", response_model=ProductOut)
    def replace_product(product_id: int, body: ProductCreate, _: Principal = Depends(admin_only),
                        db: Session = Depends(get_db)):
        product = db.get(Product, product_id)
        if product is None:
            raise HTTPException(status_code=404, detail="Product not found")
        for key, value in body.model_dump().items():
            setattr(product, key, value)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(status_code=409, detail="SKU already exists") from None
        return product

    @app.delete("/products/{product_id}", status_code=204)
    def delete_product(product_id: int, _: Principal = Depends(admin_only), db: Session = Depends(get_db)):
        product = db.get(Product, product_id)
        if product is None:
            raise HTTPException(status_code=404, detail="Product not found")
        held = db.scalar(select(func.count()).select_from(Reservation).where(Reservation.product_id == product_id))
        if held:
            raise HTTPException(status_code=409, detail="Product has reservations and cannot be deleted")
        db.delete(product)
        db.commit()
        return Response(status_code=204)

    # ---------------------------------------------------------------- internal stock API (service role)
    @app.post("/internal/reservations", response_model=ReservationOut)
    def reserve(body: ReserveRequest, _: Principal = Depends(internal_only), db: Session = Depends(get_db)):
        existing = db.get(Reservation, body.reservation_id)
        if existing is not None:  # idempotent retry
            if existing.status != "reserved" or existing.product_id != body.product_id \
                    or existing.quantity != body.quantity:
                raise HTTPException(status_code=409, detail="Reservation id already used with different state")
            return _reservation_out(existing, db.get(Product, existing.product_id))
        product = db.get(Product, body.product_id)
        if product is None:
            raise HTTPException(status_code=404, detail=f"Product {body.product_id} not found")
        # atomic conditional decrement: never oversell under concurrency
        result = db.execute(
            update(Product).where(Product.id == body.product_id, Product.stock >= body.quantity)
            .values(stock=Product.stock - body.quantity)
        )
        if result.rowcount != 1:
            db.rollback()
            raise HTTPException(status_code=409, detail=f"Insufficient stock for product {body.product_id}")
        res = Reservation(id=body.reservation_id, product_id=body.product_id, quantity=body.quantity)
        db.add(res)
        db.commit()
        db.refresh(product)
        return _reservation_out(res, product)

    @app.post("/internal/reservations/{reservation_id}/release", response_model=ReservationOut)
    def release(reservation_id: str, _: Principal = Depends(internal_only), db: Session = Depends(get_db)):
        res = db.get(Reservation, reservation_id)
        if res is None:
            raise HTTPException(status_code=404, detail="Reservation not found")
        product = db.get(Product, res.product_id)
        if res.status == "reserved":
            db.execute(update(Product).where(Product.id == res.product_id).values(stock=Product.stock + res.quantity))
            res.status = "released"
            db.commit()
            db.refresh(product)
        return _reservation_out(res, product)

    return app
