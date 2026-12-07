import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type {
  EntityKind,
  HistoryDetails,
  HistoryEntry,
  HistoryKind,
  WorkspaceEvent,
  WorkspaceEventValues,
  Workspace,
  WorkspaceEntity,
  WorkspaceItem,
  WorkspaceNote,
  WorkspacePin,
  WorkspaceRelation,
  WorkspaceStatus,
} from "../types";

const OCR_WORKSPACE = "__ocr_workspace__";

/** Remplace (par identifiant) ou ajoute une ressource renvoyée par le serveur. */
function upsert<T>(list: T[], value: T, key: (entry: T) => string): T[] {
  const id = key(value);
  return list.some((entry) => key(entry) === id)
    ? list.map((entry) => (key(entry) === id ? value : entry))
    : [...list, value];
}

/** Ordre du serveur : dates connues d’abord, puis date de création. */
function sortEvents(events: WorkspaceEvent[]) {
  return [...events].sort((a, b) =>
    Number(a.date_start === null) - Number(b.date_start === null) ||
    (a.date_start ?? "").localeCompare(b.date_start ?? "") ||
    a.created_at.localeCompare(b.created_at));
}

export function useWorkspace(dossier: string) {
  const [snapshot, setSnapshot] = useState<{
    dossier: string;
    data: Workspace | null;
    error: string;
  } | null>(null);
  const latest = useRef(0);
  const enabled = !!dossier && dossier !== OCR_WORKSPACE;

  const reload = useCallback(async () => {
    if (!enabled) return;
    const request = ++latest.current;
    try {
      const data = await api.workspace(dossier);
      // Un serveur antérieur au journal ne renvoie pas « history ».
      if (request === latest.current)
        setSnapshot({ dossier, data: { ...data, history: data.history ?? [] }, error: "" });
    } catch (e) {
      if (request === latest.current) {
        setSnapshot((previous) => ({
          dossier,
          data: previous?.dossier === dossier ? previous.data : null,
          error: (e as Error).message,
        }));
      }
    }
  }, [dossier, enabled]);

  // Un seul chargement par dossier : aucune relecture périodique.
  useEffect(() => {
    void reload();
    return () => {
      latest.current++;
    };
  }, [reload]);

  const current = snapshot?.dossier === dossier ? snapshot : null;
  const data = current?.data ?? null;

  /** Applique localement le résultat d’une écriture réussie, si le dossier n’a pas changé. */
  function apply(change: (data: Workspace) => Workspace) {
    setSnapshot((previous) =>
      previous?.dossier === dossier && previous.data
        ? { ...previous, data: change(previous.data) }
        : previous,
    );
  }

  return {
    data,
    error: current?.error ?? "",
    loading: enabled && !current,
    reload,
    /** Élément déjà épinglé pour cette pièce et ce texte, le cas échéant. */
    find: (documentId: string, text: string) =>
      data?.items.find(
        (item) => item.document_id === documentId && item.text === text,
      ),
    async pin(values: WorkspacePin): Promise<WorkspaceItem> {
      const item = await api.pinItem(dossier, values);
      apply((d) => ({ ...d, items: upsert(d.items, item, (i) => i.item_id) }));
      return item;
    },
    async updateItem(
      id: string,
      values: { status?: WorkspaceStatus; comment?: string },
    ) {
      const item = await api.updateItem(dossier, id, values);
      apply((d) => ({ ...d, items: upsert(d.items, item, (i) => i.item_id) }));
    },
    async removeItem(id: string) {
      await api.deleteWorkspaceItem(dossier, id);
      const without = (ids: string[]) => ids.filter((value) => value !== id);
      apply((d) => ({
        ...d,
        items: d.items.filter((item) => item.item_id !== id),
        notes: d.notes.map((note) => ({
          ...note,
          item_ids: without(note.item_ids),
        })),
        relations: d.relations.map((r) => ({
          ...r,
          item_ids: without(r.item_ids),
        })),
        events: d.events.map((e) => ({ ...e, item_ids: without(e.item_ids) })),
      }));
    },
    async saveNote(
      id: string | null,
      values: { title: string; body: string; item_ids: string[] },
    ) {
      const note: WorkspaceNote = id
        ? await api.updateNote(dossier, id, values)
        : await api.createNote(dossier, values);
      apply((d) => ({ ...d, notes: upsert(d.notes, note, (n) => n.note_id) }));
      return note;
    },
    async removeNote(id: string) {
      await api.deleteNote(dossier, id);
      apply((d) => ({
        ...d,
        notes: d.notes.filter((note) => note.note_id !== id),
      }));
    },
    async saveEntity(
      id: string | null,
      values: {
        kind: EntityKind;
        name: string;
        description: string;
        aliases: string[];
      },
    ) {
      const entity: WorkspaceEntity = id
        ? await api.updateEntity(dossier, id, {
            name: values.name,
            description: values.description,
            aliases: values.aliases,
          })
        : await api.createEntity(dossier, values);
      apply((d) => ({
        ...d,
        entities: upsert(d.entities, entity, (e) => e.entity_id),
      }));
      return entity;
    },
    async removeEntity(id: string) {
      await api.deleteEntity(dossier, id);
      apply((d) => ({
        ...d,
        entities: d.entities.filter((entity) => entity.entity_id !== id),
        relations: d.relations.filter(
          (r) => r.source_entity !== id && r.target_entity !== id,
        ),
        events: d.events.map((e) => ({
          ...e,
          entity_ids: e.entity_ids.filter((value) => value !== id),
        })),
      }));
    },
    async saveRelation(
      id: string | null,
      values: {
        source_entity: string;
        target_entity: string;
        label: string;
        status: WorkspaceStatus;
        comment: string;
        item_ids: string[];
      },
    ) {
      const relation: WorkspaceRelation = id
        ? await api.updateRelation(dossier, id, {
            label: values.label,
            status: values.status,
            comment: values.comment,
            item_ids: values.item_ids,
          })
        : await api.createRelation(dossier, values);
      apply((d) => ({
        ...d,
        relations: upsert(d.relations, relation, (r) => r.relation_id),
      }));
      return relation;
    },
    async saveEvent(id: string | null, values: WorkspaceEventValues) {
      const event: WorkspaceEvent = id
        ? await api.updateEvent(dossier, id, values)
        : await api.createEvent(dossier, values);
      apply((d) => ({
        ...d,
        events: sortEvents(upsert(d.events, event, (e) => e.event_id)),
      }));
      return event;
    },
    async removeEvent(id: string) {
      await api.deleteEvent(dossier, id);
      apply((d) => ({ ...d, events: d.events.filter((e) => e.event_id !== id) }));
    },
    /** Ajoute une trace au journal ; un échec n’interrompt jamais le travail en cours. */
    async record(kind: HistoryKind, question: string, details: HistoryDetails, resultCount: number) {
      if (!enabled) return null;
      try {
        const entry = await api.addHistory(dossier, { kind, question, details, result_count: resultCount });
        apply((d) => ({ ...d, history: [entry, ...(d.history ?? []).filter((h) => h.entry_id !== entry.entry_id)] }));
        return entry;
      } catch {
        return null;
      }
    },
    async removeHistory(id: string) {
      await api.deleteHistory(dossier, id);
      apply((d) => ({ ...d, history: (d.history ?? []).filter((h: HistoryEntry) => h.entry_id !== id) }));
    },
    async clearHistory() {
      await api.clearHistory(dossier);
      apply((d) => ({ ...d, history: [] }));
    },
    async removeRelation(id: string) {
      await api.deleteRelation(dossier, id);
      apply((d) => ({
        ...d,
        relations: d.relations.filter((r) => r.relation_id !== id),
      }));
    },
  };
}

export type WorkspaceApi = ReturnType<typeof useWorkspace>;
