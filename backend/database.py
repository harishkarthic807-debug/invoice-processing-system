import os
from pathlib import Path

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import declarative_base, sessionmaker


DATABASE_PATH = Path(__file__).resolve().parent / "invoices.db"
SCHEMA_VERSION = 7


def normalize_database_url(database_url: str) -> str:
    if database_url.startswith("postgres://"):
        return database_url.replace("postgres://", "postgresql+psycopg://", 1)
    if database_url.startswith("postgresql://"):
        return database_url.replace("postgresql://", "postgresql+psycopg://", 1)
    return database_url


def create_database_engine(database_url: str):
    database_url = normalize_database_url(database_url)
    engine_options = {"pool_pre_ping": True}
    if database_url.startswith("sqlite"):
        engine_options["connect_args"] = {"check_same_thread": False, "timeout": 30}
    else:
        engine_options.update(
            pool_size=2,
            max_overflow=0,
            pool_timeout=10,
            pool_recycle=300,
            connect_args={"connect_timeout": 10},
        )

    database_engine = create_engine(database_url, **engine_options)
    if database_url.startswith("sqlite"):
        @event.listens_for(database_engine, "connect")
        def enable_sqlite_foreign_keys(connection, _record):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return database_engine


DATABASE_URL = normalize_database_url(
    os.getenv("INVOICE_DATABASE_URL") or f"sqlite:///{DATABASE_PATH}"
)
engine = create_database_engine(DATABASE_URL)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
Base = declarative_base()


def verify_schema(database_engine=engine) -> None:
    """Verify an initialized application database without changing its schema."""
    if database_engine.dialect.name == "sqlite":
        sqlite_path = database_engine.url.database
        if sqlite_path != ":memory:" and (
            not sqlite_path or not Path(sqlite_path).expanduser().is_file()
        ):
            raise RuntimeError(
                "The configured SQLite database file does not exist. Refusing to create it during startup."
            )

    try:
        with database_engine.connect() as connection:
            version = connection.execute(
                text("SELECT MAX(version) FROM schema_migrations")
            ).scalar_one_or_none()
            table_names = set(inspect(connection).get_table_names())
    except SQLAlchemyError as error:
        raise RuntimeError(
            "The database schema is not initialized. Verify the database path and obtain approval before running `python run_migrations.py`."
        ) from error

    if version != SCHEMA_VERSION:
        raise RuntimeError(
            f"Database schema version {version!r} does not match required version {SCHEMA_VERSION}. "
            "Obtain approval before running `python run_migrations.py`."
        )

    required_tables = {
        "invoices",
        "invoice_audit_events",
    }
    missing_tables = required_tables - table_names
    if missing_tables:
        raise RuntimeError(
            "The database is missing required tables: "
            f"{', '.join(sorted(missing_tables))}. Obtain approval before initializing or migrating it."
        )


def get_db():
    """Yield one database session per API request."""
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


MIGRATION_V1_COLUMNS = {
    "idempotency_key": "VARCHAR(128)",
    "submission_message": "VARCHAR(255)",
    "invoice_number_normalized": "VARCHAR(255)",
    "vendor_name_normalized": "VARCHAR(255)",
    "vendor_gstin_normalized": "VARCHAR(32)",
    "submission_in_progress": "BOOLEAN NOT NULL DEFAULT 0",
    "submission_started_at": "DATETIME",
    "duplicate_status": "VARCHAR(32) NOT NULL DEFAULT 'no_duplicate'",
    "duplicate_matches": "JSON NOT NULL DEFAULT '[]'",
    "duplicate_of_invoice_id": "INTEGER REFERENCES invoices(id) ON DELETE SET NULL",
    "duplicate_review_decision": "VARCHAR(32)",
    "duplicate_reviewed_candidate_ids": "JSON NOT NULL DEFAULT '[]'",
    "duplicate_review_reason": "VARCHAR(500)",
    "duplicate_reviewed_at": "DATETIME",
}


def _migration_column_definition(dialect_name: str, definition: str) -> str:
    if dialect_name != "postgresql":
        return definition
    return (
        definition
        .replace("BOOLEAN NOT NULL DEFAULT 0", "BOOLEAN NOT NULL DEFAULT FALSE")
        .replace("DATETIME", "TIMESTAMP WITH TIME ZONE")
    )


