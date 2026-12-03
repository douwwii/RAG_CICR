import {
  Download,
  Pencil,
  Plus,
  Trash2,
  Users,
  StickyNote,
  Pin,
} from "lucide-react";
import { useState, type FormEvent } from "react";
import { api } from "../api/client";
import type { WorkspaceApi } from "../hooks/useWorkspace";
import { useLanguage } from "../i18n";
import {
  kindGroupLabel,
  kindLabel,
  kinds,
  originLabel,
  statusLabel,
  statuses,
} from "../lib/workspace";
import type {
  DocumentLanguage,
  EntityKind,
  Selection,
  WorkspaceItem,
  WorkspaceNote,
  WorkspaceStatus,
} from "../types";
import { TranslatableExcerpt } from "./ExcerptTranslations";
import { RelationGraph, type GraphSelection } from "./RelationGraph";
import { Button } from "./ui/button";

type NoteDraft = {
  id: string | null;
  title: string;
  body: string;
  item_ids: string[];
};
type EntityDraft = {
  id: string | null;
  kind: EntityKind;
  name: string;
  description: string;
  aliases: string;
};
type RelationDraft = {
  id: string | null;
  source_entity: string;
  target_entity: string;
  label: string;
  status: WorkspaceStatus;
  comment: string;
  item_ids: string[];
};

const emptyEntity: EntityDraft = {
  id: null,
  kind: "person",
  name: "",
  description: "",
  aliases: "",
};

function excerptLabel(item: WorkspaceItem) {
  const text = item.text.length > 70 ? item.text.slice(0, 69) + "…" : item.text;
  return `${item.document_name} — ${text}`;
}

function toggle(list: string[], value: string, checked: boolean) {
  return checked
    ? [...list.filter((id) => id !== value), value]
    : list.filter((id) => id !== value);
}

function ItemPicker({
  items,
  selected,
  onChange,
  disabled,
}: {
  items: WorkspaceItem[];
  selected: string[];
  onChange: (ids: string[]) => void;
  disabled: boolean;
}) {
  const { t } = useLanguage();
  if (!items.length)
    return (
      <p className="workspace-empty">{t("Aucun passage épinglé à lier.")}</p>
    );
  return (
    <fieldset className="workspace-picker" disabled={disabled}>
      <legend>{t("Passages à l’appui")}</legend>
      {items.map((item) => (
        <label key={item.item_id}>
          <input
            type="checkbox"
            checked={selected.includes(item.item_id)}
            onChange={(event) =>
              onChange(
                toggle(selected, item.item_id, event.currentTarget.checked),
              )
            }
          />
          <span dir="auto">{excerptLabel(item)}</span>
        </label>
      ))}
    </fieldset>
  );
}

