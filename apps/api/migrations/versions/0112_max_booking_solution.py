"""Store the installed booking template and its tenant-scoped appointments."""

import sqlalchemy as sa
from alembic import op

revision = "0112_max_booking_solution"
down_revision = "0111_max_owner_chat_question"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "max_booking_solutions",
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("time_zone", sa.Text(), nullable=False),
        sa.Column("initial_name", sa.Text(), nullable=False),
        sa.UniqueConstraint("owner_id", "request_id", name="uq_booking_create_request"),
    )
    op.create_table(
        "max_booking_slots",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("max_booking_solutions.project_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("service_id", sa.Text(), nullable=False),
        sa.Column("staff_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("staff_name", sa.Text(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.CheckConstraint("starts_at < ends_at", name="booking_slot_interval"),
        sa.UniqueConstraint("id", "project_id", name="uq_booking_slot_identity"),
    )
    op.create_index("ix_booking_slots_time", "max_booking_slots", ["project_id", "starts_at"])
    op.create_table(
        "max_booking_appointments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("max_booking_solutions.project_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("slot_id", sa.Uuid(), nullable=False),
        sa.Column("actor_id", sa.Text(), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("replaces_id", sa.Uuid()),
        sa.Column("service_title", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["slot_id", "project_id"],
            ["max_booking_slots.id", "max_booking_slots.project_id"],
            name="fk_booking_appointment_slot",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "status IN ('confirmed', 'cancelled', 'completed')", name="booking_appointment_status"
        ),
        sa.UniqueConstraint("project_id", "actor_id", "request_id", name="uq_booking_request"),
    )
    op.create_index(
        "ix_booking_appointments_actor",
        "max_booking_appointments",
        ["project_id", "actor_id", "created_at"],
    )
    op.create_index(
        "uq_booking_active_slot",
        "max_booking_appointments",
        ["slot_id"],
        unique=True,
        postgresql_where=sa.text("status = 'confirmed'"),
    )
    for table in ("max_staff_members", "max_staff_invitations"):
        name = op.f(f"ck_{table}_permissions")
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, "permissions BETWEEN 1 AND 7")


def downgrade() -> None:
    for table in ("max_staff_members", "max_staff_invitations"):
        name = op.f(f"ck_{table}_permissions")
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, "permissions BETWEEN 1 AND 3")
    op.drop_table("max_booking_appointments")
    op.drop_table("max_booking_slots")
    op.drop_table("max_booking_solutions")
