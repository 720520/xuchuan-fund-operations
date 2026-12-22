import { CalendarDays, ChevronLeft, ChevronRight } from "lucide-react";
import { useEffect, useState } from "react";
import { timestamp, useResource, type OperationWorkItem } from "./api";
import { Button } from "./components/ui/button";

type CalendarDay = {
  date: string;
  weekday: number;
  trading_day: boolean | null;
  work_count: number;
  holiday_name: string | null;
  makeup_workday: boolean;
};

type CalendarPayload = {
  month: string;
  trading_calendar_available: boolean;
  calendar_through: number;
  refresh: {
    status: "bundled" | "verified" | "review" | "unavailable";
    checked_at?: string | null;
    error?: string;
  };
  days: CalendarDay[];
};

function localDate(partNames: ("year" | "month" | "day")[]) {
  const parts = new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    ...(partNames.includes("day") ? { day: "2-digit" } : {}),
  }).formatToParts(new Date());
  const value = (type: string) => parts.find((part) => part.type === type)?.value || "";
  return partNames
    .map((name) => (name === "year" ? value(name) : value(name).padStart(2, "0")))
    .join("-");
}

const monthNow = () => localDate(["year", "month"]);
const dayNow = () => localDate(["year", "month", "day"]);

function shiftMonth(value: string, delta: number) {
  const [year, month] = value.split("-").map(Number);
  const shifted = new Date(Date.UTC(year, month - 1 + delta, 1));
  return `${shifted.getUTCFullYear()}-${String(shifted.getUTCMonth() + 1).padStart(2, "0")}`;
}

const pageSize = 10;