function ItemCard({
  item,
  dossier,
  documentLanguage,
  readOnly,
  workspace,
  onOpen,
  onError,
}: {
  item: WorkspaceItem;
  dossier: string;
  documentLanguage?: DocumentLanguage | null;
  readOnly: boolean;
  workspace: WorkspaceApi;
  onOpen: (selection: Selection) => void;
  onError: (message: string) => void;
}) {
  const { t } = useLanguage();
  const unavailable = item.source_state !== "present";
  async function run(action: () => Promise<unknown>) {
    onError("");
    try {
      await action();
    } catch (e) {
      onError((e as Error).message);
    }
  }
  return (
    <article
      className="workspace-card workspace-item"
      data-status={item.status}
    >
      <header className="workspace-card-head">
        <strong dir="auto">{item.document_name}</strong>
        {item.page && (
          <small>
            {t("Page")} {item.page}
          </small>
        )}
        {item.content_kind === "image_description" && (
          <small>{t("Description d’image")}</small>
        )}
        <span className="workspace-tag workspace-tag-source">
          {t("Extrait de la pièce")}
        </span>
      </header>
      {item.source_state === "moved" && (
        <p className="workspace-banner" role="status">
          {t("Pièce déplacée vers un autre dossier")}
        </p>
      )}
      {item.source_state === "deleted" && (
        <p className="workspace-banner" role="status">
          {t("Pièce supprimée du dossier")}
        </p>
      )}
      <TranslatableExcerpt
        className="workspace-quote"
        dossier={dossier}
        documentLanguage={documentLanguage}
        text={item.text}
      />
      <p className="workspace-origin">
        {t("Origine")} : {t(originLabel[item.origin])}
        {item.question && (
          <>
            {" "}
            · {t("Question")} : <span dir="auto">{item.question}</span>
          </>
        )}
      </p>
      <div className="workspace-fields">
        <label>
          <span>{t("Statut")}</span>
          <select
            value={item.status}
            disabled={readOnly}
            onChange={(event) =>
              void run(() =>
                workspace.updateItem(item.item_id, {
                  status: event.currentTarget.value as WorkspaceStatus,
                }),
              )
            }
          >
            {statuses.map((status) => (
              <option key={status} value={status}>
                {t(statusLabel[status])}
              </option>
            ))}
          </select>
        </label>
        <label className="workspace-comment">
          <span>
            {t("Annotation")}{" "}
            <span className="workspace-tag">{t("Écrit par l’enquêteur")}</span>
          </span>
          <textarea
            key={item.updated_at}
            dir="auto"
            rows={2}
            maxLength={5000}
            defaultValue={item.comment}
            disabled={readOnly}
            onBlur={(event) => {
              const value = event.currentTarget.value;
              if (value !== item.comment)
                void run(() =>
                  workspace.updateItem(item.item_id, { comment: value }),
                );
            }}
          />
        </label>
      </div>
      <div className="workspace-actions">
        <Button
          type="button"
          variant="outline"
          disabled={unavailable}
          onClick={() =>
            onOpen({
              dossier_id: item.dossier_id,
              document_id: item.document_id,
              name: item.document_name,
              page: item.page ?? 1,
              start: item.start ?? undefined,
              end: item.end ?? undefined,
              text: item.text,
              content_kind: item.content_kind ?? undefined,
              has_original_pdf: item.has_original_pdf,
            })
          }
        >
          {t("Voir dans le document")}
        </Button>
        <Button
          type="button"
          variant="ghost"
          disabled={readOnly}
          onClick={() => void run(() => workspace.removeItem(item.item_id))}
        >
          <Trash2 size={15} aria-hidden="true" />
          {t("Retirer")}
        </Button>
      </div>
    </article>
  );
}