def migrate_schema(database_engine=engine):
    """Apply the versioned, idempotent history/audit migrations."""
    from invoice_duplicate_detection import normalize_invoice_number_compact, normalized_identity_fields

    dialect_name = database_engine.dialect.name
    with database_engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "version INTEGER PRIMARY KEY, name VARCHAR(120) NOT NULL, "
            f"applied_at {_migration_column_definition(dialect_name, 'DATETIME')} NOT NULL)"
        )
        applied_versions = {
            row[0] for row in connection.execute(text("SELECT version FROM schema_migrations"))
        }

        if 1 not in applied_versions:
            columns = {column["name"] for column in inspect(connection).get_columns("invoices")}
            for name, definition in MIGRATION_V1_COLUMNS.items():
                if name not in columns:
                    connection.exec_driver_sql(
                        "ALTER TABLE invoices ADD COLUMN "
                        f"{name} {_migration_column_definition(dialect_name, definition)}"
                    )

            connection.exec_driver_sql(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_invoices_idempotency_key "
                "ON invoices (idempotency_key)"
            )
            connection.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_invoices_normalized_number_vendor_gstin "
                "ON invoices (invoice_number_normalized, vendor_gstin_normalized)"
            )
            connection.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_invoices_normalized_number_vendor_name "
                "ON invoices (invoice_number_normalized, vendor_name_normalized)"
            )
            connection.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_invoices_duplicate_status "
                "ON invoices (duplicate_status)"
            )
            rows = connection.execute(text(
                "SELECT id, invoice_number, vendor_name, vendor_gstin FROM invoices"
            )).mappings().all()
            for row in rows:
                normalized = normalized_identity_fields(dict(row))
                connection.execute(
                    text(
                        "UPDATE invoices SET invoice_number_normalized = :invoice_number_normalized, "
                        "vendor_name_normalized = :vendor_name_normalized, "
                        "vendor_gstin_normalized = :vendor_gstin_normalized WHERE id = :id"
                    ),
                    {
                        "invoice_number_normalized": normalized["invoice_number_normalized"],
                        "vendor_name_normalized": normalized["vendor_name_normalized"],
                        "vendor_gstin_normalized": normalized["vendor_gstin_normalized"],
                        "id": row["id"],
                    },
                )
            connection.execute(text(
                "INSERT INTO schema_migrations (version, name, applied_at) "
                "VALUES (1, 'invoice-audit-and-duplicate-detection', CURRENT_TIMESTAMP)"
            ))

        if 2 not in applied_versions:
            columns = {column["name"] for column in inspect(connection).get_columns("invoices")}
            if "invoice_number_compact" not in columns:
                connection.exec_driver_sql(
                    "ALTER TABLE invoices ADD COLUMN invoice_number_compact VARCHAR(255)"
                )
            connection.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_invoices_invoice_number_compact "
                "ON invoices (invoice_number_compact)"
            )
            rows = connection.execute(
                text("SELECT id, invoice_number FROM invoices")
            ).mappings().all()
            for row in rows:
                connection.execute(
                    text("UPDATE invoices SET invoice_number_compact = :value WHERE id = :id"),
                    {"value": normalize_invoice_number_compact(row["invoice_number"]), "id": row["id"]},
                )
            connection.execute(text(
                "INSERT INTO schema_migrations (version, name, applied_at) "
                "VALUES (2, 'compact-invoice-number-index', CURRENT_TIMESTAMP)"
            ))

        if 3 not in applied_versions:
            columns = {column["name"] for column in inspect(connection).get_columns("invoices")}
            if "archived_at" not in columns:
                connection.exec_driver_sql(
                    "ALTER TABLE invoices ADD COLUMN archived_at "
                    f"{_migration_column_definition(dialect_name, 'DATETIME')}"
                )
            connection.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_invoices_archived_at ON invoices (archived_at)"
            )
            connection.execute(text(
                "INSERT INTO schema_migrations (version, name, applied_at) "
                "VALUES (3, 'invoice-soft-archive', CURRENT_TIMESTAMP)"
            ))

        if 4 not in applied_versions:
            columns = {column["name"] for column in inspect(connection).get_columns("invoices")}
            additions = {
                "taxable_amount": "NUMERIC(14, 2)",
                "discount": "NUMERIC(14, 2)",
                "additional_charges": "NUMERIC(14, 2)",
                "freight": "NUMERIC(14, 2)",
                "tax_rate": "NUMERIC(7, 3)",
                "line_items": "JSON NOT NULL DEFAULT '[]'",
                "financial_integrity": "JSON NOT NULL DEFAULT '{}'",
            }
            for name, definition in additions.items():
                if name not in columns:
                    connection.exec_driver_sql(f"ALTER TABLE invoices ADD COLUMN {name} {definition}")
            connection.execute(text(
                "INSERT INTO schema_migrations (version, name, applied_at) "
                "VALUES (4, 'invoice-financial-integrity', CURRENT_TIMESTAMP)"
            ))

        if 5 not in applied_versions:
            columns = {column["name"] for column in inspect(connection).get_columns("invoices")}
            if "tax_rate_type" not in columns:
                connection.exec_driver_sql("ALTER TABLE invoices ADD COLUMN tax_rate_type VARCHAR(16)")
            connection.execute(text(
                "INSERT INTO schema_migrations (version, name, applied_at) "
                "VALUES (5, 'gst-tax-rate-semantics', CURRENT_TIMESTAMP)"
            ))

        if 6 not in applied_versions:
            columns = {column["name"] for column in inspect(connection).get_columns("invoices")}
            additions = {
                "document_storage_backend": "VARCHAR(16)",
                "document_storage_key": "VARCHAR(512)",
                "document_content_type": "VARCHAR(80)",
                "document_size_bytes": "INTEGER",
            }
            for name, definition in additions.items():
                if name not in columns:
                    connection.exec_driver_sql(
                        f"ALTER TABLE invoices ADD COLUMN {name} {definition}"
                    )
            connection.exec_driver_sql(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_invoices_document_storage_key "
                "ON invoices (document_storage_key)"
            )
            connection.execute(text(
                "INSERT INTO schema_migrations (version, name, applied_at) "
                "VALUES (6, 'persistent-invoice-documents', CURRENT_TIMESTAMP)"
            ))

        if 7 not in applied_versions:
            connection.execute(text(
                "INSERT INTO schema_migrations (version, name, applied_at) "
                "VALUES (7, 'schema-version-7-compatibility', CURRENT_TIMESTAMP)"
            ))


def init_db(database_engine=engine):
    # Import models before create_all so their tables and indexes are registered.
    import models  # noqa: F401

    Base.metadata.create_all(bind=database_engine)
    migrate_schema(database_engine)
