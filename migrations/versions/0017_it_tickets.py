"""The IT Support pack's tickets. See D62.

A pack's tools write to the pack's own tables, as the HR pack's do to hr_tickets and hr_leave_requests. Each ticket
belongs to one organisation, under Row-Level Security, and an idempotency key means a retry never raises it twice.

Revision ID: 0017
Revises: 0016
"""
import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None

APP_ROLE = "helpdesk_app"


def upgrade() -> None:
    op.create_table(
        "it_tickets",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("tenant_id", sa.Text, nullable=False),
        sa.Column("user_id", sa.Text, nullable=False),
        sa.Column("subject", sa.Text, nullable=False),
        sa.Column("description", sa.Text, nullable=False),
        sa.Column("urgency", sa.Text, nullable=False),  # low, normal or high
        sa.Column("status", sa.Text, nullable=False, server_default="open"),
        sa.Column("idempotency_key", sa.Text, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("tenant_id", "idempotency_key", name="uq_it_ticket_once"),
        sa.CheckConstraint("urgency IN ('low', 'normal', 'high')", name="ck_it_tickets_urgency"),
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON it_tickets TO {APP_ROLE}")
    op.execute(f"GRANT USAGE, SELECT ON SEQUENCE it_tickets_id_seq TO {APP_ROLE}")
    op.execute("ALTER TABLE it_tickets ENABLE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY tenant_isolation ON it_tickets "
               "USING (tenant_id = current_setting('app.tenant_id', true)) "
               "WITH CHECK (tenant_id = current_setting('app.tenant_id', true))")


def downgrade() -> None:
    op.drop_table("it_tickets")
