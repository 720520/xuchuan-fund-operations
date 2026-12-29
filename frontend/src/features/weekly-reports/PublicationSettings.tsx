import { useState } from "react";
import type { Product } from "../../api";
import type { Profile, Plan, PlanData } from "./publication-model";
import { blankProfile } from "./publication-model";

type Props = {
  plan: Plan;
  products: Product[];
  data: PlanData;
  change: (patch: Partial<Plan>) => void;
  onError: (s: string) => void;
};
export function BrandSettings({ plan, change, data, onError }: Props) {
  async function logo(file: File) {
    if (file.size > 4000000 || !["image/png", "image/jpeg", "image/webp"].includes(file.type))
      return onError("请使用 4 MB 以内的 PNG、JPG 或 WebP 标识");
    try {
      const image = await createImageBitmap(file),
        canvas = document.createElement("canvas");
      const ratio = Math.min(1, 320 / Math.max(image.width, image.height));
      canvas.width = Math.max(1, Math.round(image.width * ratio));
      canvas.height = Math.max(1, Math.round(image.height * ratio));
      canvas.getContext("2d")!.drawImage(image, 0, 0, canvas.width, canvas.height);
      image.close();
      const logo = canvas.toDataURL("image/png");
      if (logo.length > 400000) return onError("标识较大，请先压缩图片");
      change({ logo });
    } catch {
      onError("标识图片无法读取");
    }
  }
  return (
    <>
      <h3>公司品牌与文案</h3>
      <div className="pd-grid">
        <label>
          品牌简称
          <input
            value={plan.brand}
            placeholder="留空使用管理人名称"
            maxLength={100}
            onChange={(e) => change({ brand: e.target.value })}
          />
        </label>
        <label>
          正文字体
          <select value={plan.font} onChange={(e) => change({ font: e.target.value as Plan["font"] })}>
            <option value="sans">黑体</option>
            <option value="serif">宋体（使用渲染机字体）</option>
          </select>
        </label>
        <label>
          主色
          <input type="color" value={plan.primary} onChange={(e) => change({ primary: e.target.value })} />
        </label>
        <label>
          辅助色
          <input type="color" value={plan.accent} onChange={(e) => change({ accent: e.target.value })} />
        </label>
      </div>
      <div className="pd-row">
        {plan.logo && (
          <>
            <img className="pd-mark" src={plan.logo} alt="当前标识" />
            <button onClick={() => change({ logo: "" })}>移除标识</button>
          </>
        )}
        <label>
          公司标识
          <input
            type="file"
            accept="image/png,image/jpeg,image/webp"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) void logo(f);
              e.target.value = "";
            }}
          />
        </label>
      </div>
      <label>
        公司简介
        <textarea
          maxLength={1800}
          rows={4}
          value={plan.intro}
          onChange={(e) => change({ intro: e.target.value })}
        />
      </label>
      <label>
        统一声明与风险提示
        <textarea
          maxLength={1500}
          rows={4}
          value={plan.disclaimer}
          onChange={(e) => change({ disclaimer: e.target.value })}
        />
      </label>
      <h3>每周自动生成</h3>
      <div className="pd-row">
        <label className="pd-check">
          <input type="checkbox" checked={plan.enabled} onChange={(e) => change({ enabled: e.target.checked })} />
          开启每周任务
        </label>
        <label>
          报告日
          <select value={plan.weekday} onChange={(e) => change({ weekday: Number(e.target.value) })}>
            {Array.from("一二三四五六日").map((d, i) => (
              <option value={i} key={d}>
                星期{d}
              </option>
            ))}
          </select>
        </label>
        <label>
          启动时间（上海）
          <input type="time" required value={plan.clock} onChange={(e) => change({ clock: e.target.value })} />
        </label>
      </div>
      <div className="pd-row">
        {(["singles", "summary", "oversight"] as const).map((key, i) =>
          key === "oversight" && !data.admin ? null : (
            <label className="pd-check" key={key}>
              <input type="checkbox" checked={plan[key]} onChange={(e) => change({ [key]: e.target.checked })} />
              {["每份额单品报告", "多产品综合报告", "管理层概览"][i]}
            </label>
          ),
        )}
      </div>
      <p>按份额资料中勾选的顺序和模板生成。后台服务运行时无需打开页面，缺净值自动等待补齐，不会自动发送。</p>
      <p>报告日休市时检查上一交易日的净值，未核验的交易日历只接受当日有效净值。保存后按下一个计划时间执行。</p>
    </>
  );
}
const fields = [
  ["alias", "产品简称"],
  ["category", "策略分类"],
  ["volatility", "波动分组"],
  ["risk", "风险等级"],
  ["custodian", "托管 / 外包机构"],
  ["opening", "开放日"],
  ["term", "存续期限"],
  ["lock", "锁定期"],
  ["fees", "管理、托管及外包费"],
  ["investor_fees", "申购、赎回与减免条件"],
  ["incentive", "业绩报酬"],
  ["universe", "投资范围"],
  ["confirmation", "确认规则"],
  ["strategy", "策略介绍"],
  ["analysis", "持仓分析"],
  ["positioning", "产品定位"],
  ["selection", "品种选择标准"],
  ["notice", "产品专属风险提示"],
] as const;
export function profileFromProduct(product: Product, shareId: string, highlight: boolean): Profile {
  return {
    ...blankProfile(product.id, shareId),
    category: (product.strategy || "").slice(0, 80),
    custodian: (product.custodian_name || "").slice(0, 160),
    alias: product.name.replace(/私募证券投资基金$/, "").slice(0, 60),
    highlight,
  };
}

