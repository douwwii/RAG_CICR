import { ArrowRight, IdCard, Pencil, Plus, Users } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { useNames } from "../../hooks/useNames";
import type { WorkspaceApi } from "../../hooks/useWorkspace";
import { useLanguage } from "../../i18n";
import {
  kindGroupLabel,
  kindLabel,
  kinds,
  roleLabel,
  roles,
} from "../../lib/workspace";
import type {
  DocumentLanguage,
  EntityKind,
  EntityRole,
  NameSummary,
  Selection,
  WorkspaceEntity,
  WorkspaceStatus,
} from "../../types";
import { RelationGraph, type GraphSelection } from "../RelationGraph";
import { Button } from "../ui/button";
import { DetectedNames } from "./DetectedNames";
import { ProfileView, type ProfileTarget } from "./ProfileView";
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
  role: EntityRole;
  /** Écritures relevées non reprises d’office, car partagées avec un autre nom. */
  ambiguous?: string[];
  /** Écritures voisines du nom adopté, préremplies comme variantes. */
  near?: string[];
  /** Fiche créée à partir d’un nom relevé : son profil s’ouvre après l’enregistrement. */
  adopted?: boolean;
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
  dossier,
  documentLanguage,
  workspace,
  readOnly,
  onError,
  onShowItem,
  onOpen,
  onSearchName,
  onChronology,
  initialProfile,
  onProfileOpened,
}: {
  dossier: string;
  documentLanguage?: DocumentLanguage | null;
  workspace: WorkspaceApi;
  readOnly: boolean;
  onError: (message: string) => void;
  onShowItem: (id: string) => void;
  onOpen: (selection: Selection) => void;
  onSearchName: (name: string) => void;
  onChronology: () => void;
  /** Profil à ouvrir à l’arrivée dans la section (demandé depuis la vue d’ensemble). */
  initialProfile?: ProfileTarget | null;
  onProfileOpened?: () => void;
}) {
  const { t } = useLanguage();
  const run = useRunner(onError);
  const data = workspace.data!;
  const detected = useNames(dossier);
  const [entity, setEntity] = useState<EntityDraft | null>(null);
  const [relation, setRelation] = useState<RelationDraft | null>(null);
  const [selected, setSelected] = useState<GraphSelection>(null);
  const [profile, setProfile] = useState<ProfileTarget | null>(
    initialProfile ?? null,
  );
  useEffect(() => {
    if (!initialProfile) return;
    setProfile(initialProfile);
    onProfileOpened?.();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialProfile]);
  const [mergeSource, setMergeSource] = useState("");
  const [confirmMerge, setConfirmMerge] = useState(false);
  const names = new Map(data.entities.map((e) => [e.entity_id, e.name]));

  function close() {
    setEntity(null);
    setRelation(null);
    setSelected(null);
    setMergeSource("");
    setConfirmMerge(false);
  }

  function edit(found: WorkspaceEntity) {
    setProfile(null);
    setRelation(null);
    setSelected({ type: "entity", id: found.entity_id });
    setEntity({
      id: found.entity_id,
      kind: found.kind,
      name: found.name,
      description: found.description,
      aliases: found.aliases.join("\n"),
      role: found.role,
    });
  }

  /** Reprend un nom relevé dans le formulaire : rien n’est enregistré avant la validation. */
  function adopt(name: NameSummary) {
    close();
    setProfile(null);
    // Écritures voisines encore libres : proposées comme variantes, à retirer si elles désignent quelqu’un d’autre.
    const near = (detected.data?.names ?? [])
      .filter(
        (other) =>
          other.group === name.group &&
          other.name_id !== name.name_id &&
          !other.entity_id,
      )
      .map((other) => other.name);
    setEntity({
      id: null,
      kind: name.kind,
      name: name.name,
      description: "",
      aliases: [
        ...name.variants
          .filter((variant) => !variant.ambiguous)
          .map((variant) => variant.text),
        ...near,
      ].join("\n"),
      role: "",
      near,
      ambiguous: name.variants
        .filter((variant) => variant.ambiguous)
        .map((variant) => variant.text),
      adopted: true,
    });
  }

  async function merge() {
    if (!entity?.id || !mergeSource) return;
    const ok = await run(() => workspace.mergeEntity(entity.id!, mergeSource));
    if (ok) {
      close();
      void detected.reload();
    }
  }

  function pick(selection: GraphSelection) {
    setSelected(selection);
    if (!selection) return close();
    if (selection.type === "entity") {
      const found = data.entities.find((e) => e.entity_id === selection.id);
      if (!found) return;
      edit(found);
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
    let saved: WorkspaceEntity | undefined;
    const ok = await run(async () => {
      saved = await workspace.saveEntity(entity.id, {
        kind: entity.kind,
        name: entity.name.trim(),
        description: entity.description,
        aliases,
        role: entity.role,
      });
    });
    if (!ok) return;
    close();
    void detected.reload();
    if (entity.adopted && saved)
      setProfile({ type: "entity", id: saved.entity_id });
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
        <span>{t("Rôle dans l’affaire")}</span>
        <select
          value={entity.role}
          onChange={(event) =>
            setEntity({
              ...entity,
              role: event.currentTarget.value as EntityRole,
            })
          }
        >
          {roles.map((role) => (
            <option key={role} value={role}>
              {t(roleLabel[role])}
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
      {entity.near && entity.near.length > 0 && (
        <p className="people-hint" dir="auto">
          {t(
            "Écritures voisines reprises comme variantes ; retirez celles qui désignent quelqu’un d’autre",
          )}{" "}
          : {entity.near.join(" ; ")}
        </p>
      )}
      {entity.ambiguous && entity.ambiguous.length > 0 && (
        <p className="people-hint" dir="auto">
          {t(
            "Écritures relevées non reprises, car elles désignent aussi un autre nom dans les pièces",
          )}{" "}
          : {entity.ambiguous.join(" ; ")}
        </p>
      )}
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
              void run(() => workspace.removeEntity(entity.id!)).then(() => {
                close();
                void detected.reload();
              })
            }
          />
        )}
      </div>
      {entity.id && data.entities.length > 1 && (
        <fieldset className="people-merge" disabled={readOnly}>
          <legend>{t("Fusionner avec un autre protagoniste")}</legend>
          <p className="people-hint">
            {t(
              "Si deux fiches désignent le même protagoniste, réunissez-les : le nom et les variantes de l’autre fiche deviennent des variantes de celle-ci, ses relations, événements et passages sont conservés.",
            )}
          </p>
          <div className="workspace-actions">
            <select
              value={mergeSource}
              aria-label={t("Fiche à réunir dans celle-ci")}
              onChange={(event) => {
                setMergeSource(event.currentTarget.value);
                setConfirmMerge(false);
              }}
            >
              <option value="">{t("Choisir une fiche…")}</option>
              {data.entities
                .filter((e) => e.entity_id !== entity.id)
                .map((e) => (
                  <option key={e.entity_id} value={e.entity_id}>
                    {e.name}
                  </option>
                ))}
            </select>
            {!confirmMerge ? (
              <Button
                type="button"
                variant="outline"
                disabled={!mergeSource}
                onClick={() => setConfirmMerge(true)}
              >
                {t("Fusionner")}
              </Button>
            ) : (
              <span
                className="confirm-inline"
                role="group"
                aria-label={t("Fusionner ces deux fiches ?")}
              >
                <span>
                  {t("Fusionner ces deux fiches ?")}{" "}
                  {t("La fiche choisie sera supprimée.")}
                </span>
                <Button
                  type="button"
                  variant="ghost"
                  className="danger-ghost"
                  onClick={() => void merge()}
                >
                  {t("Oui, fusionner")}
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  onClick={() => setConfirmMerge(false)}
                >
                  {t("Annuler")}
                </Button>
              </span>
            )}
          </div>
        </fieldset>
      )}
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
      <div className="people-sentence">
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
        <p className="people-hint" role="status">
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

  if (profile)
    return (
      <ProfileView
        dossier={dossier}
        documentLanguage={documentLanguage}
        target={profile}
        workspace={workspace}
        names={detected}
        readOnly={readOnly}
        onBack={() => setProfile(null)}
        onNavigate={setProfile}
        onOpen={onOpen}
        onShowItem={onShowItem}
        onSearchName={onSearchName}
        onChronology={onChronology}
        onEdit={edit}
        onAdopt={adopt}
        onError={onError}
      />
    );

  return (
    <div className="people">
      <div className="people-toolbar">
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
              role: "",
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
              <section key={kind} className="people-group">
                <h3>
                  {t(kindGroupLabel[kind])}{" "}
                  <small className="people-count">{group.length}</small>
                </h3>
                <ul className="people-list">
                  {group.map((e) => (
                    <li
                      key={e.entity_id}
                      className={`people-entity ${selected?.type === "entity" && selected.id === e.entity_id ? "is-selected" : ""}`}
                    >
                      <div className="people-entity-body">
                        <p className="people-entity-name">
                          <strong dir="auto">{e.name}</strong>
                          {e.role && (
                            <span className="people-role" data-role={e.role}>
                              {t(roleLabel[e.role])}
                            </span>
                          )}
                        </p>
                        {e.aliases.length > 0 && (
                          <small dir="auto">
                            {t("Aussi écrit")} : {e.aliases.join(" ; ")}
                          </small>
                        )}
                        {e.description && (
                          <p className="people-entity-note" dir="auto">
                            {e.description}
                          </p>
                        )}
                      </div>
                      <div className="people-entity-actions">
                        <Button
                          type="button"
                          variant="outline"
                          onClick={() =>
                            setProfile({ type: "entity", id: e.entity_id })
                          }
                        >
                          <IdCard size={15} aria-hidden="true" />
                          {t("Ouvrir le profil")}
                        </Button>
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
                      </div>
                    </li>
                  ))}
                </ul>
              </section>
            );
          })}
          {data.relations.length > 0 && (
            <section className="people-group">
              <h3>
                {t("Relations")}{" "}
                <small className="people-count">{data.relations.length}</small>
              </h3>
              <ul className="people-list">
                {data.relations.map((r) => (
                  <li
                    key={r.relation_id}
                    className={`people-relation ${selected?.type === "relation" && selected.id === r.relation_id ? "is-selected" : ""}`}
                    data-status={r.status}
                  >
                    <div className="people-relation-body">
                      <p className="people-relation-line" dir="auto">
                        <strong>{names.get(r.source_entity)}</strong>
                        <span className="people-relation-label">
                          <ArrowRight
                            size={14}
                            aria-hidden="true"
                            className="flip-rtl"
                          />
                          {r.label}
                        </span>
                        <strong>{names.get(r.target_entity)}</strong>
                        <StatusBadge status={r.status} />
                      </p>
                      {r.comment && (
                        <p className="people-relation-note" dir="auto">
                          {r.comment}
                        </p>
                      )}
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
            </section>
          )}
          <DetectedNames
            names={detected}
            workspace={workspace}
            readOnly={readOnly}
            onProfile={(id) => setProfile({ type: "name", id })}
            onAdopt={adopt}
            onError={onError}
          />
        </div>
        {(entity || relation) && (
          <aside className="people-form">
            {entityForm}
            {relationForm}
          </aside>
        )}
      </div>
    </div>
  );
}