export function WorkspacePanel({
  dossier,
  documentLanguage,
  workspace,
  readOnly = false,
  onOpen,
}: {
  dossier: string;
  documentLanguage?: DocumentLanguage | null;
  workspace: WorkspaceApi;
  readOnly?: boolean;
  onOpen: (selection: Selection) => void;
}) {
  const { t } = useLanguage();
  const { data } = workspace;
  const [error, setError] = useState("");
  const [statusFilter, setStatusFilter] = useState<WorkspaceStatus | "all">(
    "all",
  );
  const [documentFilter, setDocumentFilter] = useState("all");
  const [note, setNote] = useState<NoteDraft | null>(null);
  const [entity, setEntity] = useState<EntityDraft | null>(null);
  const [relation, setRelation] = useState<RelationDraft | null>(null);
  const [selected, setSelected] = useState<GraphSelection>(null);

  async function run(action: () => Promise<unknown>) {
    setError("");
    try {
      await action();
      return true;
    } catch (e) {
      setError((e as Error).message);
      return false;
    }
  }

  if (!data) {
    return (
      <section className="workspace-panel" aria-label={t("Carnet")}>
        {workspace.error ? (
          <p className="workspace-error" role="alert">
            {workspace.error}
          </p>
        ) : (
          <p className="workspace-empty" role="status">
            {t("Chargement…")}
          </p>
        )}
      </section>
    );
  }

  const items = data.items;
  const names = new Map(data.entities.map((e) => [e.entity_id, e.name]));
  const documents = [
    ...new Map(items.map((item) => [item.document_id, item.document_name])),
  ];
  const shown = items.filter(
    (item) =>
      (statusFilter === "all" || item.status === statusFilter) &&
      (documentFilter === "all" || item.document_id === documentFilter),
  );

  function editNote(value: WorkspaceNote) {
    setNote({
      id: value.note_id,
      title: value.title,
      body: value.body,
      item_ids: value.item_ids,
    });
  }

  async function submitNote(event: FormEvent) {
    event.preventDefault();
    if (!note || !note.title.trim()) return;
    const saved = await run(() =>
      workspace.saveNote(note.id, {
        title: note.title.trim(),
        body: note.body,
        item_ids: note.item_ids,
      }),
    );
    if (saved) setNote(null);
  }

  function pick(selection: GraphSelection) {
    setSelected(selection);
    if (!selection) return;
    if (selection.type === "entity") {
      const found = data!.entities.find((e) => e.entity_id === selection.id);
      if (found) {
        setRelation(null);
        setEntity({
          id: found.entity_id,
          kind: found.kind,
          name: found.name,
          description: found.description,
          aliases: found.aliases.join("\n"),
        });
      }
    } else {
      const found = data!.relations.find((r) => r.relation_id === selection.id);
      if (found) {
        setEntity(null);
        setRelation({
          id: found.relation_id,
          source_entity: found.source_entity,
          target_entity: found.target_entity,
          label: found.label,
          status: found.status,
          comment: found.comment,
          item_ids: found.item_ids,
        });
      }
    }
  }

  async function submitEntity(event: FormEvent) {
    event.preventDefault();
    if (!entity || !entity.name.trim()) return;
    const aliases = entity.aliases
      .split("\n")
      .map((line) => line.trim())
      .filter(Boolean);
    const saved = await run(() =>
      workspace.saveEntity(entity.id, {
        kind: entity.kind,
        name: entity.name.trim(),
        description: entity.description,
        aliases,
      }),
    );
    if (saved) {
      setEntity(null);
      setSelected(null);
    }
  }

  async function submitRelation(event: FormEvent) {
    event.preventDefault();
    if (
      !relation ||
      !relation.label.trim() ||
      relation.source_entity === relation.target_entity
    )
      return;
    const saved = await run(() =>
      workspace.saveRelation(relation.id, {
        ...relation,
        label: relation.label.trim(),
      }),
    );
    if (saved) {
      setRelation(null);
      setSelected(null);
    }
  }

  const entityOptions = data.entities.map((e) => (
    <option key={e.entity_id} value={e.entity_id}>
      {e.name}
    </option>
  ));

  return (
    <section className="workspace-panel" aria-label={t("Carnet")}>
      <div className="workspace-toolbar">
        <p className="workspace-intro">
          {t(
            "Ce que vous conservez ici est écrit ou validé par vous. Les passages gardent une copie exacte de leur texte.",
          )}
        </p>
        <Button asChild variant="outline">
          <a href={api.workspaceExport(dossier)} download>
            <Download size={15} aria-hidden="true" />
            {t("Exporter le carnet")}
          </a>
        </Button>
      </div>
      {readOnly && (
        <p className="workspace-banner" role="status">
          {t("Dossier archivé : le carnet est en lecture seule.")}
        </p>
      )}
      {error && (
        <p className="workspace-error" role="alert">
          {error}
        </p>
      )}

      <section
        className="workspace-section"
        aria-labelledby="workspace-items-title"
      >
        <h2 id="workspace-items-title">
          <Pin size={18} aria-hidden="true" />
          {t("Passages épinglés")} ({items.length})
        </h2>
        {items.length > 0 && (
          <div className="workspace-filters">
            <label>
              <span>{t("Statut")}</span>
              <select
                value={statusFilter}
                onChange={(event) =>
                  setStatusFilter(
                    event.currentTarget.value as WorkspaceStatus | "all",
                  )
                }
              >
                <option value="all">{t("Tous les statuts")}</option>
                {statuses.map((status) => (
                  <option key={status} value={status}>
                    {t(statusLabel[status])}
                  </option>
                ))}
              </select>
            </label>
            <label>
              <span>{t("Pièce")}</span>
              <select
                value={documentFilter}
                onChange={(event) =>
                  setDocumentFilter(event.currentTarget.value)
                }
              >
                <option value="all">{t("Toutes les pièces")}</option>
                {documents.map(([id, name]) => (
                  <option key={id} value={id}>
                    {name}
                  </option>
                ))}
              </select>
            </label>
          </div>
        )}
        {!items.length && (
          <p className="workspace-empty">
            {t(
              "Aucun passage épinglé. Épinglez un résultat de recherche ou un constat d’analyse pour le conserver ici.",
            )}
          </p>
        )}
        {items.length > 0 && !shown.length && (
          <p className="workspace-empty">
            {t("Aucun passage ne correspond à ces filtres.")}
          </p>
        )}
        {shown.map((item) => (
          <ItemCard
            key={item.item_id}
            item={item}
            dossier={dossier}
            documentLanguage={documentLanguage}
            readOnly={readOnly}
            workspace={workspace}
            onOpen={onOpen}
            onError={setError}
          />
        ))}
      </section>

      <section
        className="workspace-section"
        aria-labelledby="workspace-notes-title"
      >
        <h2 id="workspace-notes-title">
          <StickyNote size={18} aria-hidden="true" />
          {t("Notes")} ({data.notes.length})
        </h2>
        {data.notes.map((entry) => (
          <article
            key={entry.note_id}
            className="workspace-card workspace-note"
          >
            <header className="workspace-card-head">
              <strong dir="auto">{entry.title}</strong>
              <span className="workspace-tag">
                {t("Écrit par l’enquêteur")}
              </span>
            </header>
            {entry.body && (
              <p className="workspace-body" dir="auto">
                {entry.body}
              </p>
            )}
            {entry.item_ids.length > 0 && (
              <ul className="workspace-linked">
                {entry.item_ids.map((id) => {
                  const linked = items.find((item) => item.item_id === id);
                  return linked ? (
                    <li key={id} dir="auto">
                      {excerptLabel(linked)}
                    </li>
                  ) : null;
                })}
              </ul>
            )}
            <div className="workspace-actions">
              <Button
                type="button"
                variant="outline"
                disabled={readOnly}
                onClick={() => editNote(entry)}
              >
                <Pencil size={15} aria-hidden="true" />
                {t("Modifier")}
              </Button>
              <Button
                type="button"
                variant="ghost"
                disabled={readOnly}
                onClick={() => {
                  if (window.confirm(t("Supprimer cette note ?")))
                    void run(() => workspace.removeNote(entry.note_id));
                }}
              >
                <Trash2 size={15} aria-hidden="true" />
                {t("Supprimer")}
              </Button>
            </div>
          </article>
        ))}
        {note ? (
          <form
            className="workspace-card workspace-form"
            onSubmit={(event) => void submitNote(event)}
          >
            <label>
              <span>{t("Titre")}</span>
              <input
                dir="auto"
                maxLength={200}
                value={note.title}
                onChange={(event) =>
                  setNote({ ...note, title: event.currentTarget.value })
                }
              />
            </label>
            <label>
              <span>{t("Texte de la note")}</span>
              <textarea
                dir="auto"
                rows={6}
                maxLength={50000}
                value={note.body}
                onChange={(event) =>
                  setNote({ ...note, body: event.currentTarget.value })
                }
              />
            </label>
            <ItemPicker
              items={items}
              selected={note.item_ids}
              disabled={readOnly}
              onChange={(ids) => setNote({ ...note, item_ids: ids })}
            />
            <div className="workspace-actions">
              <Button type="submit" disabled={readOnly || !note.title.trim()}>
                {t("Enregistrer la note")}
              </Button>
              <Button
                type="button"
                variant="ghost"
                onClick={() => setNote(null)}
              >
                {t("Annuler")}
              </Button>
            </div>
          </form>
        ) : (
          <Button
            type="button"
            variant="outline"
            disabled={readOnly}
            onClick={() =>
              setNote({ id: null, title: "", body: "", item_ids: [] })
            }
          >
            <Plus size={15} aria-hidden="true" />
            {t("Nouvelle note")}
          </Button>
        )}
      </section>

      <section
        className="workspace-section"
        aria-labelledby="workspace-entities-title"
      >
        <h2 id="workspace-entities-title">
          <Users size={18} aria-hidden="true" />
          {t("Protagonistes et relations")}
        </h2>
        <RelationGraph
          entities={data.entities}
          relations={data.relations}
          selected={selected}
          onSelect={pick}
        />

        {kinds.map((kind) => {
          const group = data.entities.filter((e) => e.kind === kind);
          if (!group.length) return null;
          return (
            <div key={kind} className="workspace-group">
              <h3>{t(kindGroupLabel[kind])}</h3>
              <ul>
                {group.map((e) => (
                  <li key={e.entity_id} className="workspace-entity">
                    <div>
                      <strong dir="auto">{e.name}</strong>
                      <span className="workspace-tag">
                        {t("Écrit par l’enquêteur")}
                      </span>
                      {e.aliases.length > 0 && (
                        <small dir="auto">
                          {" "}
                          {t("Variantes")} : {e.aliases.join(" ; ")}
                        </small>
                      )}
                      {e.description && <p dir="auto">{e.description}</p>}
                    </div>
                    <Button
                      type="button"
                      variant="ghost"
                      disabled={readOnly}
                      aria-label={`${t("Modifier")} : ${e.name}`}
                      onClick={() => pick({ type: "entity", id: e.entity_id })}
                    >
                      <Pencil size={15} aria-hidden="true" />
                    </Button>
                  </li>
                ))}
              </ul>
            </div>
          );
        })}

        {entity ? (
          <form
            className="workspace-card workspace-form"
            onSubmit={(event) => void submitEntity(event)}
          >
            <label>
              <span>{t("Type")}</span>
              <select
                value={entity.kind}
                disabled={entity.id !== null}
                onChange={(event) =>
                  setEntity({
                    ...entity,
                    kind: event.currentTarget.value as EntityKind,
                  })
                }
              >
                {kinds.map((kind) => (
                  <option key={kind} value={kind}>
                    {t(kindLabel[kind])}
                  </option>
                ))}
              </select>
            </label>
            <label>
              <span>{t("Nom")}</span>
              <input
                dir="auto"
                maxLength={200}
                value={entity.name}
                onChange={(event) =>
                  setEntity({ ...entity, name: event.currentTarget.value })
                }
              />
            </label>
            <label>
              <span>{t("Description")}</span>
              <textarea
                dir="auto"
                rows={3}
                maxLength={5000}
                value={entity.description}
                onChange={(event) =>
                  setEntity({
                    ...entity,
                    description: event.currentTarget.value,
                  })
                }
              />
            </label>
            <label>
              <span>{t("Variantes du nom, une par ligne")}</span>
              <textarea
                dir="auto"
                rows={3}
                value={entity.aliases}
                onChange={(event) =>
                  setEntity({ ...entity, aliases: event.currentTarget.value })
                }
              />
            </label>
            <div className="workspace-actions">
              <Button type="submit" disabled={readOnly || !entity.name.trim()}>
                {t("Enregistrer le protagoniste")}
              </Button>
              <Button
                type="button"
                variant="ghost"
                onClick={() => {
                  setEntity(null);
                  setSelected(null);
                }}
              >
                {t("Annuler")}
              </Button>
              {entity.id && (
                <Button
                  type="button"
                  variant="ghost"
                  disabled={readOnly}
                  onClick={() => {
                    if (
                      !window.confirm(
                        t("Supprimer ce protagoniste et ses relations ?"),
                      )
                    )
                      return;
                    void run(() => workspace.removeEntity(entity.id!)).then(
                      () => {
                        setEntity(null);
                        setSelected(null);
                      },
                    );
                  }}
                >
                  <Trash2 size={15} aria-hidden="true" />
                  {t("Supprimer")}
                </Button>
              )}
            </div>
          </form>
        ) : (
          <Button
            type="button"
            variant="outline"
            disabled={readOnly}
            onClick={() => {
              setRelation(null);
              setSelected(null);
              setEntity(emptyEntity);
            }}
          >
            <Plus size={15} aria-hidden="true" />
            {t("Nouveau protagoniste")}
          </Button>
        )}

        <h3>
          {t("Relations")} ({data.relations.length})
        </h3>
        {data.relations.length > 0 && (
          <ul className="workspace-relations">
            {data.relations.map((r) => (
              <li
                key={r.relation_id}
                className="workspace-relation"
                data-status={r.status}
              >
                <span dir="auto">
                  {names.get(r.source_entity)} → <em>{r.label}</em> →{" "}
                  {names.get(r.target_entity)}
                </span>
                <small>
                  {t(statusLabel[r.status])}
                  {r.item_ids.length > 0 &&
                    ` · ${r.item_ids.length} ${t("passage(s)")}`}
                </small>
                <Button
                  type="button"
                  variant="ghost"
                  disabled={readOnly}
                  aria-label={`${t("Modifier")} : ${r.label}`}
                  onClick={() => pick({ type: "relation", id: r.relation_id })}
                >
                  <Pencil size={15} aria-hidden="true" />
                </Button>
              </li>
            ))}
          </ul>
        )}
        {relation ? (
          <form
            className="workspace-card workspace-form"
            onSubmit={(event) => void submitRelation(event)}
          >
            <div className="workspace-fields">
              <label>
                <span>{t("Source")}</span>
                <select
                  value={relation.source_entity}
                  disabled={relation.id !== null}
                  onChange={(event) =>
                    setRelation({
                      ...relation,
                      source_entity: event.currentTarget.value,
                    })
                  }
                >
                  {entityOptions}
                </select>
              </label>
              <label>
                <span>{t("Cible")}</span>
                <select
                  value={relation.target_entity}
                  disabled={relation.id !== null}
                  onChange={(event) =>
                    setRelation({
                      ...relation,
                      target_entity: event.currentTarget.value,
                    })
                  }
                >
                  {entityOptions}
                </select>
              </label>
            </div>
            <label>
              <span>{t("Libellé de la relation")}</span>
              <input
                dir="auto"
                maxLength={120}
                value={relation.label}
                placeholder={t("frère de, a hébergé…")}
                onChange={(event) =>
                  setRelation({ ...relation, label: event.currentTarget.value })
                }
              />
            </label>
            <label>
              <span>{t("Statut")}</span>
              <select
                value={relation.status}
                onChange={(event) =>
                  setRelation({
                    ...relation,
                    status: event.currentTarget.value as WorkspaceStatus,
                  })
                }
              >
                {statuses.map((status) => (
                  <option key={status} value={status}>
                    {t(statusLabel[status])}
                  </option>
                ))}
              </select>
            </label>
            <label>
              <span>{t("Annotation")}</span>
              <textarea
                dir="auto"
                rows={2}
                maxLength={5000}
                value={relation.comment}
                onChange={(event) =>
                  setRelation({
                    ...relation,
                    comment: event.currentTarget.value,
                  })
                }
              />
            </label>
            <ItemPicker
              items={items}
              selected={relation.item_ids}
              disabled={readOnly}
              onChange={(ids) => setRelation({ ...relation, item_ids: ids })}
            />
            <div className="workspace-actions">
              <Button
                type="submit"
                disabled={
                  readOnly ||
                  !relation.label.trim() ||
                  !relation.source_entity ||
                  relation.source_entity === relation.target_entity
                }
              >
                {t("Enregistrer la relation")}
              </Button>
              <Button
                type="button"
                variant="ghost"
                onClick={() => {
                  setRelation(null);
                  setSelected(null);
                }}
              >
                {t("Annuler")}
              </Button>
              {relation.id && (
                <Button
                  type="button"
                  variant="ghost"
                  disabled={readOnly}
                  onClick={() => {
                    if (!window.confirm(t("Supprimer cette relation ?")))
                      return;
                    void run(() => workspace.removeRelation(relation.id!)).then(
                      () => {
                        setRelation(null);
                        setSelected(null);
                      },
                    );
                  }}
                >
                  <Trash2 size={15} aria-hidden="true" />
                  {t("Supprimer")}
                </Button>
              )}
            </div>
          </form>
        ) : (
          <Button
            type="button"
            variant="outline"
            disabled={readOnly || data.entities.length < 2}
            onClick={() => {
              setEntity(null);
              setSelected(null);
              setRelation({
                id: null,
                source_entity: data.entities[0]?.entity_id ?? "",
                target_entity: data.entities[1]?.entity_id ?? "",
                label: "",
                status: "to_check",
                comment: "",
                item_ids: [],
              });
            }}
          >
            <Plus size={15} aria-hidden="true" />
            {t("Nouvelle relation")}
          </Button>
        )}
      </section>
    </section>
  );
}
