import { Pencil, Plus, Users } from "lucide-react";
import { useState, type FormEvent } from "react";
import type { WorkspaceApi } from "../../hooks/useWorkspace";
import { useLanguage } from "../../i18n";
import { kindGroupLabel, kindLabel, kinds } from "../../lib/workspace";
import type { EntityKind, WorkspaceStatus } from "../../types";
import { RelationGraph, type GraphSelection } from "../RelationGraph";
import { Button } from "../ui/button";
import {
  ConfirmButton,
  ItemPicker,
  LinkedItems,
  StatusBadge,
  StatusChips,
  useRunner,
} from "./shared";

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

export function PeopleSection({
  workspace,
  readOnly,
  onError,
  onShowItem,
}: {
  workspace: WorkspaceApi;
  readOnly: boolean;
  onError: (message: string) => void;
  onShowItem: (id: string) => void;
}) {
  const { t } = useLanguage();
  const run = useRunner(onError);
  const data = workspace.data!;
  const [entity, setEntity] = useState<EntityDraft | null>(null);
  const [relation, setRelation] = useState<RelationDraft | null>(null);
  const [selected, setSelected] = useState<GraphSelection>(null);
  const names = new Map(data.entities.map((e) => [e.entity_id, e.name]));

  function close() {
    setEntity(null);
    setRelation(null);
    setSelected(null);
  }

  function pick(selection: GraphSelection) {
    setSelected(selection);
    if (!selection) return close();
    if (selection.type === "entity") {
      const found = data.entities.find((e) => e.entity_id === selection.id);
      if (!found) return;
      setRelation(null);
      setEntity({
        id: found.entity_id,
        kind: found.kind,
        name: found.name,
        description: found.description,
        aliases: found.aliases.join("\n"),
      });
    } else {
      const found = data.relations.find((r) => r.relation_id === selection.id);
      if (!found) return;
      setEntity(null);
      setRelation({ ...found, id: found.relation_id });
    }
  }

  async function submitEntity(event: FormEvent) {
    event.preventDefault();
    if (!entity || !entity.name.trim()) return;
    const aliases = entity.aliases
      .split("\n")
      .map((line) => line.trim())
      .filter(Boolean);
    const ok = await run(() =>
      workspace.saveEntity(entity.id, {
        kind: entity.kind,
        name: entity.name.trim(),
        description: entity.description,
        aliases,
      }),
    );
    if (ok) close();
  }

  async function submitRelation(event: FormEvent) {
    event.preventDefault();
    if (
      !relation ||
      !relation.label.trim() ||
      relation.source_entity === relation.target_entity
    )
      return;
    const ok = await run(() =>
      workspace.saveRelation(relation.id, {
        ...relation,
        label: relation.label.trim(),
      }),
    );
    if (ok) close();
  }

  const entityOptions = data.entities.map((e) => (
    <option key={e.entity_id} value={e.entity_id}>
      {e.name}
    </option>
  ));

  const entityForm = entity && (
    <form
      className="workspace-card workspace-form"
      onSubmit={(event) => void submitEntity(event)}
    >
      <h3>
        {entity.id ? t("Modifier le protagoniste") : t("Nouveau protagoniste")}
      </h3>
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
          autoFocus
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
            setEntity({ ...entity, description: event.currentTarget.value })
          }
        />
      </label>
      <label>
        <span>{t("Autres façons d’écrire ce nom, une par ligne")}</span>
        <textarea
          dir="auto"
          rows={3}
          value={entity.aliases}
          placeholder={t("Surnom, orthographe différente, initiales…")}
          onChange={(event) =>
            setEntity({ ...entity, aliases: event.currentTarget.value })
          }
        />
      </label>
      <div className="workspace-actions">
        <Button type="submit" disabled={readOnly || !entity.name.trim()}>
          {t("Enregistrer le protagoniste")}
        </Button>
        <Button type="button" variant="ghost" onClick={close}>
          {t("Annuler")}
        </Button>
        {entity.id && (
          <ConfirmButton
            disabled={readOnly}
            question={t("Supprimer ce protagoniste et ses relations ?")}
            onConfirm={() =>
              void run(() => workspace.removeEntity(entity.id!)).then(close)
            }
          />
        )}
      </div>
    </form>
  );

  const relationForm = relation && (
    <form
      className="workspace-card workspace-form"
      onSubmit={(event) => void submitRelation(event)}
    >
      <h3>
        {relation.id ? t("Modifier la relation") : t("Nouvelle relation")}
      </h3>
      <div className="workspace-relation-sentence">
        <select
          aria-label={t("Source")}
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
        <input
          dir="auto"
          maxLength={120}
          value={relation.label}
          aria-label={t("Libellé de la relation")}
          placeholder={t("est le frère de, a hébergé…")}
          onChange={(event) =>
            setRelation({ ...relation, label: event.currentTarget.value })
          }
        />
        <select
          aria-label={t("Cible")}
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
      </div>
      {relation.source_entity === relation.target_entity && (
        <p className="workspace-hint" role="status">
          {t("Choisissez deux protagonistes différents.")}
        </p>
      )}
      <StatusChips
        value={relation.status}
        onChange={(status) => setRelation({ ...relation, status })}
      />
      <label>
        <span>{t("Votre annotation")}</span>
        <textarea
          dir="auto"
          rows={2}
          maxLength={5000}
          value={relation.comment}
          onChange={(event) =>
            setRelation({ ...relation, comment: event.currentTarget.value })
          }
        />
      </label>
      <ItemPicker
        items={data.items}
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
        <Button type="button" variant="ghost" onClick={close}>
          {t("Annuler")}
        </Button>
        {relation.id && (
          <ConfirmButton
            disabled={readOnly}
            question={t("Supprimer cette relation ?")}
            onConfirm={() =>
              void run(() => workspace.removeRelation(relation.id!)).then(close)
            }
          />
        )}
      </div>
    </form>
  );

  return (
    <>
      <div className="workspace-section-actions">
        <Button
          type="button"
          disabled={readOnly}
          onClick={() => {
            close();
            setEntity({
              id: null,
              kind: "person",
              name: "",
              description: "",
              aliases: "",
            });
          }}
        >
          <Plus size={15} aria-hidden="true" />
          {t("Nouveau protagoniste")}
        </Button>
        <Button
          type="button"
          variant="outline"
          disabled={readOnly || data.entities.length < 2}
          title={
            data.entities.length < 2
              ? t("Ajoutez d’abord deux protagonistes.")
              : undefined
          }
          onClick={() => {
            close();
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
      </div>
      {!data.entities.length && !entity && (
        <div className="empty-state">
          <Users size={26} aria-hidden="true" />
          <h3>{t("Aucun protagoniste")}</h3>
          <p>
            {t(
              "Ajoutez les personnes, lieux et organisations de l’affaire, avec les différentes façons dont leur nom est écrit dans les pièces. Reliez-les ensuite pour voir le schéma des liens.",
            )}
          </p>
        </div>
      )}
      <div className={`people-layout ${entity || relation ? "has-form" : ""}`}>
        <div className="people-main">
          {data.entities.length > 0 && (
            <RelationGraph
              entities={data.entities}
              relations={data.relations}
              selected={selected}
              onSelect={pick}
            />
          )}
          {kinds.map((kind) => {
            const group = data.entities.filter((e) => e.kind === kind);
            if (!group.length) return null;
            return (
              <div key={kind} className="workspace-group">
                <h3>
                  {t(kindGroupLabel[kind])} ({group.length})
                </h3>
                <ul>
                  {group.map((e) => (
                    <li
                      key={e.entity_id}
                      className={`workspace-entity ${selected?.type === "entity" && selected.id === e.entity_id ? "is-selected" : ""}`}
                    >
                      <div>
                        <strong dir="auto">{e.name}</strong>
                        {e.aliases.length > 0 && (
                          <small dir="auto">
                            {" "}
                            {t("Aussi écrit")} : {e.aliases.join(" ; ")}
                          </small>
                        )}
                        {e.description && <p dir="auto">{e.description}</p>}
                      </div>
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        disabled={readOnly}
                        aria-label={`${t("Modifier")} : ${e.name}`}
                        title={t("Modifier")}
                        onClick={() =>
                          pick({ type: "entity", id: e.entity_id })
                        }
                      >
                        <Pencil size={15} aria-hidden="true" />
                      </Button>
                    </li>
                  ))}
                </ul>
              </div>
            );
          })}
          {data.relations.length > 0 && (
            <div className="workspace-group">
              <h3>
                {t("Relations")} ({data.relations.length})
              </h3>
              <ul className="workspace-relations">
                {data.relations.map((r) => (
                  <li
                    key={r.relation_id}
                    className="workspace-relation"
                    data-status={r.status}
                  >
                    <div>
                      <span dir="auto">
                        <strong>{names.get(r.source_entity)}</strong>{" "}
                        <em>{r.label}</em>{" "}
                        <strong>{names.get(r.target_entity)}</strong>
                      </span>
                      <StatusBadge status={r.status} />
                      {r.comment && <p dir="auto">{r.comment}</p>}
                      <LinkedItems
                        ids={r.item_ids}
                        items={data.items}
                        onShow={onShowItem}
                      />
                    </div>
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      disabled={readOnly}
                      aria-label={`${t("Modifier")} : ${r.label}`}
                      title={t("Modifier")}
                      onClick={() =>
                        pick({ type: "relation", id: r.relation_id })
                      }
                    >
                      <Pencil size={15} aria-hidden="true" />
                    </Button>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
        {(entity || relation) && (
          <aside className="people-form">
            {entityForm}
            {relationForm}
          </aside>
        )}
      </div>
    </>
  );
}
