
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.database import Base, get_database_url
from app import models  # Register all SQLAlchemy models


config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline():
    context.configure(
        url=get_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    supplied_connection = config.attributes.get("connection")
    if supplied_connection is not None:
        context.configure(
            connection=supplied_connection,
            target_metadata=target_metadata,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()
        return

    configuration = config.get_section(
        config.config_ini_section,
        {},
    )

    configuration["sqlalchemy.url"] = get_database_url()

    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        is_sqlite = connection.dialect.name == "sqlite"

        # SQLite requires foreign-key enforcement to be disabled
        # before Alembic rebuilds tables with batch operations.
        raw_connection = connection.connection.driver_connection

        if is_sqlite:
            raw_connection.execute("PRAGMA foreign_keys=OFF")

        try:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                compare_type=True,
            )

            with context.begin_transaction():
                context.run_migrations()

            if is_sqlite:
                raw_connection.execute("PRAGMA foreign_keys=ON")

                violations = raw_connection.execute(
                    "PRAGMA foreign_key_check"
                ).fetchall()

                if violations:
                    raise RuntimeError(
                        "Migration completed with foreign-key violations: "
                        f"{violations}"
                    )

        finally:
            if is_sqlite:
                raw_connection.execute("PRAGMA foreign_keys=ON")

    connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
