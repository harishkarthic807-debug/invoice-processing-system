import os
from pathlib import Path

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker


DATABASE_PATH = Path(__file__).resolve().parent / "invoices.db"
DATABASE_URL = os.getenv("INVOICE_DATABASE_URL", f"sqlite:///{DATABASE_PATH}")
SCHEMA_VERSION = 3

engine_options = {"pool_pre_ping": True}
if DATABASE_URL.startswith("sqlite"):
    engine_options["connect_args"] = {"check_same_thread": False, "timeout": 30}

engine = create_engine(DATABASE_URL, **engine_options)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
Base = declarative_base()

if DATABASE_URL.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def enable_sqlite_foreign_keys(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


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


def migrate_schema(database_engine=engine):
    """Apply the versioned, idempotent SQLite history/audit migration."""
    from invoice_duplicate_detection import normalize_invoice_number_compact, normalized_identity_fields

    with database_engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "version INTEGER PRIMARY KEY, name VARCHAR(120) NOT NULL, "
            "applied_at DATETIME NOT NULL)"
        )
        applied_versions = {
            row[0] for row in connection.execute(text("SELECT version FROM schema_migrations"))
        }

        if 1 not in applied_versions:
            columns = {column["name"] for column in inspect(connection).get_columns("invoices")}
            for name, definition in MIGRATION_V1_COLUMNS.items():
                if name not in columns:
                    connection.exec_driver_sql(
                        f"ALTER TABLE invoices ADD COLUMN {name} {definition}"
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
                    "ALTER TABLE invoices ADD COLUMN archived_at DATETIME"
                )
            connection.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_invoices_archived_at ON invoices (archived_at)"
            )
            connection.execute(text(
                "INSERT INTO schema_migrations (version, name, applied_at) "
                "VALUES (3, 'invoice-soft-archive', CURRENT_TIMESTAMP)"
            ))


def init_db(database_engine=engine):
    # Import models before create_all so their tables and indexes are registered.
    import models  # noqa: F401

    Base.metadata.create_all(bind=database_engine)
    migrate_schema(database_engine)
