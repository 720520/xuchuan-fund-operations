"""Add reusable logical materials, immutable versions and applicability scopes."""

from uuid import uuid4

import sqlalchemy as sa
from alembic import op


revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def _id():
    return str(uuid4())


def upgrade():
    op.create_table(
        "logical_materials",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), sa.ForeignKey("managers.id"), nullable=False),
        sa.Column("canonical_name", sa.String(500), nullable=False),
        sa.Column("material_type", sa.String(50), nullable=True),
        sa.Column("sensitivity", sa.String(30), nullable=False),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.UniqueConstraint("id", "manager_id"),
        sa.CheckConstraint(
            "sensitivity IN ('standard', 'investor_sensitive')",
            name="ck_logical_material_sensitivity",
        ),
    )
    op.create_index("ix_logical_materials_manager_id", "logical_materials", ["manager_id"])
    op.create_table(
        "material_versions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), nullable=False),
        sa.Column("logical_material_id", sa.String(36), nullable=False),
        sa.Column("document_id", sa.String(36), nullable=False, unique=True),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("source_type", sa.String(30), nullable=False),
        sa.Column("supersedes_version_id", sa.String(36), nullable=True),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.ForeignKeyConstraint(
            ["logical_material_id", "manager_id"],
            ["logical_materials.id", "logical_materials.manager_id"],
        ),
        sa.ForeignKeyConstraint(
            ["document_id", "manager_id"], ["documents.id", "documents.manager_id"]
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_version_id", "manager_id", "logical_material_id"],
            ["material_versions.id", "material_versions.manager_id", "material_versions.logical_material_id"],
        ),
        sa.UniqueConstraint("id", "manager_id", "logical_material_id"),
        sa.UniqueConstraint("logical_material_id", "version_no"),
        sa.CheckConstraint("version_no > 0", name="ck_material_version_positive"),
    )
    op.create_index("ix_material_versions_manager_id", "material_versions", ["manager_id"])
    op.create_index("ix_material_versions_logical_material_id", "material_versions", ["logical_material_id"])
    op.create_table(
        "material_version_states",
        sa.Column("version_id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), nullable=False),
        sa.Column("logical_material_id", sa.String(36), nullable=False),
        sa.Column("valid_from", sa.String(10), nullable=True),
        sa.Column("valid_until", sa.String(10), nullable=True),
        sa.Column("verification_status", sa.String(30), nullable=False),
        sa.Column("verified_by", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("verified_at", sa.String(40), nullable=True),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["version_id", "manager_id", "logical_material_id"],
            ["material_versions.id", "material_versions.manager_id", "material_versions.logical_material_id"],
        ),
        sa.CheckConstraint(
            "verification_status IN ('pending_verification', 'valid', 'expired', 'disabled')",
            name="ck_material_version_status",
        ),
    )
    op.create_index("ix_material_version_states_manager_id", "material_version_states", ["manager_id"])
    op.create_index("ix_material_version_states_logical_material_id", "material_version_states", ["logical_material_id"])
    op.create_table(
        "material_scopes",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manager_id", sa.String(36), nullable=False),
        sa.Column("logical_material_id", sa.String(36), nullable=False),
        sa.Column("scope_type", sa.String(20), nullable=False),
        sa.Column("scope_id", sa.String(100), nullable=False),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.ForeignKeyConstraint(
            ["logical_material_id", "manager_id"],
            ["logical_materials.id", "logical_materials.manager_id"],
        ),
        sa.UniqueConstraint("logical_material_id", "scope_type", "scope_id"),
        sa.CheckConstraint(
            "scope_type IN ('manager', 'product', 'investor', 'account', 'business')",
            name="ck_material_scope_type",
        ),
    )
    op.create_index("ix_material_scopes_manager_id", "material_scopes", ["manager_id"])
    op.create_index("ix_material_scopes_logical_material_id", "material_scopes", ["logical_material_id"])

    bind = op.get_bind()
    documents = bind.execute(
        sa.text(
            """
            SELECT d.id, d.manager_id, d.filename, d.source, d.uploader_id, d.received_at,
                   d.product_id, m.title, m.material_type, m.sensitivity
            FROM documents d
            LEFT JOIN document_materials m ON m.document_id = d.id
            WHERE d.media_type <> 'message/rfc822' AND lower(d.filename) NOT LIKE '%.eml'
            ORDER BY d.received_at, d.id
            """
        )
    ).mappings().all()
    logical_rows = []
    version_rows = []
    state_rows = []
    scope_rows = []
    for document in documents:
        logical_id = _id()
        version_id = _id()
        timestamp = document["received_at"]
        logical_rows.append(
            {
                "id": logical_id,
                "manager_id": document["manager_id"],
                "canonical_name": document["title"] or document["filename"],
                "material_type": document["material_type"],
                "sensitivity": document["sensitivity"] or "standard",
                "created_by": document["uploader_id"],
                "created_at": timestamp,
                "updated_at": timestamp,
                "revision": 1,
            }
        )
        version_rows.append(
            {
                "id": version_id,
                "manager_id": document["manager_id"],
                "logical_material_id": logical_id,
                "document_id": document["id"],
                "version_no": 1,
                "source_type": document["source"] or "migration",
                "supersedes_version_id": None,
                "created_by": document["uploader_id"],
                "created_at": timestamp,
            }
        )
        state_rows.append(
            {
                "version_id": version_id,
                "manager_id": document["manager_id"],
                "logical_material_id": logical_id,
                "valid_from": None,
                "valid_until": None,
                "verification_status": "pending_verification",
                "verified_by": None,
                "verified_at": None,
                "updated_at": timestamp,
                "revision": 1,
            }
        )
        product_ids = set(
            bind.execute(
                sa.text("SELECT product_id FROM document_material_products WHERE document_id=:id"),
                {"id": document["id"]},
            ).scalars()
        )
        if document["product_id"]:
            product_ids.add(document["product_id"])
        investor_ids = set(
            bind.execute(
                sa.text("SELECT investor_id FROM document_material_investors WHERE document_id=:id"),
                {"id": document["id"]},
            ).scalars()
        )
        scopes = [("product", item) for item in sorted(product_ids)]
        scopes.extend(("investor", item) for item in sorted(investor_ids))
        if not scopes:
            scopes.append(("manager", document["manager_id"]))
        for scope_type, scope_id in scopes:
            scope_rows.append(
                {
                    "id": _id(),
                    "manager_id": document["manager_id"],
                    "logical_material_id": logical_id,
                    "scope_type": scope_type,
                    "scope_id": scope_id,
                    "created_by": document["uploader_id"],
                    "created_at": timestamp,
                }
            )

    if logical_rows:
        logical = sa.table("logical_materials", *[sa.column(key) for key in logical_rows[0]])
        versions = sa.table("material_versions", *[sa.column(key) for key in version_rows[0]])
        states = sa.table("material_version_states", *[sa.column(key) for key in state_rows[0]])
        bind.execute(logical.insert(), logical_rows)
        bind.execute(versions.insert(), version_rows)
        bind.execute(states.insert(), state_rows)
        if scope_rows:
            scopes = sa.table("material_scopes", *[sa.column(key) for key in scope_rows[0]])
            bind.execute(scopes.insert(), scope_rows)

    if bind.dialect.name == "postgresql":
        bind.execute(sa.text(
            "CREATE TRIGGER material_versions_immutable BEFORE UPDATE OR DELETE ON material_versions "
            "FOR EACH ROW EXECUTE FUNCTION reject_evidence_mutation()"
        ))
    elif bind.dialect.name == "sqlite":
        for action in ("UPDATE", "DELETE"):
            bind.execute(sa.text(
                f"CREATE TRIGGER material_versions_no_{action.lower()} BEFORE {action} ON material_versions "
                "BEGIN SELECT RAISE(ABORT, 'append-only evidence'); END"
            ))


def downgrade():
    raise RuntimeError("逻辑资料、历史版本和适用范围不可通过回滚删除；请使用验证过的备份")
