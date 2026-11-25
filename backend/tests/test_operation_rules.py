from datetime import date

from sqlalchemy import select

from app.models import AuditEvent, OperationWorkItem, ProductOperationRuleVersion
from app.operation_rules import calculate_opening_dates, local_today
from conftest import login, product


def fixed(mode="weekly", **changes):
    return {
        "mode": mode,
        "weekdays": [0] if mode in {"weekly", "monthly_nth_weekday"} else [],
        "nth": 2 if mode == "monthly_nth_weekday" else None,
        "quarter_month": 1 if mode == "quarterly_first_n_trading_days" else None,
        "business_days": 2 if mode == "quarterly_first_n_trading_days" else None,
        "holiday_policy": "postpone",
        "same_week_only": True,
        "cutoff": "15:00",
        **changes,
    }


def rule_payload(**changes):
    return {
        "effective_from": "2026-09-01",
        "share_class_ids": [],
        "custodian_name": "测试托管行",
        "registrar_name": "测试登记机构",
        "administrator_name": "测试行政服务机构",
        "closed_ended": False,
        "closed_period_end": None,
        "subscription_rule": fixed("weekly", weekdays=[0]),
        "redemption_rule": fixed("monthly_nth_weekday", weekdays=[2], nth=2),
        "subscription_confirm_offset": 1,
        "subscription_confirm_basis": "trading_day",
        "redemption_confirm_offset": 2,
        "redemption_confirm_basis": "trading_day",
        "redemption_payment_offset": 5,
        "redemption_payment_basis": "trading_day",
        "nav_frequency": "daily",
        "disclosure_frequency": "quarterly",
        "disclosure_months": [3, 6, 9, 12],
        "disclosure_day": 20,
        "term_end": "2026-12-31",
        "source_document_id": None,
        "source_page": "第 12 页",
        "source_note": "根据基金合同开放日和确认、付款条款录入",
        **changes,
    }


def test_fixed_rule_algorithms_fail_closed_outside_verified_calendar():
    weekly, errors = calculate_opening_dates(
        fixed("weekly", weekdays=[0]), date(2026, 9, 21), date(2026, 9, 30)
    )
    assert weekly == [date(2026, 9, 21), date(2026, 9, 28)]
    assert not errors
    monthly, errors = calculate_opening_dates(
        fixed("monthly_nth_weekday", weekdays=[2], nth=2),
        date(2026, 9, 1), date(2026, 10, 31),
    )
    assert monthly == [date(2026, 9, 9), date(2026, 10, 14)]
    assert not errors
    quarterly, errors = calculate_opening_dates(
        fixed("quarterly_first_n_trading_days"), date(2026, 10, 1), date(2026, 10, 31)
    )
    assert quarterly == [date(2026, 10, 8), date(2026, 10, 9)]
    assert not errors
    future, errors = calculate_opening_dates(
        fixed("weekly"), date(2027, 1, 1), date(2027, 1, 31)
    )
    assert future == [] and errors


def test_versioned_rule_exception_permissions_and_single_person_completion(env):
    app, client, ids = env
    login(client)
    owned = product(client, ids["a"], "OPS-RULE", ["A", "B"])
    payload = rule_payload(share_class_ids=[share["id"] for share in owned["shares"]])
    created = client.post(f"/api/products/{owned['id']}/operation-rules", json=payload)
    assert created.status_code == 201, created.text
    first = created.json()
    assert first["version_no"] == 1
    assert first["generated_items"] > 0

    listing = client.get(f"/api/products/{owned['id']}/operation-rules")
    assert listing.status_code == 200
    assert listing.json()["versions"][0]["redemption_rule"]["mode"] == "monthly_nth_weekday"

    exception = client.post(f"/api/products/{owned['id']}/operation-exceptions", json={
        "event_date": "2026-10-20", "business_type": "redemption", "action": "open",
        "cutoff": "14:00", "note": "补充协议临时开放", "source_document_id": None,
    })
    assert exception.status_code == 201, exception.text
    assert exception.json()["affected_items"] == 3

    items = client.get(f"/api/managers/{ids['a']}/operation-work-items?month=2026-10").json()
    temporary = [item for item in items if item["exception_id"] == exception.json()["id"]]
    assert {item["kind"] for item in temporary} == {
        "redemption_open", "redemption_confirm_due", "redemption_payment_due"
    }
    item = temporary[0]
    completed = client.put(f"/api/operation-work-items/{item['id']}", json={
        "revision": item["revision"], "status": "completed", "waiting_on": None,
        "reason": "已根据当日业务完成",
    })
    assert completed.status_code == 200, completed.text
    assert completed.json()["completed_by"] == ids["ops"]

    second = client.post(f"/api/products/{owned['id']}/operation-rules", json=rule_payload(
        effective_from="2026-11-01", subscription_rule=fixed("manual"),
        source_note="补充协议自 11 月起取消固定申购开放",
    ))
    assert second.status_code == 201, second.text
    with app.state.factory() as session:
        versions = list(session.scalars(select(ProductOperationRuleVersion).where(
            ProductOperationRuleVersion.product_id == owned["id"]
        ).order_by(ProductOperationRuleVersion.version_no)))
        assert [(rule.status, rule.effective_to) for rule in versions] == [
            ("superseded", "2026-10-31"), ("active", None)
        ]
        actions = {event.action for event in session.scalars(select(AuditEvent).where(
            AuditEvent.manager_id == ids["a"]
        ))}
        assert {"product_operation.rule_version_created", "product_operation.exception_created", "operation_work_item.status_updated"} <= actions

    login(client, "colleague")
    denied = client.post(f"/api/products/{owned['id']}/operation-rules", json=rule_payload(
        effective_from="2026-12-01", source_note="无权测试"
    ))
    assert denied.status_code == 403


