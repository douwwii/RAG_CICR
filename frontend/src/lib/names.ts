import type { NameSummary } from "../types";

export type NameRow = { head: NameSummary; close: NameSummary[] };

/** Une ligne par groupe d’écritures voisines : la plus relevée en tête, les autres à sa suite. */
export function groupNames(names: NameSummary[]): NameRow[] {
  const rows = new Map<string, NameRow>();
  for (const name of names) {
    const key = name.group ?? name.name_id;
    const row = rows.get(key);
    if (!row) rows.set(key, { head: name, close: [] });
    else if (name.name_id === key) {
      row.close.unshift(row.head);
      row.head = name;
    } else row.close.push(name);
  }
  return [...rows.values()];
}

/** Toutes les écritures d’une ligne : nom, écritures voisines et leurs variantes. */
export function spellings(row: NameRow): string[] {
  return [row.head, ...row.close].flatMap((name) => [
    name.name,
    ...name.variants.map((variant) => variant.text),
  ]);
}
