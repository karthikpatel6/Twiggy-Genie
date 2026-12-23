"""Database setup shared by the API and seed command."""
import os

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker


class Base(DeclarativeBase):
    pass


def database_url() -> str:
    # Local development works out of the box; deployed environments should set Neon.
    return os.getenv("DATABASE_URL", "sqlite:///./twiggy.db")


def make_engine(url: str | None = None):
    return create_engine(url or database_url(), pool_pre_ping=True)


def make_session_factory(engine):
    return sessionmaker(bind=engine, expire_on_commit=False)


def get_session():
    """Request-scoped DB session; app overrides this in tests and deployments."""
    from .app import SessionLocal

    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
