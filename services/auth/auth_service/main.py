"""Auth service application factory."""
from __future__ import annotations

import logging

from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from common.db import check_db, get_db, make_engine, make_session_factory
from common.health import install_health
from common.jsonlog import configure_logging
from common.observability import install_observability
from common.security import ROLE_ADMIN, ROLE_USER, Principal, create_token, get_principal, require_roles

from .config import Settings
from .models import Base, User
from .passwords import hash_password, verify_password
from .schemas import Credentials, LoginRequest, RoleUpdate, TokenOut, UserOut

log = logging.getLogger("auth")


def seed_admin(app: FastAPI) -> None:
    settings: Settings = app.state.settings
    if not (settings.admin_email and settings.admin_password):
        return
    email = settings.admin_email.strip().lower()
    with app.state.session_factory() as db:
        if db.scalar(select(User).where(User.email == email)) is None:
            db.add(User(email=email, role=ROLE_ADMIN,
                        password_hash=hash_password(settings.admin_password, settings.password_iterations)))
            db.commit()
            log.info("seeded admin user", extra={"email": email})


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    configure_logging("auth", settings.log_level)
    app = FastAPI(title="Auth service", version="1.0.0")
    engine = make_engine(settings.database_url)
    Base.metadata.create_all(engine)
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = make_session_factory(engine)
    app.state.jwt_secret = settings.jwt_secret
    install_observability(app, "auth")
    install_health(app, "auth", {"database": check_db(engine)})
    seed_admin(app)

    def issue_token(user: User) -> TokenOut:
        token = create_token(settings.jwt_secret, str(user.id), user.email, user.role, settings.token_ttl_seconds)
        return TokenOut(access_token=token, expires_in=settings.token_ttl_seconds)

    @app.post("/register", response_model=UserOut, status_code=201)
    def register(body: Credentials, db: Session = Depends(get_db)):
        if db.scalar(select(User).where(User.email == body.email)):
            raise HTTPException(status_code=409, detail="Email already registered")
        user = User(email=body.email, role=ROLE_USER,
                    password_hash=hash_password(body.password, settings.password_iterations))
        db.add(user)
        try:
            db.commit()
        except IntegrityError:  # concurrent registration of the same email
            db.rollback()
            raise HTTPException(status_code=409, detail="Email already registered") from None
        return user

    @app.post("/login", response_model=TokenOut)
    def login(body: LoginRequest, db: Session = Depends(get_db)):
        user = db.scalar(select(User).where(User.email == body.email))
        # verify against a dummy hash for unknown users to keep timing similar
        stored = user.password_hash if user else hash_password("x", 1000)
        valid = verify_password(body.password, stored)
        if not (user and valid and user.is_active):
            raise HTTPException(status_code=401, detail="Invalid email or password")
        return issue_token(user)

    @app.get("/me", response_model=UserOut)
    def me(principal: Principal = Depends(get_principal), db: Session = Depends(get_db)):
        user = db.get(User, int(principal.sub)) if principal.sub.isdigit() else None
        if user is None or not user.is_active:
            raise HTTPException(status_code=401, detail="User no longer exists")
        return user

    @app.get("/users", response_model=list[UserOut])
    def list_users(_: Principal = Depends(require_roles(ROLE_ADMIN)), db: Session = Depends(get_db)):
        return list(db.scalars(select(User).order_by(User.id)))

    @app.put("/users/{user_id}/role", response_model=UserOut)
    def set_role(user_id: int, body: RoleUpdate, _: Principal = Depends(require_roles(ROLE_ADMIN)),
                 db: Session = Depends(get_db)):
        user = db.get(User, user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="User not found")
        user.role = body.role
        db.commit()
        return user

    return app
