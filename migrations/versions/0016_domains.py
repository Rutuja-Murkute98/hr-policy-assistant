"""Each organisation chooses a domain pack, and nothing in the schema says HR any more. See D62.

organisations gets a domain, hr for every organisation so far, and its hr_email becomes contact_email. An organisation's
own settings that changed hr_email change contact_email instead. The hr_admin role becomes admin, and a section's
audience set by a person is marked admin instead of hr. The tables the HR pack's tools write to, hr_leave_requests and
hr_tickets, keep their names: they are that pack's.

Revision ID: 0016
Revises: 0015
"""
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("organisations", "hr_email", new_column_name="contact_email")
    op.execute("ALTER TABLE organisations ADD COLUMN domain text NOT NULL DEFAULT 'hr' "
               "CONSTRAINT ck_organisations_domain CHECK (domain ~ '^[a-z0-9_-]+$')")
    op.execute("UPDATE tenant_settings SET settings = (settings - 'hr_email') "
               "|| jsonb_build_object('contact_email', settings->'hr_email') WHERE settings ? 'hr_email'")
    op.drop_constraint("ck_users_role", "users", type_="check")
    op.execute("UPDATE users SET role = 'admin' WHERE role = 'hr_admin'")
    op.create_check_constraint("ck_users_role", "users", "role IN ('employee', 'admin', 'platform_admin')")
    op.execute("UPDATE section_audiences SET source = 'admin' WHERE source = 'hr'")


def downgrade() -> None:
    op.execute("UPDATE section_audiences SET source = 'hr' WHERE source = 'admin'")
    op.drop_constraint("ck_users_role", "users", type_="check")
    op.execute("UPDATE users SET role = 'hr_admin' WHERE role = 'admin'")
    op.create_check_constraint("ck_users_role", "users", "role IN ('employee', 'hr_admin', 'platform_admin')")
    op.execute("UPDATE tenant_settings SET settings = (settings - 'contact_email') "
               "|| jsonb_build_object('hr_email', settings->'contact_email') WHERE settings ? 'contact_email'")
    op.execute("ALTER TABLE organisations DROP COLUMN domain")
    op.alter_column("organisations", "contact_email", new_column_name="hr_email")
