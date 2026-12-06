from alembic import context
from app.db import Base, engine

with engine.connect() as connection:
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        # Serialize concurrent deploy/migrate containers.
        connection.exec_driver_sql("SELECT pg_advisory_xact_lock(824732)")
        context.run_migrations()
