import os
from pathlib import Path
from urllib.parse import urlencode
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text


def insert_legacy_product(session, product_id, manager_id, code, name):
    # Historical schemas must not be seeded through today's ORM columns.
    session.execute(text("""INSERT INTO products
        (id,manager_id,code,name,currency,strategy,expected,frequency,weekday,cutoff,created_at,operations_revision)
        VALUES (:id,:manager,:code,:name,'CNY','',true,'daily',4,'15:00','2026-01-01',1)"""),
        {"id": product_id, "manager": manager_id, "code": code, "name": name})


def test_initial_migration_and_append_only_guards(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path}/migration.db"
    monkeypatch.setenv("DATABASE_URL", url)
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(config, "head")
    command.upgrade(config, "head")  # no duplicate triggers on repeat upgrade
    command.check(config)
    engine = create_engine(url)
    tables = inspect(engine).get_table_names()
    assert {
        "effective_nav",
        "product_code_aliases",
        "nav_records",
        "audit_events",
        "documents",
        "library_entries",
        "library_info",
        "parse_jobs",
        "validation_rules",
        "product_filings",
        "mail_items",
        "mail_item_products",
        "mail_actions",
        "document_materials",
        "document_material_products",
        "document_material_investors",
        "investors",
        "investor_products",
        "investor_bank_accounts",
        "investor_bank_account_products",
        "investor_share_events",
        "investor_position_snapshots",
        "logical_materials",
        "material_versions",
        "material_version_states",
        "material_scopes",
        "material_baskets",
        "material_basket_items",
        "material_exports",
        "business_matters",
        "business_matter_documents",
        "business_matter_mails",
        "business_matter_share_events",
        "business_matter_timeline",
        "business_matter_packages",
        "mail_attachment_routes",
        "mail_attachment_candidates",
        "mail_attachment_decisions",
        "mail_match_rules",
        "custodian_institutions",
        "account_opening_templates",
        "account_opening_template_items",
        "account_opening_batches",
        "account_opening_batch_items",
        "account_opening_packages",
        "custodian_feedback",
        "product_operation_rule_versions",
        "product_operation_exceptions",
        "operation_work_items",
    } <= set(tables)
    with engine.connect() as c:
        triggers = (
            c.execute(text("SELECT name FROM sqlite_master WHERE type='trigger'"))
            .scalars()
            .all()
        )
        assert len(triggers) == 42
        assert {f"{name}_no_{verb}" for name in ("report_plans","report_indices","publication_artifacts")
                for verb in ("update", "delete")} <= set(triggers)
        assert {"report_metric_definitions_no_update", "report_metric_definitions_no_delete",
                "report_metric_events_no_update", "report_metric_events_no_delete"} <= set(triggers)
        assert {"weekly_report_template_versions_no_update", "weekly_report_template_versions_no_delete",
                "weekly_report_creations_no_update", "weekly_report_creations_no_delete"} <= set(triggers)
        assert {"weekly_report_versions_no_update", "weekly_report_versions_no_delete",
                "weekly_report_exports_no_update", "weekly_report_exports_no_delete"} <= set(triggers)
        assert {"nav_sources_no_update", "nav_sources_no_delete"} <= set(triggers)
        assert {"opening_folder_exports_no_update", "opening_folder_exports_no_delete"} <= set(triggers)
    assert {
        "host",
        "port",
        "tls",
        "username",
        "credential_ciphertext",
        "all_folders",
        "send_id",
    } <= {column["name"] for column in inspect(engine).get_columns("mailboxes")}
    assert "folder" in {
        column["name"] for column in inspect(engine).get_columns("mail_receipts")
    }
    assert any(
        set(constraint["column_names"])
        == {"mailbox_id", "folder", "uid_validity", "message_uid"}
        for constraint in inspect(engine).get_unique_constraints("mail_receipts")
    )
    assert {
        "lifecycle_status",
        "lifecycle_date",
        "lifecycle_reason",
        "lifecycle_updated_at",
        "lifecycle_updated_by",
    } <= {column["name"] for column in inspect(engine).get_columns("products")}
    material_columns = inspect(engine).get_columns("document_materials")
    assert {"sensitivity", "material_type", "organization_source"} <= {
        column["name"]
        for column in material_columns
    }
    assert next(
        column for column in material_columns if column["name"] == "confirmed_by"
    )["nullable"]
    assert {
        "suitability_class",
        "certificate_number_ciphertext",
        "certificate_number_masked",
        "risk_level",
        "qualified_material_status",
        "profile_source_document_id",
    } <= {column["name"] for column in inspect(engine).get_columns("investors")}
    assert {
        "operation_rule_version_id", "expected_confirmation_date",
        "expected_payment_date", "operation_rule_note",
    } <= {column["name"] for column in inspect(engine).get_columns("business_matters")}
    engine.dispose()


