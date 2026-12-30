"""
database.py — Database Engine and Session Management

Configures the SQLAlchemy engine and session factory used throughout the
application. Provides the get_db() dependency for FastAPI route injection
and the init_db() function called at application startup.

Connection:
    Reads connection parameters from environment variables set in
    docker-compose.yml. Supports either a full DATABASE_URL string or
    individual DB_USER / DB_PASSWORD / DB_HOST / DB_NAME variables.

Session lifecycle:
    Each HTTP request receives a new SQLAlchemy Session via get_db().
    The session is yielded to the route handler and automatically closed
    in the finally block, whether the request succeeds or raises an error.
"""
# C&R Vault — Self-Hosted Firearms Inventory System
# Copyright 2026 dincognito5
# Licensed under the PolyForm Noncommercial License 1.0.0 — see LICENSE
# https://polyformproject.org/licenses/noncommercial/1.0.0


import os
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.models import Base
from dotenv import load_dotenv

load_dotenv()

# Build the connection URL from environment variables.
# docker-compose.yml injects DB_USER, DB_PASSWORD, DB_HOST, and DB_NAME.
# A full DATABASE_URL takes precedence if present (useful for external DBs).
DATABASE_URL = os.getenv("DATABASE_URL") or (
    "postgresql://{user}:{password}@{host}/{name}".format(
        user=os.getenv("DB_USER", "crvault"),
        password=os.getenv("DB_PASSWORD", "changeme_db_password"),
        host=os.getenv("DB_HOST", "localhost"),
        name=os.getenv("DB_NAME", "crvault"),
    )
)

# pool_pre_ping=True causes SQLAlchemy to test each connection before use,
# automatically reconnecting if the database restarted or the connection
# was dropped by the server (e.g., after a backup restore).
engine = create_engine(DATABASE_URL, pool_pre_ping=True)

# Session factory — autocommit and autoflush are disabled so that
# all writes are explicit and grouped into transactions.
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def get_db():
    """FastAPI dependency that yields a database session per request.

    Opens a new SQLAlchemy Session at the start of each request and
    ensures it is closed when the request completes, even on error.

    Yields:
        Session: An active SQLAlchemy database session.
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def add_missing_columns(bind=None):
    """Add any model columns that are missing from existing database tables.

    create_all() creates missing tables but never alters existing ones, so a
    release that adds a column to an existing table would otherwise fail on
    the first query against that table. This compares each model's columns
    with the live table and issues ALTER TABLE ... ADD COLUMN for any that
    are missing.

    Strictly additive and conservative:
      - never drops, renames, or changes the type of an existing column
      - added columns are always nullable (existing rows get NULL), even if
        the model declares NOT NULL, so the ALTER cannot fail on a table that
        already has rows
      - foreign-key constraints and indexes on added columns are not created
        here; a release that needs them still ships a SQL migration

    Returns the list of "table.column" names that were added.
    """
    from sqlalchemy import inspect, text

    bind = bind or engine
    added = []
    inspector = inspect(bind)
    existing_tables = set(inspector.get_table_names())
    dialect = bind.dialect
    preparer = dialect.identifier_preparer
    if_not_exists = "IF NOT EXISTS " if dialect.name == "postgresql" else ""

    with bind.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if table.name not in existing_tables:
                continue  # create_all() handles whole new tables
            present = {c["name"] for c in inspector.get_columns(table.name)}
            for col in table.columns:
                if col.name in present:
                    continue
                col_type = col.type.compile(dialect=dialect)
                stmt = (f"ALTER TABLE {preparer.quote(table.name)} "
                        f"ADD COLUMN {if_not_exists}{preparer.quote(col.name)} {col_type}")
                conn.execute(text(stmt))
                added.append(f"{table.name}.{col.name}")
                note = ""
                if not col.nullable:
                    note += " (model is NOT NULL; added as nullable)"
                if col.foreign_keys or col.index:
                    note += " (FK/index not created automatically)"
                print(f"[crvault] schema: added column {table.name}.{col.name} "
                      f"{col_type}{note}", flush=True)
    return added


def init_db():
    """Bring the database schema up to date with models.py.

    Called once at application startup:
      1. create_all() creates any tables that do not exist yet.
      2. add_missing_columns() adds any columns that newer code expects on
         tables that already exist.
      3. save_missing_details() copies the details of linked dealers and
         individuals onto entries that have no copy yet (before 1.13.0).

    Also called after a restore. Safe to repeat: existing values are never
    changed or removed. If step 2 or 3 fails, the error is logged and startup
    continues so the underlying problem is reported clearly.
    """
    Base.metadata.create_all(bind=engine)
    try:
        add_missing_columns()
    except Exception as exc:  # never let the schema check itself mask errors
        print(f"[crvault] schema: automatic column update failed: {exc}", flush=True)
    from app.parties import save_missing_details
    try:
        with SessionLocal() as db:
            count = save_missing_details(db)
        if count:
            print(f"[crvault] saved dealer/individual details with {count} existing entries", flush=True)
    except Exception as exc:
        print(f"[crvault] saving dealer/individual details failed: {exc}", flush=True)
