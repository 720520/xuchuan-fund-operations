"""Allow append-only reopen decisions for attachments organized without a matter."""

from alembic import op


revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("mail_attachment_decisions") as batch:
        batch.drop_constraint("ck_mail_attachment_decision_type", type_="check")
        batch.create_check_constraint(
            "ck_mail_attachment_decision_type",
            "decision IN ('confirmed', 'corrected', 'unlinked', 'classification_corrected', 'dismissed', 'reopened')",
        )
    # SQLite recreates the table when changing a CHECK; restore both evidence
    # guards. PostgreSQL ALTER preserves the existing trigger.
    if op.get_bind().dialect.name == "sqlite":
        for action in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER mail_attachment_decisions_no_{action.lower()} "
                f"BEFORE {action} ON mail_attachment_decisions "
                "BEGIN SELECT RAISE(ABORT, 'append-only evidence'); END"
            )


def downgrade():
    raise RuntimeError("附件恢复决定属于不可变历史证据，不允许破坏性回滚")
