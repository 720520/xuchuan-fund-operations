"""Durable, lease-based report work. No rendering inside a database transaction."""

import hashlib
import logging
import shutil
import time
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from ..db import uid
from ..models import Manager, Product, User
from ..security import audit, require
from ..trading_calendar import CalendarUnavailable, is_trading_day, previous_trading_day
from .editor import build_snapshot, initial_content
from .metrics import INTERVAL_FIELDS, digest
from .models import PublicationArtifact as Artifact
from .models import PublicationJob as Job
from .models import ReportPlan, ReportSchedule
from .policy import current_plan

ZONE = ZoneInfo("Asia/Shanghai")
LOG = logging.getLogger(__name__)
LABELS = {"weekly": "周报", "monthly": "月报", "quarterly": "季报", "annual": "年报"}
TITLES = {"classic": "标准", "focus": "特色", "summary": "产品汇总", "management": "管理层概览"}
FORMATS = ("png", "jpg", "pdf")


def stamp(t):
    return t.astimezone(UTC).isoformat()


def next_time(plan, instant):
    if not plan.enabled:
        return None
    local = instant.astimezone(ZONE)
    day = local.date() + timedelta(days=(plan.weekday - local.weekday()) % 7)
    proposed = datetime.fromisoformat(f"{day}T{plan.clock}").replace(tzinfo=ZONE)
    return stamp(proposed if proposed > instant else proposed + timedelta(days=7))


def effective_day(day):
    try:
        return day if is_trading_day(day) else previous_trading_day(day)
    except CalendarUnavailable:
        # No projection into unverified calendars. Exact-date evidence only.
        return day


def publication_warnings(report):
    # Manual metrics are available only in the canvas and never enter these templates.
    excluded = tuple(v["label"] + "：" for k, v in report["metrics"].items() if k.startswith("custom_"))
    return [msg for msg in report["warnings"] if not msg.startswith(excluded)]


def data_row(session, product, share, plan, day, start_date, *, detail):
    """Use the same observations and review gates as the exported report."""
    content = initial_content(product, session.get(Manager, product.manager_id), "standard")
    report = build_snapshot(
        session, product, share.id, day.isoformat(), content, plan=plan, start_date=start_date, overview=True
    )
    profile = next((p for p in plan.profiles if p.share_id == share.id), None)
    metrics = report["metrics"]
    method = report["method"] or {}
    rejected = any(
        v["review_status"] == "rejected" for k, v in metrics.items() if not k.startswith("custom_")
    )
    issues = [msg for msg in publication_warnings(report) if not msg.startswith("报告日期")]
    if metrics["accumulated_nav"]["raw"] is None:
        issues.append("缺少可用累计净值")
    if rejected:
        issues.append("存在已退回指标，请核对来源")
    cutoff = day if profile and profile.calendar == "exact" else effective_day(day)
    if not report["nav_date"] or report["nav_date"] < cutoff.isoformat():
        issues.insert(0, f"等待 {cutoff} 的有效净值")
    row = {
        "product_id": product.id,
        "share_id": share.id,
        "name": product.name,
        "share": share.name,
        "nav_date": report["nav_date"],
        "actual_start": report["actual_start"],
        "issues": issues,
        "metrics": {
            k: {field: metrics[k][field] for field in ("raw", "display", "status", "review_status")}
            for k in INTERVAL_FIELDS
        },
    }
    if detail:
        row.update(
            method={k: method.get(k) for k in ("basis", "frequency", "risk_free", "observations")},
            levels=report["levels"] if not rejected else None,
            benchmark_name=report["benchmark_name"],
            benchmark=report["benchmark"].get("since"),
            excess=report["excess"].get("since") if not rejected else None,
            chart_points=report["chart_points"],
            comparison=report["comparison"] if not rejected else [],
        )
    return row


