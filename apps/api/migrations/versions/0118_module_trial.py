"""Protect existing publications and meter new modular Free business activity."""

from alembic import op

revision = "0118_module_trial"
down_revision = "0117_module_design_edits"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE module_trial_units (
        user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        project_key uuid NOT NULL, receipt varchar(64) NOT NULL, rollback_token uuid,
        PRIMARY KEY (user_id, project_key, receipt))""")
    op.execute("""CREATE TABLE prior_module_publications (
        project_id uuid PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
        draft_revision varchar(64))""")
    op.execute("""INSERT INTO prior_module_publications(project_id,draft_revision)
        SELECT m.project_id, CASE WHEN EXISTS (
            SELECT 1 FROM billing_usage_events e WHERE e.kind = 'publication'
                AND e.project_id=m.project_id
        ) THEN NULL ELSE m.source_revision END FROM max_module_projects m""")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT 1 FROM module_trial_units) THEN
        RAISE EXCEPTION 'Cannot remove recorded Free trial usage'; END IF; END $$""")
    op.drop_table("prior_module_publications")
    op.drop_table("module_trial_units")
