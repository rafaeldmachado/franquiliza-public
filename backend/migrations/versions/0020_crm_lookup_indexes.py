"""Index CRM contact, ownership and message lookups."""

from alembic import op
from sqlalchemy import text

from app.crm_directory import (
    NORMALIZED_PHONES,
    PHONE_INDEX,
    PHONE_OWNERS,
    REVOKE_PHONE_LOOKUP,
)
from app.integrations.datasets import DATASET_ROUTES_VIEW

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None

INDEXES = (
    ("ix_crm_erp_party_phones", PHONE_INDEX.format(concurrently="CONCURRENTLY")),
    (
        "ix_crm_mapped_party_key",
        """CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_crm_mapped_party_key
        ON erp_source_records (connection_id,external_id) INCLUDE (id)
        WHERE resource='parties' AND mapping_error IS NULL""",
    ),
    (
        "ix_crm_mapped_sales_orders",
        """CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_crm_mapped_sales_orders
        ON erp_source_records (tenant_id,store_id,connection_id,id)
        WHERE resource='sales_orders' AND mapping_error IS NULL""",
    ),
    (
        "ix_crm_inbox_page",
        """CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_crm_inbox_page
        ON crm_conversations (tenant_id,store_id,last_at DESC,id)""",
    ),
    (
        "ix_crm_conversation_phone",
        """CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_crm_conversation_phone
        ON crm_conversations (channel_id,phone)""",
    ),
    (
        "ix_crm_meta_attempt_month",
        """CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_crm_meta_attempt_month
        ON crm_messages (tenant_id,created_at) WHERE direction='outbound' AND details->>'provider'='meta'""",
    ),
    (
        "ix_crm_meta_usage_month",
        """CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_crm_meta_usage_month
        ON crm_messages (tenant_id,(details['usage']->>'period'))
        WHERE direction='outbound' AND details['usage']->>'period' IS NOT NULL""",
    ),
    (
        "ix_crm_meta_confirmation_month",
        """CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_crm_meta_confirmation_month
        ON crm_messages (tenant_id,(details['usage']->>'confirmation_period_utc'))
        WHERE direction='outbound' AND details['usage']->>'confirmation_period_utc' IS NOT NULL""",
    ),
    (
        "ix_crm_opt_out_phone",
        """CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_crm_opt_out_phone
        ON crm_messages (tenant_id,dedupe_key) WHERE direction='inbound' AND intent='opt_out'""",
    ),
    (
        "ix_crm_contact_customer",
        """CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_crm_contact_customer
        ON crm_messages (tenant_id,store_id,customer_id,created_at) WHERE customer_id IS NOT NULL""",
    ),
    (
        "ix_crm_completion_window",
        """CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_crm_completion_window
        ON events (tenant_id,store_id,created_at,subject) WHERE kind='crm.action_completed'""",
    ),
    (
        "ix_crm_open_inbound",
        """CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_crm_open_inbound
        ON crm_conversations (tenant_id,store_id,assignee,last_inbound,id)
        WHERE customer_id IS NULL AND last_inbound IS NOT NULL
          AND (last_reply IS NULL OR last_inbound>last_reply)""",
    ),
)


def upgrade():
    op.execute(DATASET_ROUTES_VIEW)
    op.execute(NORMALIZED_PHONES)
    op.execute(PHONE_OWNERS)
    op.execute(REVOKE_PHONE_LOOKUP)
    # Tenant, store, connection and document type are correlated. Independent
    # estimates otherwise make the planner rescan a store's sales per candidate.
    op.execute("""CREATE STATISTICS IF NOT EXISTS crm_document_scope (dependencies,mcv)
        ON tenant_id,store_id,connection_id,kind FROM erp_documents""")
    op.execute("""CREATE STATISTICS IF NOT EXISTS crm_record_scope (dependencies,mcv)
        ON tenant_id,store_id,connection_id,resource FROM erp_source_records""")
    op.execute("ANALYZE erp_documents")
    op.execute("ANALYZE erp_source_records")
    # Concurrent builds let the ERP worker and the inbox keep writing.
    with op.get_context().autocommit_block():
        for name, statement in INDEXES:
            usable = op.get_bind().scalar(
                text(
                    "SELECT indisvalid FROM pg_index WHERE indexrelid=to_regclass(:name)"
                ),
                {"name": f"public.{name}"},
            )
            if usable is False:
                op.execute(f"DROP INDEX CONCURRENTLY public.{name}")
            op.execute(statement)


def downgrade():
    with op.get_context().autocommit_block():
        for name, _ in INDEXES:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS public.{name}")
    op.execute("DROP FUNCTION public.crm_phone_owners(text,text[])")
    op.execute("DROP FUNCTION public.crm_party_phones(jsonb)")
    op.execute("DROP STATISTICS IF EXISTS crm_document_scope, crm_record_scope")