def test_business_matter_freezes_rule_version_and_workbench_has_seven_groups(env):
    _, client, ids = env
    login(client)
    owned = product(client, ids["a"], "OPS-MATTER")
    rule = client.post(f"/api/products/{owned['id']}/operation-rules", json=rule_payload()).json()
    investor = client.post(f"/api/managers/{ids['a']}/investors", json={
        "revision": 0, "investor_type": "individual", "display_name": "规则冻结测试投资者",
        "status": "confirmed", "source": "manual", "product_ids": [owned["id"]], "notes": "",
    }).json()
    matter = client.post(f"/api/managers/{ids['a']}/business-matters", json={
        "product_id": owned["id"], "investor_id": investor["id"],
        "share_id": owned["shares"][0]["id"], "business_type": "redemption",
        "open_date": "2026-10-14", "application_date": "2026-10-14",
        "requested_amount": "10000", "notes": "验证规则版本冻结",
    })
    assert matter.status_code == 200, matter.text
    body = matter.json()
    assert body["operation_rule_version_id"] == rule["id"]
    assert body["expected_confirmation_date"] == "2026-10-16"
    assert body["expected_payment_date"] == "2026-10-21"

    workbench = client.get(f"/api/managers/{ids['a']}/operations-workbench")
    assert workbench.status_code == 200, workbench.text
    assert set(workbench.json()["groups"]) == {
        "today", "next_7_days", "waiting_external", "missing_materials",
        "overdue", "pending_mail", "batchable",
    }


def test_closed_ended_product_does_not_generate_opening_items(env):
    app, client, ids = env
    login(client)
    owned = product(client, ids["a"], "OPS-CLOSED")
    created = client.post(f"/api/products/{owned['id']}/operation-rules", json=rule_payload(
        closed_ended=True, subscription_rule=fixed("none"), redemption_rule=fixed("manual"),
        disclosure_months=[], disclosure_day=None, term_end=None,
    ))
    assert created.status_code == 201, created.text
    with app.state.factory() as session:
        items = list(session.scalars(select(OperationWorkItem).where(
            OperationWorkItem.product_id == owned["id"]
        )))
        assert not [item for item in items if item.kind.endswith("_open")]


def test_workbench_group_limit_counts_and_operation_item_pagination(env):
    app, client, ids = env
    login(client)
    owned = product(client, ids["a"], "OPS-PAGE")
    today = local_today().isoformat()
    with app.state.factory.begin() as session:
        for index in range(3):
            session.add(OperationWorkItem(
                manager_id=ids["a"], product_id=owned["id"],
                kind="rule_confirmation", business_date=today,
                title=f"分页事项 {index}", status="open", uncertain=True,
                uncertainty_reason="性能分页测试", target_type="product",
                target_id=owned["id"], details={}, dedup_key=f"page-{index}",
            ))
    workbench = client.get(
        f"/api/managers/{ids['a']}/operations-workbench",
        params={"limit_per_group": 2},
    )
    assert workbench.status_code == 200, workbench.text
    body = workbench.json()
    assert body["counts"]["today"] == 3
    assert body["truncated"]["today"] is True
    assert len(body["groups"]["today"]) == 2

    first = client.get(
        f"/api/managers/{ids['a']}/operation-work-items",
        params={"month": today[:7], "limit": 2, "offset": 0},
    ).json()
    second = client.get(
        f"/api/managers/{ids['a']}/operation-work-items",
        params={"month": today[:7], "limit": 2, "offset": 2},
    ).json()
    assert len(first) == 2 and len(second) == 1
    assert {item["id"] for item in first}.isdisjoint({item["id"] for item in second})