def contents(session, manager_id, plan, ids, layout, period, day, *, start_date=None):
    profiles = {p.share_id: p for p in plan.profiles}
    if not ids or len(set(ids)) != len(ids) or any(s not in profiles for s in ids):
        raise HTTPException(422, "请先为所选产品份额保存资料")
    if layout in ("classic", "focus") and len(ids) != 1:
        raise HTTPException(422, "单品模板请选择一类份额")
    manager = session.get(Manager, manager_id)
    items, issues, waits = [], [], []
    domestic_cutoff = effective_day(day).isoformat()
    for sid in ids:
        p = profiles[sid]
        cutoff = domestic_cutoff if p.calendar == "domestic" else day.isoformat()
        product = session.get(Product, p.product_id)
        if not product or product.manager_id != manager_id or product.lifecycle_status == "archived":
            raise HTTPException(422, "报告产品不存在或已归档")
        content = initial_content(product, manager, "standard")
        report = build_snapshot(
            session, product, sid, day.isoformat(), content, plan=plan, start_date=start_date
        )
        share = report["product"]["share_label"]
        name = p.alias or product.name
        label = f"{name} · {share}"
        metrics = {k: v for k, v in report["metrics"].items() if not k.startswith("custom_")}
        if report["nav_date"] is None or report["nav_date"] < cutoff:
            waits.append(f"{label} 等待 {cutoff} 的有效净值")
        if metrics["accumulated_nav"]["raw"] is None:
            issues.append(f"{label} 缺少可用累计净值")
        for msg in publication_warnings(report):
            if msg.startswith("报告日期") and report["nav_date"] == cutoff:
                continue
            issues.append(f"{label} · {msg}")
        if any(v["review_status"] == "rejected" for v in metrics.values()):
            issues.append(f"{label} 存在已退回指标")
        if layout != "management" and not p.strategy.strip() and not product.strategy:
            issues.append(f"{label} 缺少策略介绍")
        if layout == "focus" and not all((p.analysis, p.positioning, p.selection)):
            issues.append(f"{label} 特色文案不完整")
        if layout in ("classic", "focus") and not all(
            (
                p.risk,
                p.opening,
                p.term,
                p.lock,
                p.fees,
                p.investor_fees,
                p.incentive,
                p.universe,
                p.custodian or product.custodian_name,
            )
        ):
            issues.append(f"{label} 产品要素待补齐")
        shown = p.model_dump(mode="json", exclude={"basis_note", "dividends", "splits"})
        shown.update(
            alias=name,
            category=p.category or product.strategy or "—",
            custodian=p.custodian or product.custodian_name or "",
            strategy=p.strategy or product.strategy or "",
        )
        # Keep snapshots compact and never include review notes in the publication data.
        fields = {
            key: {k: v.get(k) for k in ("raw", "display", "status", "fingerprint", "review_status")}
            for key, v in metrics.items()
        }
        method = report.get("method")
        if method:
            method = {
                k: method[k] for k in ("start", "basis", "frequency", "risk_free", "short_annual", "policy")
            }
        item = {
            k: report[k]
            for k in (
                "product",
                "report_date",
                "nav_date",
                "benchmark",
                "benchmark_name",
                "excess",
                "monthly",
                "chart_points",
                "comparison",
            )
        }
        if any(v["review_status"] == "rejected" for v in metrics.values()):
            item.update(excess={}, comparison=[], monthly=[])
        item.update(
            profile=shown,
            metrics=fields,
            method=method,
            share_id=sid,
            source_hash=report["provenance"]["fingerprint"],
        )
        # The same evidence must produce identical metrics regardless of the selected layout.
        evidence = [fields, item["source_hash"], item["benchmark"], shown, item["product"]]
        if start_date:
            item["actual_start"] = report["actual_start"]
            evidence.extend([start_date.isoformat(), item["actual_start"]])
            # Calendar columns can describe a different interval. Only publish
            # the selected period and its matching benchmark and excess.
            item["monthly"] = []
            for field in ("metrics", "benchmark", "excess"):
                item[field] = {k: v for k, v in item[field].items() if k in INTERVAL_FIELDS}
        item["fingerprint"] = digest(evidence)
        if p.chart == "nav":
            item["comparison"] = []
        else:
            item["chart_points"] = []
        if layout == "summary":
            item["monthly"] = []
        if layout == "management" or (layout == "summary" and not p.highlight):
            item.update(chart_points=[], comparison=[], monthly=[])
        items.append(item)
    if not plan.disclaimer.strip():
        issues.append("请补充管理人声明")
    if layout == "summary" and not plan.intro.strip():
        issues.append("请补充公司简介")
    publication = {
        "layout": layout,
        "period": period,
        "period_label": "区间报告" if start_date else LABELS[period],
        **({"start_date": start_date.isoformat()} if start_date else {}),
        "items": items,
        "brand": plan.brand or manager.name,
        "manager": manager.name,
        "primary": plan.primary,
        "accent": plan.accent,
        "logo": plan.logo,
        "font": plan.font,
        "intro": plan.intro,
        "disclaimer": plan.disclaimer,
        "issues": list(dict.fromkeys(issues)),
        "waits": waits,
        "fingerprint": digest(
            [plan.model_dump(mode="json"), manager.name, [item["fingerprint"] for item in items]]
        ),
    }
    return {
        "schema_version": "weekly-draft/1",
        "template_version": "1.1",
        "data_status": "unverified_draft",
        "report_date": day.isoformat(),
        "product": items[0]["product"],
        "publication": publication,
    }


