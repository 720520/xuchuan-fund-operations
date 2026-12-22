import { useState } from "react";
import { coveredCells, type GridTable, type GridCell } from "./canvas-model";

type Props = { table: GridTable; fields: Record<string, string>; change: (t: GridTable) => void };
export function TableControls({ table: t, fields, change }: Props) {
  const [picked, pick] = useState<[number, number]>([0, 0]);
  const hidden = coveredCells(t);
  const [i, j] = t.cells[picked[0]]?.[picked[1]] && !hidden.has(picked.join("-")) ? picked : [0, 0];
  const cell = t.cells[i][j],
    rows = t.cells.length,
    cols = t.widths.length;
  function patch(diff: Partial<GridTable>) {
    change({ ...t, ...diff });
  }
  function edit(diff: Partial<GridCell>) {
    patch({
      cells: t.cells.map((row, r) => (r === i ? row.map((c, k) => (k === j ? { ...c, ...diff } : c)) : row)),
    });
  }
  const mergeable = (down: boolean) => {
    const r = i + Number(down),
      k = j + Number(!down),
      other = t.cells[r]?.[k];
    return other && !hidden.has(r + "-" + k) && (other.colspan || 1) === 1 && (other.rowspan || 1) === 1;
  };
  const merged = (cell.colspan || 1) > 1 || (cell.rowspan || 1) > 1;
  function size(key: "widths" | "heights", idx: number, title: string) {
    return (
      <label>
        {title}
        <input
          type="number"
          min={1}
          max={2000}
          value={t[key][idx]}
          onChange={(e) =>
            patch({
              [key]: t[key].map((a, n) =>
                n === idx ? Math.min(2000, Math.max(1, Math.round(+e.target.value))) : a,
              ),
            })
          }
        />
      </label>
    );
  }
  return (
    <div className="wc-table-edit">
      <div className="wc-buttons">
        <button
          disabled={rows >= 20}
          onClick={() => patch({ cells: [...t.cells, t.widths.map(() => ({}))], heights: [...t.heights, 60] })}
        >
          ＋行
        </button>
        <button
          disabled={cols >= 12}
          onClick={() => patch({ cells: t.cells.map((row) => [...row, {}]), widths: [...t.widths, 100] })}
        >
          ＋列
        </button>
        <button
          disabled={rows === 1 || t.cells[rows - 1].some((_, c) => hidden.has(rows - 1 + "-" + c))}
          onClick={() => patch({ cells: t.cells.slice(0, -1), heights: t.heights.slice(0, -1) })}
        >
          删末行
        </button>
        <button
          disabled={cols === 1 || t.cells.some((_, r) => hidden.has(r + "-" + (cols - 1)))}
          onClick={() => patch({ cells: t.cells.map((row) => row.slice(0, -1)), widths: t.widths.slice(0, -1) })}
        >
          删末列
        </button>
      </div>
      <div className="wc-grid-picker" style={{ gridTemplateColumns: "repeat(" + cols + ", minmax(28px,1fr))" }}>
        {t.cells.map((row, r) =>
          row.map((c, k) =>
            hidden.has(r + "-" + k) ? null : (
              <button
                key={r + "-" + k}
                className={r === i && k === j ? "active" : ""}
                style={{
                  gridRow: r + 1 + " / span " + (c.rowspan || 1),
                  gridColumn: k + 1 + " / span " + (c.colspan || 1),
                }}
                onClick={() => pick([r, k])}
              >
                {String.fromCharCode(65 + k)}
                {r + 1}
              </button>
            ),
          ),
        )}
      </div>
      <label>
        单元格内容
        <select value={cell.binding || ""} onChange={(e) => edit({ binding: e.target.value || null })}>
          <option value="">自填文字</option>
          {Object.entries(fields).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </select>
      </label>
      {cell.binding ? (
        <>
          <label>
            小数位
            <select
              value={cell.places ?? ""}
              onChange={(e) => edit({ places: e.target.value === "" ? null : +e.target.value })}
            >
              <option value="">沿用指标精度</option>
              {Array.from({ length: 9 }, (_, n) => (
                <option key={n}>{n}</option>
              ))}
            </select>
          </label>
          <label className="wc-checkbox">
            <input
              type="checkbox"
              checked={!!cell.grouped}
              onChange={(e) => edit({ grouped: e.target.checked })}
            />
            千分位
          </label>
        </>
      ) : (
        <label>
          单元格文字
          <textarea maxLength={400} value={cell.text || ""} onChange={(e) => edit({ text: e.target.value })} />
        </label>
      )}
      <div className="wc-grid">
        {size("widths", j, "相对列宽")}
        {size("heights", i, "相对行高")}
      </div>
      <div className="wc-buttons">
        {merged ? (
          <button onClick={() => edit({ colspan: 1, rowspan: 1 })}>拆分单元格</button>
        ) : (
          <>
            <button disabled={!mergeable(false)} onClick={() => edit({ colspan: 2 })}>
              向右合并
            </button>
            <button disabled={!mergeable(true)} onClick={() => edit({ rowspan: 2 })}>
              向下合并
            </button>
          </>
        )}
      </div>
      <small>合并时仅展示首格，拆分后恢复原内容。</small>
      <label className="wc-checkbox">
        <input type="checkbox" checked={t.header} onChange={(e) => patch({ header: e.target.checked })} />
        表头底色
        <input type="color" value={t.header_fill} onChange={(e) => patch({ header_fill: e.target.value })} />
      </label>
      <label className="wc-checkbox">
        <input type="checkbox" checked={t.striped} onChange={(e) => patch({ striped: e.target.checked })} />
        隔行底色
        <input type="color" value={t.stripe_fill} onChange={(e) => patch({ stripe_fill: e.target.value })} />
      </label>
    </div>
  );
}