def test_postgresql_migration_reaches_material_organization(monkeypatch):
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("requires the dedicated PostgreSQL test database")
    if not url.endswith("/xuchuan_test"):
        raise ValueError("Tests require the dedicated xuchuan_test database")
    schema = "migration_" + uuid4().hex
    control = create_engine(url)
    try:
        with control.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        scoped_url = url + "?" + urlencode({"options": f"-csearch_path={schema}"})
        monkeypatch.setenv("DATABASE_URL", scoped_url)
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        command.upgrade(config, "head")
        command.check(config)
        engine = create_engine(scoped_url)
        try:
            tables = set(inspect(engine).get_table_names())
            assert {
                "document_materials",
                "document_material_products",
                "document_material_investors",
                "investors",
                "investor_products",
                "investor_bank_accounts",
                "investor_bank_account_products",
                "investor_share_events",
                "investor_position_snapshots",
                "logical_materials",
                "material_versions",
                "material_version_states",
                "material_scopes",
                "material_baskets",
                "material_basket_items",
                "material_exports",
                "business_matters",
                "business_matter_documents",
                "business_matter_mails",
                "business_matter_share_events",
                "business_matter_timeline",
                "business_matter_packages",
                "mail_attachment_routes",
                "mail_attachment_candidates",
                "mail_attachment_decisions",
                "mail_match_rules",
                "custodian_institutions",
                "account_opening_templates",
                "account_opening_template_items",
                "account_opening_batches",
                "account_opening_batch_items",
                "account_opening_packages",
                "custodian_feedback",
                "product_operation_rule_versions",
                "product_operation_exceptions",
                "operation_work_items",
            } <= tables
        finally:
            engine.dispose()
    finally:
        with control.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        control.dispose()


def test_product_operations_upgrade_preserves_existing_products(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path}/operations-upgrade.db"
    monkeypatch.setenv("DATABASE_URL", url)
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(config, "0011")
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO groups(id,name) VALUES ('group','existing')"))
        connection.execute(text("INSERT INTO managers(id,group_id,name) VALUES ('manager','group','existing')"))
        connection.execute(text("""INSERT INTO products(id,manager_id,code,name,currency,strategy,
            expected,frequency,weekday,cutoff,created_at) VALUES
            ('product','manager','KEEP001','原有产品','CNY','原有策略',1,'daily',4,'15:00','2026-09-01')"""))
    command.upgrade(config, "head")
    with engine.connect() as connection:
        item = connection.execute(text("SELECT * FROM products WHERE id='product'")).mappings().one()
        assert item['name'] == '原有产品'
        assert item['strategy'] == '原有策略'
        assert item['frequency'] == 'daily'
        assert item['custodian_url'] is None
        assert item['next_open_date'] is None
        assert item['operations_revision'] == 1
    engine.dispose()


