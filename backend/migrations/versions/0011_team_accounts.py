"""Track optional store membership links to an ERP user."""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE memberships
        ADD COLUMN erp_user_key VARCHAR,
        ADD COLUMN active BOOLEAN NOT NULL DEFAULT true,
        ADD CONSTRAINT uq_membership_erp_user UNIQUE (tenant_id, store_id, erp_user_key),
        ADD CONSTRAINT ck_membership_erp_scope CHECK (
            (erp_user_key IS NULL AND active)
            OR (erp_user_key IS NOT NULL AND store_id IS NOT NULL AND role <> 'owner')
        )
    """)


def downgrade():
    raise RuntimeError("Preserve ERP links and their access state")
