"""Add custodians, versioned opening checklists and immutable packages."""

import sqlalchemy as sa
from alembic import op


revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "custodian_institutions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), sa.ForeignKey("managers.id"), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("code", sa.String(80), nullable=False),
        sa.Column("contact_name", sa.String(100)),
        sa.Column("contact_email", sa.String(254)),
        sa.Column("contact_phone", sa.String(50)),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("updated_by", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.UniqueConstraint("id", "manager_id"),
        sa.UniqueConstraint("manager_id", "code"),
    )
    op.create_index("ix_custodian_institutions_manager_id", "custodian_institutions", ["manager_id"])

    op.create_table(
        "account_opening_templates",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), nullable=False),
        sa.Column("custodian_id", sa.String(36), nullable=False),
        sa.Column("account_type", sa.String(80), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("effective_from", sa.String(10), nullable=False),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.ForeignKeyConstraint(["custodian_id", "manager_id"], ["custodian_institutions.id", "custodian_institutions.manager_id"]),
        sa.UniqueConstraint("id", "manager_id"),
        sa.UniqueConstraint("custodian_id", "account_type", "version_no"),
        sa.CheckConstraint("version_no > 0", name="ck_account_opening_template_version"),
        sa.CheckConstraint("status IN ('active', 'retired')", name="ck_account_opening_template_status"),
    )
    for column in ("manager_id", "custodian_id"):
        op.create_index(f"ix_account_opening_templates_{column}", "account_opening_templates", [column])

    op.create_table(
        "account_opening_template_items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), nullable=False),
        sa.Column("template_id", sa.String(36), nullable=False),
        sa.Column("item_key", sa.String(80), nullable=False),
        sa.Column("label", sa.String(200), nullable=False),
        sa.Column("required", sa.Boolean(), nullable=False),
        sa.Column("material_category", sa.String(40)),
        sa.Column("material_type", sa.String(50)),
        sa.Column("scope_type", sa.String(20), nullable=False),
        sa.Column("minimum_valid_days", sa.Integer(), nullable=False),
        sa.Column("allowed_extensions", sa.JSON(), nullable=False),
        sa.Column("copies", sa.Integer(), nullable=False),
        sa.Column("output_filename", sa.String(255), nullable=False),
        sa.Column("directory_path", sa.String(500), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["template_id", "manager_id"], ["account_opening_templates.id", "account_opening_templates.manager_id"]),
        sa.UniqueConstraint("id", "manager_id"),
        sa.UniqueConstraint("template_id", "item_key"),
        sa.CheckConstraint("scope_type IN ('manager', 'product', 'investor', 'account')", name="ck_account_opening_template_item_scope"),
        sa.CheckConstraint("minimum_valid_days >= 0", name="ck_account_opening_min_valid_days"),
        sa.CheckConstraint("copies > 0 AND copies <= 20", name="ck_account_opening_copies"),
    )
    for column in ("manager_id", "template_id"):
        op.create_index(f"ix_account_opening_template_items_{column}", "account_opening_template_items", [column])

    op.create_table(
        "account_opening_batches",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), nullable=False),
        sa.Column("product_id", sa.String(36), nullable=False),
        sa.Column("custodian_id", sa.String(36), nullable=False),
        sa.Column("template_id", sa.String(36), nullable=False),
        sa.Column("investor_id", sa.String(36)),
        sa.Column("account_id", sa.String(36)),
        sa.Column("account_type", sa.String(80), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("updated_by", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["product_id", "manager_id"], ["products.id", "products.manager_id"]),
        sa.ForeignKeyConstraint(["custodian_id", "manager_id"], ["custodian_institutions.id", "custodian_institutions.manager_id"]),
        sa.ForeignKeyConstraint(["template_id", "manager_id"], ["account_opening_templates.id", "account_opening_templates.manager_id"]),
        sa.ForeignKeyConstraint(["investor_id", "manager_id"], ["investors.id", "investors.manager_id"]),
        sa.ForeignKeyConstraint(["account_id", "manager_id"], ["investor_bank_accounts.id", "investor_bank_accounts.manager_id"]),
        sa.UniqueConstraint("id", "manager_id"),
        sa.CheckConstraint("status IN ('draft', 'submitted', 'supplement_required', 'supplement_submitted', 'completed', 'rejected')", name="ck_account_opening_batch_status"),
    )
    for column in ("manager_id", "product_id", "custodian_id", "template_id", "investor_id", "account_id", "status"):
        op.create_index(f"ix_account_opening_batches_{column}", "account_opening_batches", [column])

    op.create_table(
        "account_opening_batch_items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), nullable=False),
        sa.Column("batch_id", sa.String(36), nullable=False),
        sa.Column("template_item_id", sa.String(36), nullable=False),
        sa.Column("item_snapshot", sa.JSON(), nullable=False),
        sa.Column("suggested_version_id", sa.String(36), sa.ForeignKey("material_versions.id")),
        sa.Column("selected_version_id", sa.String(36), sa.ForeignKey("material_versions.id")),
        sa.Column("quality_status", sa.String(30), nullable=False),
        sa.Column("decision_status", sa.String(30), nullable=False),
        sa.Column("decision_note", sa.Text(), nullable=False),
        sa.Column("accepted_by", sa.String(36), sa.ForeignKey("users.id")),
        sa.Column("accepted_at", sa.String(40)),
        sa.ForeignKeyConstraint(["batch_id", "manager_id"], ["account_opening_batches.id", "account_opening_batches.manager_id"]),
        sa.ForeignKeyConstraint(["template_item_id", "manager_id"], ["account_opening_template_items.id", "account_opening_template_items.manager_id"]),
        sa.UniqueConstraint("batch_id", "template_item_id"),
        sa.CheckConstraint("quality_status IN ('ready', 'needs_confirmation', 'missing', 'expired')", name="ck_account_opening_item_quality"),
        sa.CheckConstraint("decision_status IN ('suggested', 'accepted', 'replaced', 'missing', 'expired')", name="ck_account_opening_item_decision"),
    )
    for column in ("manager_id", "batch_id"):
        op.create_index(f"ix_account_opening_batch_items_{column}", "account_opening_batch_items", [column])

    op.create_table(
        "account_opening_packages",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), nullable=False),
        sa.Column("batch_id", sa.String(36), nullable=False),
        sa.Column("round_no", sa.Integer(), nullable=False),
        sa.Column("package_kind", sa.String(20), nullable=False),
        sa.Column("storage_key", sa.String(200), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("manifest_json", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.ForeignKeyConstraint(["batch_id", "manager_id"], ["account_opening_batches.id", "account_opening_batches.manager_id"]),
        sa.UniqueConstraint("id", "manager_id"),
        sa.UniqueConstraint("batch_id", "round_no"),
        sa.CheckConstraint("round_no > 0", name="ck_account_opening_package_round"),
        sa.CheckConstraint("package_kind IN ('initial', 'supplement')", name="ck_account_opening_package_kind"),
    )
    for column in ("manager_id", "batch_id"):
        op.create_index(f"ix_account_opening_packages_{column}", "account_opening_packages", [column])

    op.create_table(
        "custodian_feedback",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), nullable=False),
        sa.Column("batch_id", sa.String(36), nullable=False),
        sa.Column("round_no", sa.Integer(), nullable=False),
        sa.Column("feedback_type", sa.String(30), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("requested_item_ids", sa.JSON(), nullable=False),
        sa.Column("source_document_id", sa.String(36)),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.ForeignKeyConstraint(["batch_id", "manager_id"], ["account_opening_batches.id", "account_opening_batches.manager_id"]),
        sa.ForeignKeyConstraint(["source_document_id", "manager_id"], ["documents.id", "documents.manager_id"]),
        sa.CheckConstraint("round_no > 0", name="ck_custodian_feedback_round"),
        sa.CheckConstraint("feedback_type IN ('accepted', 'supplement_required', 'rejected', 'note')", name="ck_custodian_feedback_type"),
    )
    for column in ("manager_id", "batch_id"):
        op.create_index(f"ix_custodian_feedback_{column}", "custodian_feedback", [column])

    connection = op.get_bind()
    immutable = ("account_opening_packages", "custodian_feedback")
    if connection.dialect.name == "postgresql":
        for table in immutable:
            op.execute(
                f"CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE ON {table} "
                "FOR EACH ROW EXECUTE FUNCTION reject_evidence_mutation()"
            )
    elif connection.dialect.name == "sqlite":
        for table in immutable:
            for action in ("update", "delete"):
                op.execute(
                    f"CREATE TRIGGER {table}_no_{action} BEFORE {action.upper()} ON {table} "
                    "BEGIN SELECT RAISE(ABORT, 'append-only evidence'); END"
                )


def downgrade():
    raise RuntimeError("开户资料包及托管反馈属于不可变业务证据，不允许破坏性回滚")
