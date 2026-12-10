"""Shared declarative Base + portable type shims.

Existing models were written with PostgreSQL-specific ``UUID``/``JSONB``.
To keep local development on SQLite working (0 so'm requirement) while
staying compatible with PostgreSQL in production, we alias them to the
portable SQLAlchemy types here. ``UUID(as_uuid=True)`` (PG dialect style)
is accepted and mapped to ``Uuid(native_uuid=...)``.
"""
from sqlalchemy import JSON, Uuid

from app.core.database import Base


class UUID(Uuid):
    """Portable UUID type accepting the PostgreSQL-dialect ``as_uuid`` kwarg."""

    def __init__(self, as_uuid: bool = True, native_uuid: bool = True, **kwargs):
        super().__init__(native_uuid=as_uuid if as_uuid is not None else native_uuid, **kwargs)


# JSONB -> portable JSON (works on SQLite and PostgreSQL)
JSONB = JSON

__all__ = ["Base", "UUID", "JSONB"]
