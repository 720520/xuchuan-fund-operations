export type Entry = {
  id: string;
  parent_id: string | null;
  name: string;
  document_id: string | null;
  filename: string | null;
  size: number | null;
  created_at: string;
  revision: number;
};

export function folderPath(folders: Map<string, Entry>, id: string | null) {
  const path: Entry[] = [];
  while (id) {
    const folder = folders.get(id);
    if (!folder || path.includes(folder)) break;
    path.unshift(folder);
    id = folder.parent_id;
  }
  return path;
}

export function folderMap(entries: Entry[]) {
  return new Map(entries.filter(item => !item.document_id).map(item => [item.id, item]));
}

export function visibleEntries(entries: Entry[], folders: Map<string, Entry>, parent: string | null, query: string) {
  const term = query.trim().toLowerCase();
  return entries.filter(item => {
    if (!term) return item.parent_id === parent;
    if (!item.name.toLowerCase().includes(term) && !item.filename?.toLowerCase().includes(term)) return false;
    return !parent || folderPath(folders, item.parent_id).some(folder => folder.id === parent);
  }).sort((a, b) => Number(!!a.document_id) - Number(!!b.document_id));
}

export function moveTargets(entries: Entry[], moving?: Entry) {
  const folders = folderMap(entries);
  return [...folders.values()].map(item => folderPath(folders, item.id))
    .filter(path => !path.some(item => item.id === moving?.id))
    .map(path => ({ id: path[path.length - 1].id, name: path.map(item => item.name).join(" / ") }))
    .sort((a, b) => a.name.localeCompare(b.name, "zh-CN"));
}