def enqueue(
    session, manager_id, actor, revision, plan, day, period, mode, ids, batch, at, *, start_date=None
):
    require(session, actor, manager_id, "write")
    if mode == "management" or (mode == "batch" and plan.oversight):
        require(session, actor, manager_id, "admin")
    profiles = {p.share_id: p for p in plan.profiles}
    if not ids or len(set(ids)) != len(ids) or any(s not in profiles for s in ids):
        raise HTTPException(422, "请指定已配置的份额，不可重复")
    if mode in ("classic", "focus") and len(ids) != 1:
        raise HTTPException(422, "请为单品模板指定一类份额")
    kinds = []
    if mode in ("batch", "singles") and (mode == "singles" or plan.singles):
        kinds.extend((profiles[s].layout, [s]) for s in ids)
    if mode == "batch":
        if plan.summary:
            kinds.append(("summary", ids))
        if plan.oversight:
            kinds.append(("management", ids))
    elif mode != "singles":
        kinds.append((mode, ids))
    if not kinds:
        raise HTTPException(422, "没有可生成的报表，请选择生成范围")
    jobs = []
    for layout, members in kinds:
        scope = [manager_id, batch, revision, day.isoformat(), period, layout, members]
        if start_date:
            scope.append(start_date.isoformat())
        identity = digest(scope)
        prior = session.scalar(select(Job).where(Job.identity == identity))
        if prior:
            jobs.append(prior)
            continue
        title = TITLES[layout] + ("区间报告" if start_date else LABELS[period])
        if layout in ("classic", "focus"):
            p = profiles[members[0]]
            title = f"{p.alias or session.get(Product, p.product_id).name} · {title}"
        job = Job(
            manager_id=manager_id,
            plan_revision=revision,
            start_date=start_date.isoformat() if start_date else None,
            report_date=day.isoformat(),
            period=period,
            layout=layout,
            shares=members,
            title=title,
            identity=identity,
            batch_id=batch,
            next_at=stamp(at),
            created_by=actor.id,
        )
        session.add(job)
        session.flush()
        audit(
            session,
            actor,
            manager_id,
            "publication.queued",
            job.id,
            {
                "plan_revision": revision,
                "batch": batch,
                "date": job.report_date,
                "layout": layout,
                "start_date": job.start_date,
            },
        )
        jobs.append(job)
    return jobs


