"""Index quarantined ERP source records and enable statement statistics."""

from alembic import op
from sqlalchemy import text

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade():
    # Every analytics snapshot counts mapping errors. Without this index, the
    # count read the whole source table (2.3 GB in production) twice per build.
    # Concurrent creation lets the live ERP worker keep writing source records.
    with op.get_context().autocommit_block():
        usable = op.get_bind().scalar(
            text("""
            SELECT indisvalid FROM pg_index
            WHERE indexrelid = to_regclass('public.ix_erp_source_records_mapping_error')
        """)
        )
        if usable is False:
            op.execute(
                "DROP INDEX CONCURRENTLY public.ix_erp_source_records_mapping_error"
            )
        op.execute("""
            CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_erp_source_records_mapping_error
            ON erp_source_records (connection_id, resource)
            WHERE mapping_error IS NOT NULL
        """)
    # Statistics need shared_preload_libraries (infra/deploy/compose.yml); the
    # extension only adds the pg_stat_statements view.
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_stat_statements")


def downgrade():
    op.execute("DROP EXTENSION IF EXISTS pg_stat_statements")
    with op.get_context().autocommit_block():
        op.execute(
            "DROP INDEX CONCURRENTLY IF EXISTS public.ix_erp_source_records_mapping_error"
        )
