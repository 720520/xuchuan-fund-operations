"""Operational list costs, permissions and accounting invariants."""
from datetime import date, timedelta

from sqlalchemy import select, update

from app.material_versions import ensure_foundation
from app.models import (
    AuditEvent, BusinessMatter, BusinessMatterDocument, EffectiveNav, InvestorBankAccount,
    NavRecord, OpeningFolder, OperationWorkItem, Product, ProductGrant, ReceiptExpectation,
)
from app.operation_rules import local_today
from app.receipts import check_receipts
from conftest import login, product
from test_business_matters import setup_business
from test_read_batch import document, queries
from test_receipts import at


def test_scope_is_applied_before_calendar_counts_and_paging(env):
    app, client, ids = env
    login(client)
    visible = product(client, ids["a"])
    hidden = product(client, ids["a"], "OTHER")
    today = local_today().isoformat()
    base = f"/api/managers/{ids['a']}"
    with app.state.factory.begin() as db:
        db.add(ProductGrant(user_id=ids["fund"], product_id=visible["id"]))
        for i in range(46):
            p = visible if i >= 5 else hidden
            db.add(OperationWorkItem(
                manager_id=ids["a"], product_id=p["id"], kind="rule_confirmation",
                title=f"安排 {i}", status="open", dedup_key=f"work-{i}",
                business_date=today, due_at=f"{today}T10:{i:02d}+08:00",
                target_type="product", target_id=p["id"],
            ))
    login(client, "fund")
    response = client.get(f"{base}/calendar?month={today[:7]}&include_work=true").json()
    assert sum(day["work_count"] for day in response["days"]) == 41
    with queries(app.state.engine) as sql:
        rows = client.get(f"{base}/operation-work-items?business_date={today}&limit=41").json()
    assert len(rows) == 41 and rows[0]["title"] == "安排 5"
    assert {row["product_id"] for row in rows} == {visible["id"]}
    assert len(sql) < 14
    pages = []
    for offset in (0, 20, 40):
        with queries(app.state.engine) as sql:
            result = client.get(f"{base}/operations-workbench?group=today&offset={offset}").json()
        assert result["counts"]["today"] == 41
        assert result["truncated"]["today"] is (offset != 40)
        pages.extend(result["groups"]["today"])
        assert len(sql) < 15
    assert [v["id"] for v in pages] == [v["id"] for v in rows]
    assert client.get(f"{base}/calendar?month=2099-01").status_code == 422
    unknown = client.get(f"{base}/calendar?month=2099-01&include_work=true").json()
    assert not unknown["trading_calendar_available"]
    assert len(unknown["days"]) == 31
    assert all(day["trading_day"] is None for day in unknown["days"])


def test_duplicate_evidence_outside_page_and_atomic_completion(env):
    app, client, ids = env
    login(client)
    p, investor = setup_business(client, ids)
    base = f"/api/managers/{ids['a']}"
    with app.state.factory.begin() as db:
        doc = document(db, ids["a"])
        for i in range(31):
            matter = BusinessMatter(
                manager_id=ids["a"], product_id=p["id"], investor_id=investor["id"],
                share_id=p["shares"][0]["id"], business_type="purchase", external_business_ref="DUP",
                created_by=ids["ops"], updated_by=ids["ops"], requested_amount=100, confirmed_amount=99,
            )
            db.add(matter)
            db.flush()
            db.add(BusinessMatterDocument(
                manager_id=ids["a"], business_matter_id=matter.id, document_id=doc.id,
                evidence_role="confirmation", created_by=ids["ops"],
            ))
    with queries(app.state.engine) as sql:
        page = client.get(f"{base}/business-matters?paginated=true&limit=25").json()
    assert len(page["items"]) == 25 and len(sql) < 22
    first = page["items"][0]
    url = f"/api/business-matters/{first['id']}"
    detail = client.get(url).json()
    assert first["warnings"] == detail["warnings"]
    alerts = {v["code"]: v for v in first["warnings"]}
    for code in ("duplicate_external_ref", "duplicate_confirmation_document"):
        assert len(alerts[code]["related_ids"]) == 30
        assert first["id"] not in alerts[code]["related_ids"]
    assert "amount_mismatch" in alerts
    payload = {"work_status": "completed", "revision": first["revision"], "exception_explanation": "  "}
    assert client.put(url + "/work-status", json=payload).status_code == 422
    payload["exception_explanation"] = "  已核实差额并记录重复原因  "
    result = client.put(url + "/work-status", json=payload).json()
    assert result["exception_explanation"] == payload["exception_explanation"].strip()
    assert result["work_status"] == "completed" and result["status"] == detail["status"]
    assert result["revision"] == first["revision"] + 1
    assert {entry["event_type"] for entry in result["timeline"]} == {"fields_updated", "work_status_changed"}
    assert client.put(url + "/work-status", json=payload).status_code == 409
    reopened = client.put(url + "/work-status", json={
        "work_status": "pending", "revision": result["revision"],
    }).json()
    payload["revision"] = reopened["revision"]
    assert client.put(url + "/work-status", json=payload).status_code == 422
    audit = client.get(f"{base}/audit?object_id={first['id']}").json()
    assert {event["object_id"] for event in audit} == {first["id"]}
    assert {event["action"] for event in audit} == {"business_matter.updated", "business_matter.work_status_changed"}


