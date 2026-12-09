"""SQLAlchemy 2 engine/session helpers; works with SQLite and PostgreSQL URLs."""
from __future__ import annotations

from typing import Iterator

from fastapi import Request
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool


def make_engine(url: str) -> Engine:
    parsed = make_url(url)
    if parsed.get_backend_name() == "sqlite":
        kwargs: dict = {"connect_args": {"check_same_thread": False}}
        if parsed.database in (None, "", ":memory:"):
            kwargs["poolclass"] = StaticPool  # one shared connection so the in-memory DB survives
        return create_engine(url, **kwargs)
    return create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5)


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db(request: Request) -> Iterator[Session]:
    """FastAPI dependency: one session per request from app.state.session_factory."""
    session = request.app.state.session_factory()
    try:
        yield session
    finally:
        session.close()


def check_db(engine: Engine):
    def _check() -> None:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))

    return _check
