import { useState } from "react";
import { Menu } from "@base-ui/react/menu";
import {
  closestCenter, DndContext, KeyboardSensor, PointerSensor, pointerWithin, useSensor, useSensors,
  type CollisionDetection, type DragEndEvent,
} from "@dnd-kit/core";
import {
  arrayMove, rectSortingStrategy, SortableContext, sortableKeyboardCoordinates, useSortable,
} from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { ArrowUpToLine, ChevronDown, ChevronRight, Copy, Ellipsis, GripVertical, Pencil, Plus, Trash2 } from "lucide-react";
import { ApiError, post, put, useResource } from "../../api";
import { Button } from "../../components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "../../components/ui/dialog";
import { Input } from "../../components/ui/input";
import { ErrorNote } from "../../components/workspace-primitives";

type Info = { id: string; name: string; value: string; revision: number };
type Edit = { kind: "add" } | { kind: "edit" | "delete"; item: Info };
type Props = {
  path: string;
  productId: string;
  title: string;
  canWrite: boolean;
  disabled: boolean;
  revision: number;
  onNotice: (message: string) => void;
};

const detectTarget: CollisionDetection = args => args.pointerCoordinates ? pointerWithin(args) : closestCenter(args);

async function copyValue(value: string) {
  if (navigator.clipboard?.writeText) return navigator.clipboard.writeText(value);
  // Older intranet browsers may only support copying the current selection.
  const previous = document.activeElement;
  const area = document.createElement("textarea");
  area.value = value;
  area.readOnly = true;
  area.style.position = "fixed";
  area.style.opacity = "0";
  document.body.appendChild(area);
  try {
    area.select();
    if (!document.execCommand("copy")) throw new Error("复制失败");
  } finally {
    area.remove();
    if (previous instanceof HTMLElement) previous.focus({ preventScroll: true });
  }
}

export function CommonInfo({ path, productId, title, canWrite, disabled, revision, onNotice }: Props) {
  const endpoint = path + "/info";
  const scope = productId ? "?product_id=" + encodeURIComponent(productId) : "";
  const [version, setVersion] = useState(0);
  const state = useResource<Info[]>(endpoint + scope, revision + version);
  const [pending, setPending] = useState<{ source: Info[]; items: Info[] } | null>(null);
  // Show the drop immediately, until a fresh listing replaces this snapshot.
  const saving = pending && pending.source === state.data;
  const rows = saving ? pending.items : state.data || [];
  const locked = disabled || state.loading || !!saving;
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 5 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );
  const [expanded, setExpanded] = useState(true);
  const [editor, setEditor] = useState<Edit | null>(null);

  async function move(from: number, to: number) {
    if (!canWrite || locked || from < 0 || to < 0 || from === to) return;
    const items = arrayMove(rows, from, to);
    setPending({ source: rows, items });
    try {
      await post(endpoint + "/reorder" + scope, {
        previous_ids: rows.map(item => item.id),
        ordered_ids: items.map(item => item.id),
      });
    } catch (caught) {
      setPending(null);
      onNotice((caught as Error).message);
    } finally {
      setVersion(v => v + 1);
    }
  }

  function drop({ active, over }: DragEndEvent) {
    if (over) void move(rows.findIndex(item => item.id === active.id), rows.findIndex(item => item.id === over.id));
  }

  function begin(edit: Edit) {
    onNotice("");
    setEditor(edit);
  }

  async function copy(item: Info) {
    try {
      await copyValue(item.value);
      onNotice("已复制");
    } catch {
      onNotice("复制失败，请选中内容手动复制");
    }
  }

  return <section className="library-info" aria-label="常用信息">
    <div className="library-info-heading">
      {rows.length ? <button type="button" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
        {expanded ? <ChevronDown size={16} /> : <ChevronRight size={16} />}常用信息<small>{rows.length}</small>
      </button> : <strong>常用信息</strong>}
      {canWrite && <Button size="sm" variant="ghost" disabled={locked} onClick={() => begin({ kind: "add" })}>
        <Plus />添加信息
      </Button>}
    </div>
    <ErrorNote error={state.error} />
    {expanded && !!rows.length && <DndContext sensors={sensors} collisionDetection={detectTarget} onDragEnd={drop}
      accessibility={{
        screenReaderInstructions: { draggable: "按空格键开始排序，方向键移动，空格键放下，Esc 取消。" },
        announcements: {
          onDragStart: () => "开始排序",
          onDragOver: ({ over }) => over ? `第 ${rows.findIndex(item => item.id === over.id) + 1} 位` : "已离开列表",
          onDragEnd: ({ over }) => over ? "已放下" : "已取消排序",
          onDragCancel: () => "已取消排序",
        },
      }}>
      <SortableContext items={rows} strategy={rectSortingStrategy}>
        <dl>
          {rows.map((item, index) => <InfoItem key={item.id} item={item} canWrite={canWrite}
            sortable={canWrite && rows.length > 1} disabled={locked}
            onCopy={() => void copy(item)} onEdit={begin} onFirst={index ? () => void move(index, 0) : undefined} />)}
        </dl>
      </SortableContext>
    </DndContext>}
    {editor && <InfoDialog edit={editor} title={title} endpoint={endpoint} scope={scope}
      onClose={() => setEditor(null)}
      onRefresh={() => setVersion(v => v + 1)}
      onSaved={() => {
        setExpanded(true);
        setEditor(null);
        setVersion(v => v + 1);
        onNotice(editor.kind === "delete" ? "已删除常用信息" : "已保存常用信息");
      }} />}
  </section>;
}