def test_reusable_material_upgrade_backfills_originals_without_changing_documents(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path}/material-upgrade.db"
    monkeypatch.setenv("DATABASE_URL", url)
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(config, "0012")
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO groups(id,name) VALUES ('group','existing')"))
        connection.execute(text("INSERT INTO managers(id,group_id,name) VALUES ('manager','group','existing')"))
        connection.execute(text("""INSERT INTO users(id,email,name,password_hash,active,created_at)
            VALUES ('user','migration@test.invalid','migration','unused',1,'2026-09-01')"""))
        connection.execute(text("""INSERT INTO products(id,manager_id,code,name,currency,strategy,
            expected,frequency,weekday,cutoff,created_at,operations_revision) VALUES
            ('product','manager','KEEP-MAT','原有产品','CNY','',1,'daily',4,'15:00','2026-09-01',1)"""))
        connection.execute(text("""INSERT INTO documents(id,manager_id,product_id,filename,sha256,storage_key,
            size,media_type,source,uploader_id,parent_id,received_at,metadata_json) VALUES
            ('document','manager','product','原有合同.pdf',:sha,'manager/aa/hash',8,
             'application/octet-stream','upload','user',NULL,'2026-09-02','{}')"""), {"sha": "a" * 64})
        connection.execute(text("""INSERT INTO document_materials(document_id,manager_id,category,material_type,
            title,business_date,period_start,period_end,notes,sensitivity,status,organization_source,
            confirmed_by,confirmed_at,created_at,updated_at,revision) VALUES
            ('document','manager','contract','contract','原有逻辑名',NULL,NULL,NULL,'',
             'standard','organized','manual','user','2026-09-02','2026-09-02','2026-09-02',2)"""))
        connection.execute(text("""INSERT INTO document_material_products(id,manager_id,document_id,product_id,created_at)
            VALUES ('link','manager','document','product','2026-09-02')"""))
    command.upgrade(config, "head")
    with engine.connect() as connection:
        document = connection.execute(text("SELECT * FROM documents WHERE id='document'")).mappings().one()
        logical = connection.execute(text("SELECT * FROM logical_materials")).mappings().one()
        version = connection.execute(text("SELECT * FROM material_versions")).mappings().one()
        state = connection.execute(text("SELECT * FROM material_version_states")).mappings().one()
        scope = connection.execute(text("SELECT * FROM material_scopes")).mappings().one()
        assert document["filename"] == "原有合同.pdf"
        assert document["sha256"] == "a" * 64
        assert logical["canonical_name"] == "原有逻辑名"
        assert logical["material_type"] == "contract"
        assert version["document_id"] == "document"
        assert version["version_no"] == 1
        assert state["verification_status"] == "pending_verification"
        assert (scope["scope_type"], scope["scope_id"]) == ("product", "product")
    engine.dispose()


def test_mail_reopen_migration_preserves_decisions_and_guards(tmp_path, monkeypatch):
    from sqlalchemy.orm import Session
    from sqlalchemy.exc import DatabaseError
    from app.models import Group, Manager, User, Document, MailItem, MailAttachmentRoute, MailAttachmentDecision, MailMatchRule

    url = f"sqlite:///{tmp_path}/mail-reopen.db"
    monkeypatch.setenv("DATABASE_URL", url)
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(config, "0019")
    engine = create_engine(url)
    with Session(engine) as session, session.begin():
        group = Group(name="迁移测试集团")
        session.add(group); session.flush()
        manager = Manager(group_id=group.id, name="迁移测试管理人")
        user = User(email="migration@test.invalid", name="测试", password_hash="unused")
        session.add_all([manager, user]); session.flush()
        doc = Document(manager_id=manager.id, filename="通知.pdf", sha256="a" * 64,
                       storage_key="test-only", size=1, media_type="application/pdf", source="test")
        session.add(doc); session.flush()
        mail = MailItem(manager_id=manager.id, document_id=doc.id, category="unknown", title="测试", sender="test@example.invalid",
                        handling_mode="pending", priority="normal", classification_source="rule", confidence=0, status="pending")
        session.add(mail); session.flush()
        route = MailAttachmentRoute(manager_id=manager.id, document_id=doc.id, mail_item_id=mail.id, category="ordinary_notice")
        session.add(route); session.flush()
        decision = MailAttachmentDecision(manager_id=manager.id, route_id=route.id, decision="dismissed", actor_id=user.id, reason="既有决定")
        session.add(decision); session.flush()
        rule = MailMatchRule(manager_id=manager.id, filename_token="通知", category="ordinary_notice",
                             created_from_decision_id=decision.id, created_by=user.id)
        session.add(rule); session.flush()
        manager_id, route_id, user_id, decision_id = manager.id, route.id, user.id, decision.id
    with engine.connect() as connection:
        before = connection.execute(text("SELECT * FROM mail_attachment_decisions")).all()
    command.upgrade(config, "head")
    command.upgrade(config, "head")
    command.check(config)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT * FROM mail_attachment_decisions")).all() == before
        assert not connection.execute(text("PRAGMA foreign_key_check")).all()
        assert connection.execute(text("SELECT created_from_decision_id FROM mail_match_rules")).scalar_one() == decision_id
    with Session(engine) as session, session.begin():
        session.add(MailAttachmentDecision(manager_id=manager_id, route_id=route_id, decision="reopened", actor_id=user_id, reason="恢复"))
    for statement in ["UPDATE mail_attachment_decisions SET reason='changed'", "DELETE FROM mail_attachment_decisions"]:
        with pytest.raises(DatabaseError), engine.begin() as connection:
            connection.execute(text(statement))
    engine.dispose()


