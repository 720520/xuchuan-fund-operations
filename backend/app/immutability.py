from sqlalchemy import inspect, text

TABLES = (
    "report_plans", "report_indices", "publication_artifacts",
    "report_metric_definitions",
    "report_metric_events",
    "weekly_report_template_versions",
    "weekly_report_creations",
    "weekly_report_versions",
    "weekly_report_exports",
    "valuation_snapshots",
    "documents",
    "nav_records",
    "nav_sources",
    "audit_events",
    "material_versions",
    "business_matter_timeline",
    "business_matter_packages",
    "mail_attachment_decisions",
    "account_opening_packages",
    "opening_folder_exports",
    "custodian_feedback",
)


def install_guards(connection, tables=TABLES):
    """DB-level defence, not WORM storage or protection against DB superusers."""
    existing = set(inspect(connection).get_table_names())
    if connection.dialect.name == "postgresql":
        connection.execute(
            text(
                "CREATE OR REPLACE FUNCTION reject_evidence_mutation() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'append-only evidence cannot be updated or deleted'; END; $$"
            )
        )
        for table in tables:
            if table not in existing:
                continue
            connection.execute(
                text(
                    f"CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION reject_evidence_mutation()"
                )
            )
    elif connection.dialect.name == "sqlite":
        for table in tables:
            if table not in existing:
                continue
            for action in ("UPDATE", "DELETE"):
                connection.execute(
                    text(
                        f"CREATE TRIGGER {table}_no_{action.lower()} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT, 'append-only evidence'); END"
                    )
                )
