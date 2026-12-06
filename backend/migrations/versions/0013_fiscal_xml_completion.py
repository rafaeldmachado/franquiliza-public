"""Complete fiscal files whose absence Varejonline already confirmed."""

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        UPDATE erp_sync_streams AS stream
        SET status = 'completed_without_xml',
            error = NULL,
            cycle_started_at = NULL,
            cursor = '{}',
            "offset" = 0,
            last_page_hash = NULL,
            last_success_at = COALESCE((
                SELECT max(job.finished_at)
                FROM jobs AS job
                WHERE job.connection_id = stream.connection_id
                  AND job.resource = stream.resource
                  AND job.status = 'failed'
                  AND job.error = stream.error
            ), stream.last_success_at)
        WHERE stream.status = 'failed'
          AND (
              (stream.error = 'invoice_xml_unavailable'
               AND split_part(stream.resource, ':', 1) = 'invoice_xml')
              OR
              (stream.error = 'invoice_cancel_xml_unavailable'
               AND split_part(stream.resource, ':', 1) = 'invoice_cancel_xml')
          )
    """)


def downgrade():
    raise RuntimeError("Restore a verified backup to undo the fiscal XML status update")
