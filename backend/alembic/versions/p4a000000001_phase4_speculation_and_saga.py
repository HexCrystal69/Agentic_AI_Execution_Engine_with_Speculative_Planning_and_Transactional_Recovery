"""phase4 speculative branches, OCC state_kv, and saga compensation ledger

Revision ID: p4a000000001
Revises: ed67afbc0a05
Create Date: 2026-12-20 22:08:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "p4a000000001"
down_revision: str | None = "ed67afbc0a05"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_EXEC_STATE_CHECK = (
    "('pending','ready','running','speculative','validated','committed',"
    "'failed','compensating','compensated','uncertain','cancelled')"
)
_SIDE_EFFECT_CHECK = (
    "('read_only','sandboxed_simulated','local_db_mutation',"
    "'reversible_external','irreversible_external')"
)


def upgrade() -> None:
    # Expand workflow_executions.mode CHECK to permit 'speculative'.
    op.drop_constraint(
        op.f("ck_workflow_executions_exec_mode_phase2"),
        "workflow_executions",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_workflow_executions_exec_mode_phase2"),
        "workflow_executions",
        "mode IN ('sequential','parallel','speculative')",
    )

    op.create_table(
        "state_kv",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("execution_id", sa.String(length=36), nullable=False),
        sa.Column("key", sa.String(length=160), nullable=False),
        sa.Column(
            "value_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("updated_by_attempt_id", sa.String(length=36), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("version >= 1", name=op.f("ck_state_kv_state_kv_version_positive")),
        sa.ForeignKeyConstraint(
            ["execution_id"],
            ["workflow_executions.id"],
            name=op.f("fk_state_kv_execution_id_workflow_executions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_state_kv_tenant_id_tenants"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_state_kv")),
        sa.UniqueConstraint("execution_id", "key", name="state_kv_exec_key_unique"),
    )
    op.create_index("ix_state_kv_tenant_exec", "state_kv", ["tenant_id", "execution_id"])

    op.create_table(
        "speculation_branches",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("execution_id", sa.String(length=36), nullable=False),
        sa.Column("spec_group_id", sa.String(length=128), nullable=False),
        sa.Column("branch_id", sa.String(length=128), nullable=False),
        sa.Column("node_id", sa.String(length=128), nullable=False),
        sa.Column("attempt_id", sa.String(length=36), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("estimated_cost", sa.Float(), nullable=False),
        sa.Column("actual_cost", sa.Float(), nullable=False),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.Column(
            "read_versions",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "write_keys",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "confidence >= 0.0 AND confidence <= 1.0",
            name=op.f("ck_speculation_branches_spec_conf_range"),
        ),
        sa.CheckConstraint(
            "estimated_cost >= 0.0",
            name=op.f("ck_speculation_branches_spec_est_cost_nonneg"),
        ),
        sa.CheckConstraint(
            "actual_cost >= 0.0",
            name=op.f("ck_speculation_branches_spec_act_cost_nonneg"),
        ),
        sa.CheckConstraint(
            f"state IN {_EXEC_STATE_CHECK}",
            name=op.f("ck_speculation_branches_spec_branch_state_valid"),
        ),
        sa.CheckConstraint(
            "outcome IN ('active','winner','pruned','conflict','failed','committed','cancelled')",
            name=op.f("ck_speculation_branches_spec_branch_outcome_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["attempt_id"],
            ["task_attempts.id"],
            name=op.f("fk_speculation_branches_attempt_id_task_attempts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["execution_id"],
            ["workflow_executions.id"],
            name=op.f("fk_speculation_branches_execution_id_workflow_executions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_speculation_branches_tenant_id_tenants"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_speculation_branches")),
        sa.UniqueConstraint(
            "execution_id", "spec_group_id", "branch_id", name="spec_branch_group_unique"
        ),
    )
    op.create_index(
        "ix_spec_branches_tenant_exec_grp",
        "speculation_branches",
        ["tenant_id", "execution_id", "spec_group_id"],
    )

    op.create_table(
        "compensation_records",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("execution_id", sa.String(length=36), nullable=False),
        sa.Column("task_execution_id", sa.String(length=36), nullable=False),
        sa.Column("attempt_id", sa.String(length=36), nullable=False),
        sa.Column("node_id", sa.String(length=128), nullable=False),
        sa.Column("commit_seq", sa.BigInteger(), nullable=False),
        sa.Column("side_effect_class", sa.String(length=32), nullable=False),
        sa.Column("compensation_action", sa.String(length=128), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("error_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("reconciled_by", sa.String(length=36), nullable=True),
        sa.Column("reconciled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "commit_seq >= 1", name=op.f("ck_compensation_records_comp_commit_seq_positive")
        ),
        sa.CheckConstraint(
            "attempts >= 0", name=op.f("ck_compensation_records_comp_attempts_nonneg")
        ),
        sa.CheckConstraint(
            f"side_effect_class IN {_SIDE_EFFECT_CHECK}",
            name=op.f("ck_compensation_records_comp_side_effect"),
        ),
        sa.CheckConstraint(
            "status IN ('pending','compensating','compensated','uncertain',"
            "'skipped','reconciled_commit','reconciled_compensated')",
            name=op.f("ck_compensation_records_comp_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["attempt_id"],
            ["task_attempts.id"],
            name=op.f("fk_compensation_records_attempt_id_task_attempts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["execution_id"],
            ["workflow_executions.id"],
            name=op.f("fk_compensation_records_execution_id_workflow_executions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["task_execution_id"],
            ["task_executions.id"],
            name=op.f("fk_compensation_records_task_execution_id_task_executions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_compensation_records_tenant_id_tenants"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_compensation_records")),
        sa.UniqueConstraint(
            "idempotency_key", name=op.f("uq_compensation_records_idempotency_key")
        ),
    )
    op.create_index(
        "ix_comp_tenant_exec_seq",
        "compensation_records",
        ["tenant_id", "execution_id", "commit_seq"],
    )


def downgrade() -> None:
    op.drop_index("ix_comp_tenant_exec_seq", table_name="compensation_records")
    op.drop_table("compensation_records")
    op.drop_index("ix_spec_branches_tenant_exec_grp", table_name="speculation_branches")
    op.drop_table("speculation_branches")
    op.drop_index("ix_state_kv_tenant_exec", table_name="state_kv")
    op.drop_table("state_kv")
    op.drop_constraint(
        op.f("ck_workflow_executions_exec_mode_phase2"),
        "workflow_executions",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_workflow_executions_exec_mode_phase2"),
        "workflow_executions",
        "mode IN ('sequential','parallel')",
    )