function InfoItem({ item, canWrite, sortable, disabled, onCopy, onEdit, onFirst }: {
  item: Info; canWrite: boolean; sortable: boolean; disabled: boolean;
  onCopy: () => void; onEdit: (edit: Edit) => void; onFirst?: () => void;
}) {
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, transform, transition, isDragging } =
    useSortable({ id: item.id, disabled: !sortable || disabled, attributes: { roleDescription: "可排序信息" } });

  return <div ref={setNodeRef} className="library-info-row" data-dragging={isDragging || undefined}
    style={{ transform: CSS.Translate.toString(transform), transition }}>
    <dt>
      {sortable && <button ref={setActivatorNodeRef} type="button" className="library-info-grip"
        {...attributes} {...listeners} aria-label={"拖动排序 " + item.name} title="拖动排序">
        <GripVertical size={16} />
      </button>}
      {item.name}
    </dt>
    <dd>
      <span>{item.value}</span>
      <div className="library-info-actions">
        <button type="button" className="library-icon" title="复制内容" aria-label={"复制 " + item.name} onClick={onCopy}>
          <Copy size={14} />
        </button>
        {canWrite && <Menu.Root>
          <Menu.Trigger className="library-icon" aria-label={"常用信息操作 " + item.name} disabled={disabled}>
            <Ellipsis size={17} />
          </Menu.Trigger>
          <Menu.Portal>
            <Menu.Positioner align="end" sideOffset={4} className="z-50">
              <Menu.Popup className="library-menu">
                {onFirst && <Menu.Item onClick={onFirst}><ArrowUpToLine />移到最前</Menu.Item>}
                <Menu.Item onClick={() => onEdit({ kind: "edit", item })}><Pencil />编辑</Menu.Item>
                <Menu.Item onClick={() => onEdit({ kind: "delete", item })}><Trash2 />删除</Menu.Item>
              </Menu.Popup>
            </Menu.Positioner>
          </Menu.Portal>
        </Menu.Root>}
      </div>
    </dd>
  </div>;
}

function InfoDialog({ edit, title, endpoint, scope, onClose, onRefresh, onSaved }: {
  edit: Edit; title: string; endpoint: string; scope: string;
  onClose: () => void; onRefresh: () => void; onSaved: () => void;
}) {
  const item = edit.kind === "add" ? null : edit.item;
  const [name, setName] = useState(item?.name || "");
  const [value, setValue] = useState(item?.value || "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const deleting = edit.kind === "delete";
  const disabled = busy || (!deleting && (!name.trim() || !value.trim()));

  async function save() {
    if (disabled) return;
    setBusy(true);
    setError("");
    try {
      if (!item) {
        await post(endpoint + scope, { name, value });
      } else if (deleting) {
        await post(endpoint + "/" + item.id + "/delete" + scope, { revision: item.revision });
      } else {
        await put(endpoint + "/" + item.id + scope, { name, value, revision: item.revision });
      }
      onSaved();
    } catch (caught) {
      if (caught instanceof ApiError && [404, 409].includes(caught.status)) onRefresh();
      setError((caught as Error).message);
      setBusy(false);
    }
  }

  return <Dialog open onOpenChange={open => { if (!open && !busy) onClose(); }}>
    <DialogContent className="library-dialog library-info-dialog" showCloseButton={!busy}>
      <DialogHeader>
        <DialogTitle>{deleting ? "删除常用信息" : item ? "编辑常用信息" : "添加常用信息"}</DialogTitle>
        <DialogDescription>{deleting ? `确认从「${title}」删除「${name}」？` : title}</DialogDescription>
      </DialogHeader>
      <form onSubmit={event => { event.preventDefault(); void save(); }}>
        {deleting ? <p>{value}</p> : <>
          <div className="library-info-field">
            <label htmlFor="library-info-name">名称</label>
            <Input id="library-info-name" required maxLength={120} value={name} onChange={event => setName(event.target.value)} />
          </div>
          <div className="library-info-field">
            <label htmlFor="library-info-value">内容</label>
            <textarea id="library-info-value" required maxLength={5000} rows={4} value={value} onChange={event => setValue(event.target.value)} />
          </div>
        </>}
        <ErrorNote error={error} />
        <div className="library-confirm">
          <Button type="button" variant="ghost" disabled={busy} onClick={onClose}>取消</Button>
          <Button type="submit" variant={deleting ? "destructive" : "default"} disabled={disabled}>
            {deleting ? "确认删除" : "保存"}
          </Button>
        </div>
      </form>
    </DialogContent>
  </Dialog>;
}