def schedule_due(factory, at):
    with factory() as session:
        due = session.scalars(
            select(ReportSchedule.manager_id)
            .where(ReportSchedule.next_at <= stamp(at))
            .order_by(ReportSchedule.next_at)
            .limit(30)
        ).all()
    for manager_id in due:
        try:
            with factory.begin() as session:
                s = session.get(ReportSchedule, manager_id)
                if not s.next_at or s.next_at > stamp(at):
                    continue
                expected, revision = s.next_at, s.revision
                plan = current_plan(session, manager_id, revision)
                actor = session.get(User, session.get(ReportPlan, (manager_id, revision)).created_by)
                instant = datetime.fromisoformat(expected)
                day = instant.astimezone(ZONE).date()
                if not actor.active:
                    raise HTTPException(403, "计划创建账号已停用")
                claimed = session.execute(
                    update(ReportSchedule)
                    .where(
                        ReportSchedule.manager_id == manager_id,
                        ReportSchedule.revision == revision,
                        ReportSchedule.next_at == expected,
                    )
                    .values(next_at=next_time(plan, instant))
                )
                if claimed.rowcount == 1:
                    batch = digest([manager_id, "weekly", expected])[:32]
                    enqueue(
                        session,
                        manager_id,
                        actor,
                        revision,
                        plan,
                        day,
                        "weekly",
                        "batch",
                        [p.share_id for p in plan.profiles if p.active],
                        batch,
                        at,
                    )
        except HTTPException as exc:
            with factory.begin() as session:
                result = session.execute(
                    update(ReportSchedule)
                    .where(
                        ReportSchedule.manager_id == manager_id,
                        ReportSchedule.revision == revision,
                        ReportSchedule.next_at == expected,
                    )
                    .values(next_at=None)
                )
                if result.rowcount:
                    audit(
                        session,
                        None,
                        manager_id,
                        "publication.schedule_paused",
                        manager_id,
                        {"reason": exc.detail},
                    )
        except IntegrityError:
            LOG.warning("Schedule contention, retry on next tick")


def build_job(session, job):
    plan = current_plan(session, job.manager_id, job.plan_revision)
    return contents(
        session,
        job.manager_id,
        plan,
        job.shares,
        job.layout,
        job.period,
        date.fromisoformat(job.report_date),
        start_date=date.fromisoformat(job.start_date) if job.start_date else None,
    )


def fresh(session, job, snapshot):
    if session.get(ReportSchedule, job.manager_id).revision != job.plan_revision:
        return False
    return build_job(session, job)["publication"]["fingerprint"] == snapshot["publication"]["fingerprint"]


def claim(factory, at):
    due = (Job.state.in_(["waiting", "queued", "rendering"]), Job.next_at <= stamp(at))
    with factory.begin() as session:
        job_id = session.scalar(
            select(Job.id).where(*due).order_by(Job.next_at, Job.created_at, Job.id).limit(1)
        )
        if job_id:
            token = uid()
            taken = session.execute(
                update(Job)
                .where(Job.id == job_id, *due)
                .values(token=token, state="rendering", next_at=stamp(at + timedelta(minutes=5)))
            )
            if taken.rowcount == 1:
                return job_id, token


def check_batch(session, job, snapshot, manifest):
    # Serialize the short finalization step only. Keep the comparison index small.
    session.execute(
        select(ReportSchedule.revision).where(ReportSchedule.manager_id == job.manager_id).with_for_update()
    ).one()
    keys = {item["share_id"]: item["fingerprint"] for item in snapshot["publication"]["items"]}
    manifest["sources"] = keys
    manifest["shares"] = [
        {
            "id": i["share_id"],
            "code": i["product"]["code"],
            "share": i["product"]["share_label"],
            "nav_date": i["nav_date"],
            **({"actual_start": i["actual_start"]} if job.start_date else {}),
        }
        for i in snapshot["publication"]["items"]
    ]
    peers = session.scalars(
        select(Artifact.manifest)
        .join(Job, Job.id == Artifact.job_id)
        .where(
            Job.manager_id == job.manager_id, Job.batch_id == job.batch_id, Job.start_date == job.start_date
        )
    )
    for prior in peers:
        for sid, fingerprint in prior.get("sources", {}).items():
            if sid in keys and keys[sid] != fingerprint:
                raise HTTPException(409, "同批次已有不同版本的数据，请按最新数据重新整批生成")


