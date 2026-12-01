"""Add attachment-level mail routing, explainable candidates and decisions."""

import sqlalchemy as sa
from alembic import op


revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "mail_attachment_routes",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), nullable=False),
        sa.Column("mail_item_id", sa.String(36), nullable=False),
        sa.Column("document_id", sa.String(36), nullable=False),
        sa.Column("category", sa.String(50), nullable=False),
        sa.Column("classification_source", sa.String(20), nullable=False),
        sa.Column("confidence_level", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("duplicate_of_document_id", sa.String(36), nullable=True),
        sa.Column("confirmed_business_matter_id", sa.String(36), nullable=True),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["mail_item_id", "manager_id"], ["mail_items.id", "mail_items.manager_id"]
        ),
        sa.ForeignKeyConstraint(
            ["document_id", "manager_id"], ["documents.id", "documents.manager_id"]
        ),
        sa.ForeignKeyConstraint(
            ["duplicate_of_document_id", "manager_id"], ["documents.id", "documents.manager_id"]
        ),
        sa.ForeignKeyConstraint(
            ["confirmed_business_matter_id", "manager_id"],
            ["business_matters.id", "business_matters.manager_id"],
        ),
        sa.UniqueConstraint("id", "manager_id"),
        sa.UniqueConstraint("document_id", "manager_id"),
        sa.CheckConstraint(
            "category IN ('subscription_redemption_confirmation', 'account_opening_feedback', "
            "'contract', 'nav', 'ordinary_notice', 'pending')",
            name="ck_mail_attachment_route_category",
        ),
        sa.CheckConstraint(
            "confidence_level IN ('high', 'medium', 'low')",
            name="ck_mail_attachment_route_confidence",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'suggested', 'confirmed', 'dismissed')",
            name="ck_mail_attachment_route_status",
        ),
    )
    for column in ("manager_id", "mail_item_id", "document_id", "category", "status", "confirmed_business_matter_id"):
        op.create_index(f"ix_mail_attachment_routes_{column}", "mail_attachment_routes", [column])

    op.create_table(
        "mail_attachment_candidates",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), nullable=False),
        sa.Column("route_id", sa.String(36), nullable=False),
        sa.Column("business_matter_id", sa.String(36), nullable=False),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column("confidence_level", sa.String(20), nullable=False),
        sa.Column("reasons", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.ForeignKeyConstraint(
            ["route_id", "manager_id"],
            ["mail_attachment_routes.id", "mail_attachment_routes.manager_id"],
        ),
        sa.ForeignKeyConstraint(
            ["business_matter_id", "manager_id"],
            ["business_matters.id", "business_matters.manager_id"],
        ),
        sa.UniqueConstraint("route_id", "business_matter_id"),
        sa.CheckConstraint("score >= 0 AND score <= 100", name="ck_mail_attachment_candidate_score"),
    )
    for column in ("manager_id", "route_id", "business_matter_id"):
        op.create_index(f"ix_mail_attachment_candidates_{column}", "mail_attachment_candidates", [column])

    op.create_table(
        "mail_attachment_decisions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), nullable=False),
        sa.Column("route_id", sa.String(36), nullable=False),
        sa.Column("decision", sa.String(30), nullable=False),
        sa.Column("business_matter_id", sa.String(36), nullable=True),
        sa.Column("actor_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.ForeignKeyConstraint(
            ["route_id", "manager_id"],
            ["mail_attachment_routes.id", "mail_attachment_routes.manager_id"],
        ),
        sa.ForeignKeyConstraint(
            ["business_matter_id", "manager_id"],
            ["business_matters.id", "business_matters.manager_id"],
        ),
        sa.CheckConstraint(
            "decision IN ('confirmed', 'corrected', 'unlinked', 'classification_corrected', 'dismissed')",
            name="ck_mail_attachment_decision_type",
        ),
    )
    for column in ("manager_id", "route_id"):
        op.create_index(f"ix_mail_attachment_decisions_{column}", "mail_attachment_decisions", [column])

    op.create_table(
        "mail_match_rules",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), sa.ForeignKey("managers.id"), nullable=False),
        sa.Column("sender_domain", sa.String(253), nullable=True),
        sa.Column("subject_token", sa.String(100), nullable=True),
        sa.Column("filename_token", sa.String(100), nullable=True),
        sa.Column("product_id", sa.String(36), nullable=True),
        sa.Column("business_type", sa.String(30), nullable=True),
        sa.Column("category", sa.String(50), nullable=True),
        sa.Column("created_from_decision_id", sa.String(36), sa.ForeignKey("mail_attachment_decisions.id"), nullable=False),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["product_id", "manager_id"], ["products.id", "products.manager_id"]
        ),
        sa.CheckConstraint(
            "business_type IS NULL OR business_type IN ('subscription', 'purchase', 'redemption')",
            name="ck_mail_match_rule_business_type",
        ),
    )
    op.create_index("ix_mail_match_rules_manager_id", "mail_match_rules", ["manager_id"])

    connection = op.get_bind()
    if connection.dialect.name == "postgresql":
        op.execute(
            "CREATE TRIGGER mail_attachment_decisions_immutable BEFORE UPDATE OR DELETE "
            "ON mail_attachment_decisions FOR EACH ROW EXECUTE FUNCTION reject_evidence_mutation()"
        )
    elif connection.dialect.name == "sqlite":
        op.execute(
            "CREATE TRIGGER mail_attachment_decisions_no_update BEFORE UPDATE ON "
            "mail_attachment_decisions BEGIN SELECT RAISE(ABORT, 'append-only evidence'); END"
        )
        op.execute(
            "CREATE TRIGGER mail_attachment_decisions_no_delete BEFORE DELETE ON "
            "mail_attachment_decisions BEGIN SELECT RAISE(ABORT, 'append-only evidence'); END"
        )


def downgrade():
    raise RuntimeError("邮件附件人工决定属于不可变证据，不允许破坏性回滚")
