"""Add lightweight subscription, purchase, and redemption matters."""

import sqlalchemy as sa
from alembic import op


revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "business_matters",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), nullable=False),
        sa.Column("product_id", sa.String(36), nullable=False),
        sa.Column("investor_id", sa.String(36), nullable=False),
        sa.Column("share_id", sa.String(36), nullable=True),
        sa.Column("business_type", sa.String(30), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("open_date", sa.String(10), nullable=True),
        sa.Column("application_date", sa.String(10), nullable=True),
        sa.Column("accepted_date", sa.String(10), nullable=True),
        sa.Column("confirmation_date", sa.String(10), nullable=True),
        sa.Column("payment_date", sa.String(10), nullable=True),
        sa.Column("requested_amount", sa.Numeric(24, 6), nullable=True),
        sa.Column("confirmed_amount", sa.Numeric(24, 6), nullable=True),
        sa.Column("confirmed_shares", sa.Numeric(24, 6), nullable=True),
        sa.Column("fee_amount", sa.Numeric(24, 6), nullable=True),
        sa.Column("external_business_ref", sa.String(150), nullable=True),
        sa.Column("exception_explanation", sa.Text(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("updated_by", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["product_id", "manager_id"], ["products.id", "products.manager_id"]
        ),
        sa.ForeignKeyConstraint(
            ["investor_id", "manager_id"], ["investors.id", "investors.manager_id"]
        ),
        sa.ForeignKeyConstraint(
            ["share_id", "manager_id", "product_id"],
            ["share_classes.id", "share_classes.manager_id", "share_classes.product_id"],
        ),
        sa.UniqueConstraint("id", "manager_id"),
        sa.CheckConstraint(
            "business_type IN ('subscription', 'purchase', 'redemption')",
            name="ck_business_matter_type",
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'applied', 'accepted', 'confirmed', "
            "'payment_pending', 'completed', 'failed', 'withdrawn')",
            name="ck_business_matter_status",
        ),
    )
    op.create_index("ix_business_matters_manager_id", "business_matters", ["manager_id"])
    op.create_index("ix_business_matters_product_id", "business_matters", ["product_id"])
    op.create_index("ix_business_matters_investor_id", "business_matters", ["investor_id"])
    op.create_index("ix_business_matters_share_id", "business_matters", ["share_id"])
    op.create_index("ix_business_matters_status", "business_matters", ["status"])
    op.create_index(
        "ix_business_matter_ref",
        "business_matters",
        ["manager_id", "external_business_ref"],
    )

    op.create_table(
        "business_matter_documents",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), nullable=False),
        sa.Column("business_matter_id", sa.String(36), nullable=False),
        sa.Column("document_id", sa.String(36), nullable=False),
        sa.Column("evidence_role", sa.String(30), nullable=False),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.ForeignKeyConstraint(
            ["business_matter_id", "manager_id"],
            ["business_matters.id", "business_matters.manager_id"],
        ),
        sa.ForeignKeyConstraint(
            ["document_id", "manager_id"], ["documents.id", "documents.manager_id"]
        ),
        sa.UniqueConstraint("business_matter_id", "document_id", "evidence_role"),
        sa.CheckConstraint(
            "evidence_role IN ('application', 'acceptance', 'confirmation', "
            "'payment', 'refund', 'other')",
            name="ck_business_matter_document_role",
        ),
    )
    op.create_index("ix_business_matter_documents_manager_id", "business_matter_documents", ["manager_id"])
    op.create_index("ix_business_matter_documents_business_matter_id", "business_matter_documents", ["business_matter_id"])
    op.create_index("ix_business_matter_documents_document_id", "business_matter_documents", ["document_id"])

    for table_name, target_table, target_column in (
        ("business_matter_mails", "mail_items", "mail_item_id"),
        ("business_matter_share_events", "investor_share_events", "share_event_id"),
    ):
        op.create_table(
            table_name,
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("manager_id", sa.String(36), nullable=False),
            sa.Column("business_matter_id", sa.String(36), nullable=False),
            sa.Column(target_column, sa.String(36), nullable=False),
            sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("created_at", sa.String(40), nullable=False),
            sa.ForeignKeyConstraint(
                ["business_matter_id", "manager_id"],
                ["business_matters.id", "business_matters.manager_id"],
            ),
            sa.ForeignKeyConstraint(
                [target_column, "manager_id"],
                [f"{target_table}.id", f"{target_table}.manager_id"],
            ),
            sa.UniqueConstraint("business_matter_id", target_column),
        )
        op.create_index(f"ix_{table_name}_manager_id", table_name, ["manager_id"])
        op.create_index(f"ix_{table_name}_business_matter_id", table_name, ["business_matter_id"])
        op.create_index(f"ix_{table_name}_{target_column}", table_name, [target_column])

    op.create_table(
        "business_matter_timeline",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), nullable=False),
        sa.Column("business_matter_id", sa.String(36), nullable=False),
        sa.Column("event_type", sa.String(50), nullable=False),
        sa.Column("actor_id", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("occurred_at", sa.String(40), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["business_matter_id", "manager_id"],
            ["business_matters.id", "business_matters.manager_id"],
        ),
    )
    op.create_index("ix_business_matter_timeline_manager_id", "business_matter_timeline", ["manager_id"])
    op.create_index("ix_business_matter_timeline_business_matter_id", "business_matter_timeline", ["business_matter_id"])
    op.create_index(
        "ix_business_matter_timeline_order",
        "business_matter_timeline",
        ["business_matter_id", "occurred_at", "id"],
    )

    connection = op.get_bind()
    if connection.dialect.name == "postgresql":
        op.execute(
            "CREATE TRIGGER business_matter_timeline_immutable BEFORE UPDATE OR DELETE "
            "ON business_matter_timeline FOR EACH ROW EXECUTE FUNCTION reject_evidence_mutation()"
        )
    elif connection.dialect.name == "sqlite":
        op.execute(
            "CREATE TRIGGER business_matter_timeline_no_update BEFORE UPDATE ON "
            "business_matter_timeline BEGIN SELECT RAISE(ABORT, 'append-only evidence'); END"
        )
        op.execute(
            "CREATE TRIGGER business_matter_timeline_no_delete BEFORE DELETE ON "
            "business_matter_timeline BEGIN SELECT RAISE(ABORT, 'append-only evidence'); END"
        )


def downgrade():
    raise RuntimeError("业务事项及其不可变时间线不可通过回滚删除；请使用验证过的备份")