def process_one(factory, settings, at=None):
    from .routes import render_export

    at = at or datetime.now(UTC)
    lease = claim(factory, at)
    if not lease:
        return False
    job_id, token = lease
    path = settings.storage.resolve() / "publications" / token
    stored = False
    try:
        with factory() as session:
            job = session.get(Job, job_id)
            actor = session.get(User, job.created_by)
            if not actor.active:
                raise HTTPException(403, "创建账号已停用")
            require(session, actor, job.manager_id, "write")
            if job.layout == "management":
                require(session, actor, job.manager_id, "admin")
            if session.get(ReportSchedule, job.manager_id).revision != job.plan_revision:
                raise HTTPException(409, "配置已更新，请按当前资料重新生成")
            snapshot = build_job(session, job)
            snapshot["saved_revision"] = job.plan_revision
            waits = snapshot["publication"]["waits"]
        if not waits:
            path.mkdir(parents=True)
            manifest = render_export(snapshot, path)
            for kind in FORMATS:
                if (
                    hashlib.sha256((path / f"report.{kind}").read_bytes()).hexdigest()
                    != manifest["files"][kind]["sha256"]
                ):
                    raise HTTPException(503, "导出校验失败")
        with factory.begin() as session:
            # Compare-and-swap is also required on SQLite, where FOR UPDATE is a no-op.
            if (
                session.execute(
                    update(Job)
                    .where(Job.id == job_id, Job.token == token, Job.state == "rendering")
                    .values(token=None)
                ).rowcount
                != 1
            ):
                return True
            job = session.get(Job, job_id)
            if waits:
                job.state = (
                    "waiting"
                    if (at.astimezone(ZONE).date() - date.fromisoformat(job.report_date)).days <= 14
                    else "failed"
                )
                job.message = "；".join(waits)
                job.next_at = stamp(at + timedelta(minutes=5))
            elif not fresh(session, job, snapshot):
                job.state, job.message = "failed", "生成期间来源或配置变化，请重试"
            else:
                check_batch(session, job, snapshot, manifest)
                session.add(Artifact(job_id=job_id, snapshot=snapshot, manifest=manifest, storage_id=token))
                job.state, job.message = "ready", "；".join(snapshot["publication"]["issues"])
                audit(session, None, job.manager_id, "publication.generated", job.id, {"batch": job.batch_id})
        stored = job.state == "ready"
    except Exception as exc:
        if not isinstance(exc, HTTPException):
            LOG.exception("Report generation failed for %s", job_id)
        with factory.begin() as session:
            job = session.get(Job, job_id)
            attempts = job.attempts + 1
            transient = not isinstance(exc, HTTPException) or exc.status_code >= 500
            message = exc.detail if isinstance(exc, HTTPException) else "生成失败，请检查渲染环境及数据"
            session.execute(
                update(Job)
                .where(Job.id == job_id, Job.token == token)
                .values(
                    state="queued" if transient and attempts < 3 else "failed",
                    message=message,
                    attempts=attempts,
                    token=None,
                    next_at=stamp(at + timedelta(minutes=attempts)),
                )
            )
    finally:
        if not stored:
            shutil.rmtree(path, ignore_errors=True)
    return True


def report_loop(factory, settings, stop):
    next_check = 0
    while not stop.is_set():
        try:
            if time.monotonic() >= next_check:
                schedule_due(factory, datetime.now(UTC))
                next_check = time.monotonic() + 60
            if process_one(factory, settings):
                continue
        except Exception:
            LOG.exception("Report worker will retry")
        stop.wait(5)