def test_nav_history_keeps_non_effective_versions_and_actor(env):
    app, client, ids = env
    login(client)
    p = product(client, ids["a"])
    share = p["shares"][0]["id"]
    with app.state.factory.begin() as db:
        records = [NavRecord(
            manager_id=ids["a"], product_id=p["id"], share_id=share,
            valuation_date=(date(2026, 10, 30) - timedelta(days=i)).isoformat(),
            unit_nav=1, source="manual", actor_id=ids["ops"],
        ) for i in range(40)]
        old = NavRecord(manager_id=ids["a"], product_id=p["id"], share_id=share,
                        valuation_date=records[0].valuation_date, unit_nav=2, source="manual", actor_id=ids["ops"])
        db.add_all([old, *records])
        db.flush()
        old_id, current_id = old.id, records[0].id
        db.add_all(EffectiveNav(manager_id=ids["a"], share_id=share, valuation_date=r.valuation_date,
                                record_id=r.id, reversal=r.id == current_id) for r in records)
    with queries(app.state.engine) as sql:
        result = client.get(f"/api/products/{p['id']}/nav?share_id={share}").json()
    versions = {v["id"]: v for v in result["versions"]}
    assert len(versions) == 41 and len(result["effective"]) == 40 and len(sql) < 15
    assert {v["actor_name"] for v in versions.values()} == {"ops"}
    assert versions[current_id]["effective"] and versions[current_id]["reversal"]
    assert not versions[old_id]["effective"] and not versions[old_id]["reversal"]


def test_originals_folders_and_bank_accounts_are_batched(env):
    app, client, ids = env
    login(client)
    p, investor = setup_business(client, ids)
    other = product(client, ids["a"], "OTHER")
    base = f"/api/managers/{ids['a']}"
    with app.state.factory.begin() as db:
        for i in range(30):
            doc = document(db, ids["a"], product_id=[p["id"], other["id"], None][i % 3])
            ensure_foundation(db, doc)
            db.add(OpeningFolder(manager_id=ids["a"], product_id=p["id"], title=f"资料 {i}",
                                 document_ids=[doc.id], created_by=ids["ops"]))
            db.add(InvestorBankAccount(
                manager_id=ids["a"], investor_id=investor["id"], created_by=ids["ops"],
                account_name="测试", bank_name="银行", account_number_ciphertext="must-never-be-returned",
                account_number_masked="****1234",
            ))
    with queries(app.state.engine) as sql:
        result = client.get(f"{base}/documents?paginated=true&receipt_product_id={p['id']}").json()
    assert len(sql) < 27 and result["total"] == len(result["items"]) == 20
    assert all(v["version_count"] == 1 and v["material_version_id"] for v in result["items"])
    with queries(app.state.engine) as sql:
        folders = client.get(f"{base}/opening-folders").json()
    assert len(folders) == 30 and len(sql) < 18
    assert all(folder["documents"][0]["id"] == folder["document_ids"][0] for folder in folders)
    with queries(app.state.engine) as sql:
        response = client.get(f"{base}/investors")
    accounts = response.json()[0]["bank_accounts"]
    assert len(accounts) == 30 and len(sql) < 18
    assert "must-never-be-returned" not in response.text
    assert all(account["account_number_masked"] == "****1234" for account in accounts)


def test_received_and_cancelled_expectations_skip_repeat_scheduling(env):
    app, client, ids = env
    login(client)
    for i in range(5):
        product(client, ids["a"], code=f"QA{i}", shares=["A", "B", "C"])
    day = date(2026, 9, 3)
    instant = at("2026-09-04", "11:00")
    with app.state.factory.begin() as db:
        db.execute(update(Product).values(frequency="daily", expected=True))
        assert check_receipts(db, ids["a"], day, instant) == 15
        rows = list(db.scalars(select(ReceiptExpectation)))
        rows[0].cancelled = True
        for row in rows[1:]:
            row.received_at = instant.isoformat()
    with app.state.factory.begin() as db:
        with queries(app.state.engine) as sql:
            assert check_receipts(db, ids["a"], day, instant) == 0
        assert len(sql) < 9 and not any("FOR UPDATE" in query for query in sql)
        assert len(list(db.scalars(select(ReceiptExpectation)))) == 15
        assert not list(db.scalars(select(AuditEvent).where(AuditEvent.action == "receipt.late")))
