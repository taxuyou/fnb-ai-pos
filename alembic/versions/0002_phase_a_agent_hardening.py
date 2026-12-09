"""Order versioning and conversation state.

* ``orders.version`` / ``orders.risk_checked_version``: optimistic concurrency
  for the approval workflow. Every write is conditional on the version it read,
  and a confirmation is only valid for the version the risk check covered.
* ``orders.baseline_source``: whether the risk baseline came from a recommended
  option or was typed in.
* ``chat_messages.sub_intent`` / ``params_json`` / ``trace_json``: what a turn
  resolved to, so a follow-up turn can continue from it.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-10
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("version", sa.Integer(), nullable=False, server_default="1"))
    op.add_column("orders", sa.Column("risk_checked_version", sa.Integer(), nullable=True))
    op.add_column(
        "orders",
        sa.Column(
            "baseline_source",
            sa.String(length=16),
            nullable=False,
            server_default="recommendation",
        ),
    )
    # Rows written before this revision have exactly one version, so a stored
    # risk result belongs to it. Drafts created without an option were typed in.
    op.execute(
        "UPDATE orders SET risk_checked_version = 1 WHERE status IN ('RISK_CHECKED', 'CONFIRMED')"
    )
    op.execute("UPDATE orders SET baseline_source = 'manual' WHERE option_id IS NULL")

    op.add_column("chat_messages", sa.Column("sub_intent", sa.String(length=40), nullable=True))
    op.add_column("chat_messages", sa.Column("params_json", sa.JSON(), nullable=True))
    op.add_column("chat_messages", sa.Column("trace_json", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("chat_messages", "trace_json")
    op.drop_column("chat_messages", "params_json")
    op.drop_column("chat_messages", "sub_intent")
    op.drop_column("orders", "baseline_source")
    op.drop_column("orders", "risk_checked_version")
    op.drop_column("orders", "version")