def test_simple_workflow_migration_preserves_business_history(tmp_path, monkeypatch):
    from sqlalchemy import MetaData, Table
    from sqlalchemy.orm import Session
    from app.models import Group, Manager, User, Product, Investor

    url = f"sqlite:///{tmp_path}/simple-workflows.db"
    monkeypatch.setenv("DATABASE_URL", url)
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(config, "0020")
    engine = create_engine(url)
    with Session(engine) as session, session.begin():
        group = Group(name="迁移测试")
        user = User(email="simple@test.invalid", name="测试", password_hash="unused")
        session.add_all([group, user]); session.flush()
        manager = Manager(group_id=group.id, name="迁移测试")
        session.add(manager); session.flush()
        product_id = str(uuid4())
        insert_legacy_product(session, product_id, manager.id, "KEEP", "原有产品")
        investor = Investor(manager_id=manager.id, display_name="虚构投资者", investor_type="individual", source="manual", status="confirmed", created_by=user.id)
        session.add(investor); session.flush()
        table = Table("business_matters", MetaData(), autoload_with=session.connection())
        for status in ("draft", "completed", "withdrawn"):
            session.execute(table.insert().values(id=status, manager_id=manager.id, product_id=product_id,
                investor_id=investor.id, business_type="redemption", status=status, confirmation_date="2026-10-01",
                confirmed_amount="120.00", notes="原备注", exception_explanation="", operation_rule_note="旧规则",
                created_by=user.id, updated_by=user.id, created_at="2026-10-01", updated_at="2026-10-01", revision=3))
    with engine.connect() as connection:
        before = [dict(row) for row in connection.execute(text("SELECT * FROM business_matters ORDER BY id")).mappings()]
    command.upgrade(config, "head")
    command.check(config)
    with engine.connect() as connection:
        after = [dict(row) for row in connection.execute(text("SELECT * FROM business_matters ORDER BY id")).mappings()]
        for old, new in zip(before, after):
            assert new.pop("work_status") == {"draft":"pending", "completed":"completed", "withdrawn":"cancelled"}[old["status"]]
            assert new == old
        assert not connection.execute(text("PRAGMA foreign_key_check")).all()
    engine.dispose()


def test_publication_start_upgrade_preserves_legacy_job(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path}/migration.db"
    monkeypatch.setenv("DATABASE_URL", url)
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(config, "0038")
    engine = create_engine(url)
    with engine.begin() as c:
        # Revision 0035 imports the current ORM. Recreate a pre-change install.
        c.execute(text("ALTER TABLE publication_jobs DROP COLUMN start_date"))
        c.execute(text("""INSERT INTO publication_jobs
            (id, manager_id, plan_revision, report_date, period, layout, shares, title, batch_id,
             identity, state, message, attempts, next_at, created_by, created_at)
            VALUES ('j', 'm', 1, '2026-12-04', 'weekly', 'classic', '["s"]', '原周报', 'b',
                    'original', 'queued', '', 0, '2026-12-04', 'u', '2026-12-04')"""))
    command.upgrade(config, "head")
    command.check(config)
    with engine.connect() as c:
        assert c.execute(text(
            "SELECT id, identity, report_date, start_date, state FROM publication_jobs"
        )).one() == ("j", "original", "2026-12-04", None, "queued")
    engine.dispose()


