import os
from pathlib import Path

from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import declarative_base, sessionmaker


DATABASE_PATH = Path(__file__).resolve().parent / "invoices.db"
DATABASE_URL = os.getenv("INVOICE_DATABASE_URL", f"sqlite:///{DATABASE_PATH}")

engine_options = {"pool_pre_ping": True}
if DATABASE_URL.startswith("sqlite"):
    engine_options["connect_args"] = {"check_same_thread": False}

engine = create_engine(DATABASE_URL, **engine_options)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
Base = declarative_base()


def get_db():
    """Yield one database session per API request."""
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def migrate_legacy_columns(database_engine=engine):
    """Add fields introduced after the first invoice-history schema version."""
    inspector = inspect(database_engine)
    columns = {column["name"] for column in inspector.get_columns("invoices")}
    missing_columns = {
        "idempotency_key": "VARCHAR(128)",
        "submission_message": "VARCHAR(255)",
    }

    with database_engine.begin() as connection:
        for name, sql_type in missing_columns.items():
            if name not in columns:
                connection.exec_driver_sql(
                    f"ALTER TABLE invoices ADD COLUMN {name} {sql_type}"
                )

    inspector = inspect(database_engine)
    unique_constraints = inspector.get_unique_constraints("invoices")
    indexes = inspector.get_indexes("invoices")
    idempotency_is_unique = any(
        constraint.get("column_names") == ["idempotency_key"]
        for constraint in unique_constraints
    ) or any(
        index.get("unique") and index.get("column_names") == ["idempotency_key"]
        for index in indexes
    )
    if not idempotency_is_unique:
        with database_engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_invoices_idempotency_key "
                "ON invoices (idempotency_key)"
            )


def init_db(database_engine=engine):
    # Import the model before create_all so its table is registered with Base.
    import models  # noqa: F401

    Base.metadata.create_all(bind=database_engine)
    migrate_legacy_columns(database_engine)