export function ProfileSettings({ plan, products, data, change, onError, initialShare }: Props & { initialShare?: string }) {
  const [splitDate, splitOn] = useState(""),
    [ratio, setRatio] = useState("");
  const [selected, pick] = useState(initialShare || ""),
    [day, setDay] = useState(""),
    [amount, setAmount] = useState("");
  const rows = plan.profiles,
    i = Math.max(
      0,
      rows.findIndex((p) => p.share_id === selected),
    ),
    p = rows[i];
  const available = products
    .filter((p) => p.lifecycle_status !== "archived")
    .flatMap((product) => product.shares.map((share) => ({ product, share })));
  const names = new Map(available.map((v) => [v.share.id, v.product.name + " · " + v.share.name]));
  const remaining = available.filter((v) => !rows.some((row) => row.share_id === v.share.id));
  function append(id?: string) {
    const entries = remaining
      .filter((v) => (id ? v.share.id === id : v.product.lifecycle_status === "active"))
      .slice(0, 50 - rows.length);
    if (!entries.length) return onError("没有可添加的存续份额");
    const additions = entries.map(({ product, share }, index) =>
      profileFromProduct(product, share.id, rows.filter((p) => p.highlight).length + index < 3)
    );
    change({ profiles: [...rows, ...additions] });
    pick(entries[0].share.id);
  }
  function reuse(id: string) {
    const source = rows.find((r) => r.share_id === id);
    if (!source) return;
    const patch: Partial<Profile> = {};
    for (const k of [
      "category",
      "volatility",
      "risk",
      "custodian",
      "opening",
      "term",
      "universe",
      "strategy",
      "positioning",
      "selection",
    ] as const) {
      if (!p[k]) patch[k] = source[k];
    }
    update(patch);
  }
  function update(patch: Partial<Profile>) {
    change({ profiles: rows.map((v) => (v === p ? { ...v, ...patch } : v)) });
  }
  function move(by: number) {
    const copy = [...rows];
    copy.splice(i, 1);
    copy.splice(i + by, 0, p);
    change({ profiles: copy });
    pick(p.share_id);
  }
  return (
    <>
      <div className="pd-row">
        <h3>份额资料与出表顺序</h3>
        <select
          aria-label="添加产品份额"
          value=""
          disabled={!remaining.length || rows.length >= 50}
          onChange={(e) => append(e.target.value)}
        >
          <option value="">{!remaining.length ? "没有其他可选份额" : "＋ 添加产品份额"}</option>
          {remaining.map((v) => (
            <option key={v.share.id} value={v.share.id}>
              {names.get(v.share.id)}
            </option>
          ))}
        </select>
        <button
          disabled={!remaining.some((v) => v.product.lifecycle_status === "active") || rows.length >= 50}
          onClick={() => append()}
        >
          批量添加存续份额
        </button>
      </div>
      {!p ? (
        <p>从上方选择实际份额。同一产品不同份额的净值、费率、分红和文案分别维护。</p>
      ) : (
        <>
          <div className="pd-row">
            <select
              aria-label="编辑份额"
              value={p.share_id}
              onChange={(e) => {
                pick(e.target.value);
                setDay("");
                setAmount("");
                setRatio("");
                splitOn("");
              }}
            >
              {rows.map((r, n) => (
                <option value={r.share_id} key={r.share_id}>
                  {n + 1}. {names.get(r.share_id) || r.alias + "（不可用）"}
                </option>
              ))}
            </select>
            <button disabled={!i} onClick={() => move(-1)}>
              上移
            </button>
            <button disabled={i === rows.length - 1} onClick={() => move(1)}>
              下移
            </button>
            <button
              onClick={() => {
                if (window.confirm("从本次配置移除此份额？已生成的报告仍会保留。"))
                  change({ profiles: rows.filter((v) => v !== p) });
              }}
            >
              移出
            </button>
          </div>
          <div className="pd-row">
            <label>
              默认模板
              <select value={p.layout} onChange={(e) => update({ layout: e.target.value as Profile["layout"] })}>
                <option value="classic">标准单品</option>
                <option value="focus">特色单品</option>
              </select>
            </label>
            <label className="pd-check">
              <input type="checkbox" checked={p.active} onChange={(e) => update({ active: e.target.checked })} />
              加入每周计划
            </label>
            <label className="pd-check">
              <input
                type="checkbox"
                checked={p.highlight}
                onChange={(e) => update({ highlight: e.target.checked })}
              />
              在汇总表下展示曲线与策略
            </label>
          </div>
          {rows.length > 1 && (
            <div className="pd-row">
              <label>
                用其他份额补全空白资料
                <select value="" onChange={(e) => reuse(e.target.value)}>
                  <option value="">选择来源份额</option>
                  {rows
                    .filter((v) => v !== p)
                    .map((v) => (
                      <option key={v.share_id} value={v.share_id}>
                        {names.get(v.share_id) || v.alias}
                      </option>
                    ))}
                </select>
              </label>
              <small>仅填充空白的分类、风险、机构、开放日、期限、范围和策略类说明。请按本份额合同复核。</small>
            </div>
          )}
          <div className="pd-grid">
            {fields.map(([key, caption], index) => (
              <label key={key} className={index >= 8 ? "pd-wide" : ""}>
                {caption}
                {index < 8 ? (
                  <input value={p[key]} onChange={(e) => update({ [key]: e.target.value })} />
                ) : (
                  <textarea
                    value={p[key]}
                    rows={index >= 13 ? 4 : 2}
                    onChange={(e) => update({ [key]: e.target.value })}
                  />
                )}
              </label>
            ))}
          </div>
          <h3>本份额收益依据</h3>
          <div className="pd-row">
            <label>
              业绩计算口径
              <select
                value={p.weekly_method?.windows ?? "default"}
                onChange={(e) => {
                  const windows = e.target.value;
                  update({
                    weekly_method: windows === "default" ? undefined : {
                      windows: windows === "weeks" ? "weeks" : "calendar",
                      risk_free: p.weekly_method?.risk_free ?? plan.risk_free,
                      early_annual: p.weekly_method?.early_annual ?? false,
                      provisional: p.weekly_method?.provisional ?? true,
                    },
                  });
                }}
              >
                <option value="default">通用 · 自然区间，按实际天数年化</option>
                <option value="weeks">周报 · 1、13、26、52 周</option>
                <option value="calendar">周报 · 自然区间</option>
              </select>
            </label>
            {p.weekly_method && (
              <>
                <label>
                  本份额无风险年利率（%）
                  <input type="number" min="0" max="100" step="0.00001"
                    value={p.weekly_method.risk_free}
                    onChange={(e) => update({ weekly_method: { ...p.weekly_method!, risk_free: e.target.value } })}
                  />
                </label>
                <label className="pd-check">
                  <input type="checkbox" checked={p.weekly_method.early_annual}
                    onChange={(e) => update({ weekly_method: { ...p.weekly_method!, early_annual: e.target.checked } })}
                  />
                  未满一年展示年化（至少七天）
                </label>
                <label className="pd-check">
                  <input type="checkbox" checked={p.weekly_method.provisional}
                    onChange={(e) => update({ weekly_method: { ...p.weekly_method!, provisional: e.target.checked } })}
                  />
                  试算待复核
                </label>
              </>
            )}
          </div>
          {p.weekly_method && (
            <p>
              {p.weekly_method.windows === "weeks"
                ? "按目标自然周的最后一条有效净值计算区间收益。"
                : "按自然日历回推，取目标日或之前的有效净值。"}
              年化按有净值的周数复合至 52 周，回撤和波动率用周频。未满一年不展示近一年收益及夏普。
              单品、汇总和指标核对使用同一规则。发现未登记的分红差额时暂停计算。
              {p.weekly_method.provisional && <strong> 请复核起算日、分红和利率，更新依据后再取消试算标记。</strong>}
            </p>
          )}
          <div className="pd-row">
            <label>
              净值日要求
              <select
                value={p.calendar}
                onChange={(e) => update({ calendar: e.target.value as Profile["calendar"] })}
              >
                <option value="domestic">境内交易日历，休市回退</option>
                <option value="exact">严格匹配报告日</option>
              </select>
            </label>
            <label>
              业绩起算日
              <input
                type="date"
                value={p.start || ""}
                onChange={(e) => update({ start: e.target.value || null })}
              />
            </label>
            <label>
              分红口径
              <select value={p.basis} onChange={(e) => update({ basis: e.target.value as Profile["basis"] })}>
                <option value="pending">待核定，暂不计算</option>
                <option value="unit">{p.weekly_method?.provisional ? "按区间无分红试算" : "已核定区间内无分红"}</option>
                <option value="reinvest">现金分红再投资与份额拆分</option>
              </select>
            </label>
            <label className="pd-grow">
              {p.weekly_method?.provisional ? "试算依据" : "核定依据"}
              <input
                placeholder="例如已复核的托管对账单编号"
                maxLength={500}
                value={p.basis_note}
                onChange={(e) => update({ basis_note: e.target.value })}
              />
            </label>
          </div>
          <p>起算日留空沿用成立日。起算日与成立日不同时，报告按实际区间标注。请核对分红记录后再选择计算口径。</p>
          {(p.basis === "reinvest" || Object.keys(p.dividends).length > 0) && (
            <>
              <div className="pd-row">
                <label>
                  除息日
                  <input type="date" value={day} onChange={(e) => setDay(e.target.value)} />
                </label>
                <label>
                  每份现金分红
                  <input type="number" step="any" value={amount} onChange={(e) => setAmount(e.target.value)} />
                </label>
                <button
                  onClick={() => {
                    if (!day || !(Number(amount) > 0) || p.dividends[day])
                      return onError("请输入除息日和正数分红，同日分红请合并后录入");
                    update({ dividends: { ...p.dividends, [day]: amount } });
                    setAmount("");
                    setDay("");
                  }}
                >
                  添加分红
                </button>
              </div>
              {Object.entries(p.dividends).map(([key, x]) => (
                <div className="pd-row" key={key}>
                  {key}　每份 {x}
                  <button
                    onClick={() => {
                      const dividends = { ...p.dividends };
                      delete dividends[key];
                      update({ dividends });
                    }}
                  >
                    移除记录
                  </button>
                </div>
              ))}
            </>
          )}
          {(p.basis === "reinvest" || Object.keys(p.splits).length > 0) && (
            <>
              <div className="pd-row">
                <label>
                  份额折算日
                  <input type="date" value={splitDate} onChange={(e) => splitOn(e.target.value)} />
                </label>
                <label>
                  每份原份额折成新份额数
                  <input type="number" step="any" value={ratio} onChange={(e) => setRatio(e.target.value)} />
                </label>
                <button
                  onClick={() => {
                    if (!splitDate || !(Number(ratio) > 0) || p.splits[splitDate])
                      return onError("请输入不重复的折算日和正数折算比例");
                    update({ splits: { ...p.splits, [splitDate]: ratio } });
                    setRatio("");
                    splitOn("");
                  }}
                >
                  添加拆分
                </button>
              </div>
              <p>同日发生分红和拆分时，现金金额按每份原份额录入，净值使用折算后的单位净值。请先确认事件顺序。</p>
              {Object.entries(p.splits).map(([key, x]) => (
                <div className="pd-row" key={key}>
                  {key}　每份折成 {x} 份
                  <button
                    onClick={() => {
                      const splits = { ...p.splits };
                      delete splits[key];
                      update({ splits });
                    }}
                  >
                    移除
                  </button>
                </div>
              ))}
            </>
          )}
          <h3>本份额比较基准</h3>
          {p.benchmark.map((b, j) => (
            <div key={j} className="pd-row">
              <select
                aria-label="基准序列"
                value={b.index_id}
                onChange={(e) =>
                  update({
                    benchmark: p.benchmark.map((v, k) => (k === j ? { ...v, index_id: e.target.value } : v)),
                  })
                }
              >
                {data.indices.map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.name} · {o.created_at.slice(0, 10)} · {o.id.slice(0, 6)}
                  </option>
                ))}
              </select>
              <label>
                权重 %
                <input
                  type="number"
                  value={b.percent}
                  onChange={(e) =>
                    update({
                      benchmark: p.benchmark.map((v, k) => (k === j ? { ...v, percent: e.target.value } : v)),
                    })
                  }
                />
              </label>
              <button onClick={() => update({ benchmark: p.benchmark.filter((_, k) => k !== j) })}>
                移除基准
              </button>
            </div>
          ))}
          <div className="pd-row">
            <button
              disabled={!data.indices.length || p.benchmark.length >= 8}
              onClick={() =>
                update({
                  benchmark: [
                    ...p.benchmark,
                    { index_id: data.indices[0].id, percent: p.benchmark.length ? "0" : "100" },
                  ],
                })
              }
            >
              ＋ 绑定基准
            </button>
            <label>
              组合简称
              <input value={p.benchmark_name} onChange={(e) => update({ benchmark_name: e.target.value })} />
            </label>
            <label>
              业绩曲线
              <select value={p.chart} onChange={(e) => update({ chart: e.target.value as Profile["chart"] })}>
                <option value="nav">累计净值</option>
                <option value="compare">产品与基准</option>
                <option value="excess">超额收益</option>
              </select>
            </label>
          </div>
          <p>
            {data.indices.length
              ? "组合权重合计须为 100%，按起算时权重持有。"
              : "请先在「指标与基准」上传点位数据。"}
          </p>
        </>
      )}
    </>
  );
}