def test_info_order_upgrade_keeps_existing_entries(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path}/migration.db"
    monkeypatch.setenv("DATABASE_URL", url)
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(config, "0037")
    engine = create_engine(url)
    with engine.begin() as c:
        c.execute(text("INSERT INTO groups (id, name) VALUES ('g', 'group')"))
        c.execute(text("INSERT INTO managers (id, group_id, name) VALUES ('m', 'g', 'manager')"))
        c.execute(text("""INSERT INTO library_info (id, manager_id, name, value, created_at, revision) VALUES
            ('b', 'm', '编码', '0012', '2026-01-01', 2), ('a', 'm', '地址', '第一行', '2026-01-02', 1)"""))
    command.upgrade(config, "head")
    with engine.connect() as c:
        rows = c.execute(text("""SELECT id, name, value, revision, position FROM library_info
            ORDER BY position NULLS LAST, created_at, id""")).all()
        assert rows == [('b', '编码', '0012', 2, None), ('a', '地址', '第一行', 1, None)]
    engine.dispose()


def test_postgresql_0021_to_position_jobs_preserves_existing_facts(monkeypatch):
    from sqlalchemy.orm import Session
    from app.models import Group, Manager, User, Membership, Product, ShareClass, Investor, Document, MailItem, InvestorPositionSnapshot, AuditEvent
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("requires the dedicated PostgreSQL test database")
    if not url.endswith("/xuchuan_test"):
        raise ValueError("Tests require the dedicated xuchuan_test database")
    schema = "migration_" + uuid4().hex
    control = create_engine(url)
    with control.begin() as c:
        c.execute(text(f'CREATE SCHEMA "{schema}"'))
    scoped_url = url + "?" + urlencode({"options": f"-csearch_path={schema}"})
    engine = create_engine(scoped_url)
    try:
        monkeypatch.setenv("DATABASE_URL", scoped_url)
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        command.upgrade(config, "0021")
        with Session(engine) as db, db.begin():
            db.add(Group(id="g", name="old group")); db.flush()
            db.add(Manager(id="m", group_id="g", name="old manager"))
            db.add(User(id="u", email="qa@invalid", name="qa", password_hash="not-a-login")); db.flush()
            db.add(Membership(user_id="u", manager_id="m", roles=["operator"]))
            insert_legacy_product(db, "p", "m", "OLD", "old product")
            db.add(Investor(id="i", manager_id="m", investor_type="individual", display_name="old investor", created_by="u")); db.flush()
            db.add(ShareClass(id="s", manager_id="m", product_id="p", name="总"))
            db.add(Document(id="doc", manager_id="m", filename="old.xlsx", sha256="a"*64, storage_key="untouched/original", size=20, media_type="application/octet-stream", source="email_attachment")); db.flush()
            db.add(InvestorPositionSnapshot(id="snapshot", manager_id="m", product_id="p", share_id="s", investor_id="i", as_of_date="2026-01-01", units="123.456789", source_document_id="doc", created_by="u"))
            db.add(AuditEvent(id="audit", manager_id="m", actor_id="u", action="legacy.test", object_id="doc", details={"keep":"history"}))
        with engine.connect() as c:
            before = {table: list(c.execute(text(f"SELECT * FROM {table} ORDER BY id")).mappings()) for table in ("documents", "investor_position_snapshots", "audit_events")}
        command.upgrade(config, "head")
        command.check(config)
        with engine.connect() as c:
            assert c.scalar(text("SELECT version_num FROM alembic_version")) == "0039"
            assert c.scalar(text("SELECT count(*) FROM library_info")) == 0
            assert c.scalar(text("SELECT count(*) FROM position_import_jobs")) == 0
            for table, records in before.items():
                assert list(c.execute(text(f"SELECT * FROM {table} ORDER BY id")).mappings()) == records
    finally:
        engine.dispose()
        with control.begin() as c:
            c.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        control.dispose()