export function OperationCalendar({ managerId, revision, onProduct }: {
  managerId: string; revision: number; onProduct: (id: string) => void;
}) {
  const [selected, setSelected] = useState(dayNow);
  const [page, setPage] = useState(0);
  const today = dayNow();
  const month = selected.slice(0, 7);
  function selectDate(value: string) {
    setSelected(value);
    setPage(0);
  }
  function changeMonth(delta: number) {
    const next = shiftMonth(month, delta);
    selectDate(next === monthNow() ? today : next + "-01");
  }
  const state = useResource<CalendarPayload>(
    `/managers/${managerId}/calendar?month=${month}&include_work=true`,
    revision,
  );
  const data = state.data;
  const total = data?.days.find(day => day.date === selected)?.work_count;
  const pages = Math.max(1, Math.ceil((total ?? 0) / pageSize));
  const currentPage = Math.min(page, pages - 1);
  useEffect(() => { if (total != null && page !== currentPage) setPage(currentPage); }, [page, currentPage, total]);
  const itemState = useResource<OperationWorkItem[]>(
    total ? `/managers/${managerId}/operation-work-items?business_date=${selected}&limit=${pageSize}&offset=${currentPage * pageSize}` : null,
    revision,
  );
  const selectedItems = itemState.data || [];
  const firstWeekday = data?.days[0]?.weekday ?? 0;
  const refreshText =
    data?.refresh.status === "verified"
      ? `已核验 ${timestamp(data.refresh.checked_at)}`
      : data?.refresh.status === "review"
        ? "官方页面有变化，待复核"
        : data?.refresh.status === "unavailable"
          ? "官方页面暂时无法核验"
          : "每 30 天核验官方安排";

  return (
    <section className="panel operation-calendar">
      <div className="calendar-heading">
        <div className="calendar-title">
          <CalendarDays size={17} />
          <h2>运营日历</h2>
        </div>
        <div className="calendar-controls">
          <Button variant="ghost" size="icon" aria-label="上个月" onClick={() => changeMonth(-1)}>
            <ChevronLeft size={15} />
          </Button>
          <button className="calendar-month" onClick={() => selectDate(dayNow())} title="回到本月">
            {Number(month.slice(0, 4))}年{Number(month.slice(5))}月
          </button>
          <Button variant="ghost" size="icon" aria-label="下个月" onClick={() => changeMonth(1)}>
            <ChevronRight size={15} />
          </Button>
        </div>
      </div>
      {state.error ? (
        <p role="alert" className="calendar-error">{state.error}</p>
      ) : (
        <div className="calendar-main">
          {data && !data.trading_calendar_available && <p className="inline-note" role="status">
            交易日历尚未覆盖该月，仅显示已登记事项。交易日及依赖交易日的安排请人工核对。
          </p>}
          {data?.trading_calendar_available && month === `${data.calendar_through}-12` &&
            <p className="inline-note">交易日历仅覆盖至本月末，跨年应收与开放安排请人工核对。</p>}
          <div className="calendar-weekdays">
            {['一', '二', '三', '四', '五', '六', '日'].map((day) => <span key={day}>{day}</span>)}
          </div>
          <div className="calendar-grid">
            {Array.from({ length: firstWeekday }).map((_, index) => <span key={`blank-${index}`} className="calendar-blank" />)}
            {(data?.days || []).map((day) => (
              <button
                type="button"
                key={day.date}
                onClick={() => selectDate(day.date)}
                aria-pressed={selected === day.date}
                aria-label={`${day.date}${day.holiday_name ? ` ${day.holiday_name}` : ""}${day.work_count ? ` 有 ${day.work_count} 项运营事项` : ""}`}
                title={day.trading_day === null ? "交易日待核验" : day.holiday_name || (day.makeup_workday ? "调休上班，证券市场休市" : day.trading_day ? "交易日" : "休市")}
                className={[
                  "calendar-day",
                  day.date === today ? "today" : "",
                  day.holiday_name ? "holiday" : "",
                  day.trading_day === false ? "closed" : "",
                ].join(" ")}
              >
                <strong>{Number(day.date.slice(-2))}</strong>
                {day.holiday_name ? <span>{day.holiday_name}</span> : day.makeup_workday ? <span>调休</span> : null}
                {day.work_count > 0 && <i className="calendar-event-dot" />}
              </button>
            ))}
          </div>
          {data?.trading_calendar_available && <div className="calendar-footer">
            <div className="calendar-legend">
              <span><i className="legend-trading" />交易日</span>
              <span><i className="legend-holiday" />节假日</span>
              <span><i className="legend-closed" />休市</span>
            </div>
            <small className={`calendar-refresh ${data?.refresh.status || "bundled"}`} title={data?.refresh.error}>{refreshText}</small>
          </div>}
          <div className="calendar-agenda" aria-live="polite">
            <h3>{selected} · 当日安排{total != null && `（${total} 项）`}</h3>
            {selectedItems.map(item => <div key={item.id}>
              {item.product_id && <button className="text-link" onClick={() => onProduct(item.product_id!)}>
                {item.product_name || "产品运营事项"}<ChevronRight size={13} />
              </button>}
              <p>{item.due_at && `${item.due_at.slice(11, 16)} · `}{item.status === "waiting" && "等待反馈 · "}{item.title}{item.rule_version_no ? ` · 规则 V${item.rule_version_no}` : ""}{item.uncertain ? ` · 待确认：${item.uncertainty_reason}` : ""}</p>
            </div>)}
            {itemState.error ? <p role="alert" className="calendar-error">{itemState.error}</p>
              : state.loading || (Boolean(total) && itemState.loading) ? <p>正在读取运营事项…</p>
              : total === 0 ? <p>暂无运营事项</p>
              : selectedItems.length !== Math.min(pageSize, (total ?? 0) - currentPage * pageSize) &&
                <p role="status">安排已变化，请刷新数据核对。</p>}
            {pages > 1 && <div className="row-actions">
              <Button size="sm" variant="ghost" disabled={!currentPage} onClick={() => setPage(currentPage - 1)}>上一页</Button>
              <span>{currentPage + 1} / {pages}</span>
              <Button size="sm" variant="ghost" disabled={currentPage >= pages - 1} onClick={() => setPage(currentPage + 1)}>下一页</Button>
            </div>}
          </div>
        </div>
      )}
    </section>
  );
}
