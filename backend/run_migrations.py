import os
from urllib.parse import urlsplit

from database import DATABASE_URL, SCHEMA_VERSION, create_database_engine, init_db


def main() -> None:
    migration_url = os.getenv("INVOICE_MIGRATION_DATABASE_URL") or DATABASE_URL
    parsed_url = urlsplit(migration_url)
    if (
        parsed_url.scheme.startswith("postgres")
        and "-pooler." in (parsed_url.hostname or "")
    ):
        raise SystemExit(
            "Set INVOICE_MIGRATION_DATABASE_URL to Neon’s direct connection URL for schema changes."
        )

    migration_engine = create_database_engine(migration_url)
    try:
        init_db(migration_engine)
    finally:
        migration_engine.dispose()

    print(f"Database schema is ready at version {SCHEMA_VERSION}.")


if __name__ == "__main__":
    main()
