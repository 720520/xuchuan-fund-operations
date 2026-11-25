"""Add versioned product operation rules, exceptions and daily work items."""

import sqlalchemy as sa
from alembic import op


revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "product_operation_rule_versions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), nullable=False),
        sa.Column("product_id", sa.String(36), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("effective_from", sa.String(10), nullable=False),
        sa.Column("effective_to", sa.String(10)),
        sa.Column("share_class_ids", sa.JSON(), nullable=False),
        sa.Column("custodian_name", sa.String(200)),
        sa.Column("registrar_name", sa.String(200)),
        sa.Column("administrator_name", sa.String(200)),
        sa.Column("closed_ended", sa.Boolean(), nullable=False),
        sa.Column("closed_period_end", sa.String(10)),
        sa.Column("subscription_rule", sa.JSON(), nullable=False),
        sa.Column("redemption_rule", sa.JSON(), nullable=False),
        sa.Column("subscription_confirm_offset", sa.Integer(), nullable=False),
        sa.Column("subscription_confirm_basis", sa.String(20), nullable=False),
        sa.Column("redemption_confirm_offset", sa.Integer(), nullable=False),
        sa.Column("redemption_confirm_basis", sa.String(20), nullable=False),
        sa.Column("redemption_payment_offset", sa.Integer(), nullable=False),
        sa.Column("redemption_payment_basis", sa.String(20), nullable=False),
        sa.Column("nav_frequency", sa.String(30), nullable=False),
        sa.Column("disclosure_frequency", sa.String(30), nullable=False),
        sa.Column("disclosure_months", sa.JSON(), nullable=False),
        sa.Column("disclosure_day", sa.Integer()),
        sa.Column("term_end", sa.String(10)),
        sa.Column("source_document_id", sa.String(36)),
        sa.Column("source_page", sa.String(50)),
        sa.Column("source_note", sa.Text(), nullable=False),
        sa.Column("confirmed_by", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("confirmed_at", sa.String(40), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.ForeignKeyConstraint(["product_id", "manager_id"], ["products.id", "products.manager_id"]),
        sa.ForeignKeyConstraint(["source_document_id", "manager_id"], ["documents.id", "documents.manager_id"]),
        sa.UniqueConstraint("id", "manager_id"),
        sa.UniqueConstraint("product_id", "version_no"),
        sa.CheckConstraint("version_no > 0", name="ck_product_operation_rule_version"),
        sa.CheckConstraint("status IN ('active', 'superseded')", name="ck_product_operation_rule_status"),
        sa.CheckConstraint("subscription_confirm_basis IN ('calendar_day', 'trading_day')", name="ck_subscription_confirm_basis"),
        sa.CheckConstraint("redemption_confirm_basis IN ('calendar_day', 'trading_day')", name="ck_redemption_confirm_basis"),
        sa.CheckConstraint("redemption_payment_basis IN ('calendar_day', 'trading_day')", name="ck_redemption_payment_basis"),
        sa.CheckConstraint("subscription_confirm_offset >= 0 AND redemption_confirm_offset >= 0 AND redemption_payment_offset >= 0", name="ck_product_operation_offsets"),
        sa.CheckConstraint("disclosure_day IS NULL OR (disclosure_day >= 1 AND disclosure_day <= 31)", name="ck_product_operation_disclosure_day"),
    )
    for column in ("manager_id", "product_id"):
        op.create_index(f"ix_product_operation_rule_versions_{column}", "product_operation_rule_versions", [column])

    # Existing matters keep their historical values; only newly saved matters bind
    # to the applicable rule version. Nullable additions make this upgrade safe.
    op.add_column("business_matters", sa.Column("operation_rule_version_id", sa.String(36)))
    op.add_column("business_matters", sa.Column("expected_confirmation_date", sa.String(10)))
    op.add_column("business_matters", sa.Column("expected_payment_date", sa.String(10)))
    op.add_column(
        "business_matters",
        sa.Column("operation_rule_note", sa.Text(), nullable=False, server_default=""),
    )
    op.create_index(
        "ix_business_matters_operation_rule_version_id",
        "business_matters", ["operation_rule_version_id"],
    )

    op.create_table(
        "product_operation_exceptions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), nullable=False),
        sa.Column("product_id", sa.String(36), nullable=False),
        sa.Column("event_date", sa.String(10), nullable=False),
        sa.Column("business_type", sa.String(20), nullable=False),
        sa.Column("action", sa.String(20), nullable=False),
        sa.Column("cutoff", sa.String(5)),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("source_document_id", sa.String(36)),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["product_id", "manager_id"], ["products.id", "products.manager_id"]),
        sa.ForeignKeyConstraint(["source_document_id", "manager_id"], ["documents.id", "documents.manager_id"]),
        sa.UniqueConstraint("id", "manager_id"),
        sa.CheckConstraint("business_type IN ('subscription', 'redemption', 'both')", name="ck_product_operation_exception_business_type"),
        sa.CheckConstraint("action IN ('open', 'close')", name="ck_product_operation_exception_action"),
        sa.CheckConstraint("status IN ('active', 'cancelled')", name="ck_product_operation_exception_status"),
    )
    for column in ("manager_id", "product_id", "event_date"):
        op.create_index(f"ix_product_operation_exceptions_{column}", "product_operation_exceptions", [column])

    op.create_table(
        "operation_work_items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), nullable=False),
        sa.Column("product_id", sa.String(36)),
        sa.Column("rule_version_id", sa.String(36)),
        sa.Column("exception_id", sa.String(36), sa.ForeignKey("product_operation_exceptions.id")),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("business_date", sa.String(10)),
        sa.Column("due_at", sa.String(40)),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("waiting_on", sa.String(20)),
        sa.Column("uncertain", sa.Boolean(), nullable=False),
        sa.Column("uncertainty_reason", sa.Text(), nullable=False),
        sa.Column("target_type", sa.String(30), nullable=False),
        sa.Column("target_id", sa.String(36)),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("dedup_key", sa.String(300), nullable=False),
        sa.Column("completed_by", sa.String(36), sa.ForeignKey("users.id")),
        sa.Column("completed_at", sa.String(40)),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["product_id", "manager_id"], ["products.id", "products.manager_id"]),
        sa.ForeignKeyConstraint(["rule_version_id", "manager_id"], ["product_operation_rule_versions.id", "product_operation_rule_versions.manager_id"]),
        sa.UniqueConstraint("manager_id", "dedup_key"),
        sa.UniqueConstraint("id", "manager_id"),
        sa.CheckConstraint("status IN ('open', 'waiting', 'completed', 'cancelled')", name="ck_operation_work_item_status"),
        sa.CheckConstraint("waiting_on IS NULL OR waiting_on IN ('custodian', 'registrar', 'investor')", name="ck_operation_work_item_waiting_on"),
        sa.CheckConstraint("target_type IN ('product', 'business', 'mail', 'material', 'opening_batch')", name="ck_operation_work_item_target_type"),
    )
    for column in ("manager_id", "product_id", "rule_version_id", "kind", "due_at", "status", "waiting_on"):
        op.create_index(f"ix_operation_work_items_{column}", "operation_work_items", [column])


def downgrade():
    raise RuntimeError("产品运营规则版本及历史日常事项不得破坏性回滚")
