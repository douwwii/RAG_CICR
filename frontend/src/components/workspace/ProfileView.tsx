import {
  ArrowLeft,
  FileText,
  LoaderCircle,
  Pencil,
  Plus,
  Search,
} from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../../api/client";
import type { NamesApi } from "../../hooks/useNames";
import type { WorkspaceApi } from "../../hooks/useWorkspace";
import { useLanguage } from "../../i18n";
import {
  detailCategories,
  detailCategoryLabel,
  kindLabel,
  roleLabel,
  roles,
} from "../../lib/workspace";
import type {
  DocumentLanguage,
  EntityRole,
  NameAutomatic,
  NameLink,
  NameSummary,
  NamesStatus,
  OccurrenceExcerpt,
  Occurrences,
  Selection,
  WorkspaceEntity,
} from "../../types";
import { TranslatableExcerpt } from "../ExcerptTranslations";
import { PinButton } from "../PinButton";
import { Button } from "../ui/button";
import { ItemPicker, LinkedItems, StatusBadge, useRunner } from "./shared";

/** Texte de l’extrait, chaque occurrence trouvée étant surlignée. */
function highlighted(excerpt: OccurrenceExcerpt) {
  const parts = [];
  let cursor = 0;
  for (const [start, end] of excerpt.matches) {
    const from = start - excerpt.start;
    const to = end - excerpt.start;
    parts.push(excerpt.text.slice(cursor, from));
    parts.push(<mark key={start}>{excerpt.text.slice(from, to)}</mark>);
    cursor = to;
  }
  parts.push(excerpt.text.slice(cursor));
  return parts;
}

export type ProfileTarget = { type: "entity" | "name"; id: string };

/** Extrait d’une pièce tel que le serveur l’a retrouvé : positions exactes, donc épinglable. */
type Excerpt = {
  document_id: string;
  document_name: string;
  text: string;
  start: number;
  end: number;
  page: number | null;
  content_kind: "image_description" | null;
  has_original_pdf: boolean;
};

type Loaded = {
  key: string;
  automatic: NameAutomatic | null;
  status: NamesStatus | "unavailable";
  /** Écritures cherchées dans les pièces. */
  forms: string[];
  /** Nom relevé affiché (profil automatique) ou noms relevés rattachés (carnet). */
  names: NameSummary[];
  error: string;
};

/** Profil d’un protagoniste du carnet ou d’un nom relevé : ce que l’enquêteur a établi, puis ce que disent les pièces. */
export function ProfileView({
  dossier,
  documentLanguage,
  target,
  workspace,
  names,
  readOnly,
  onBack,
  onNavigate,
  onOpen,
  onShowItem,
  onSearchName,
  onChronology,
  onEdit,
  onAdopt,
  onError,
}: {
  dossier: string;
  documentLanguage?: DocumentLanguage | null;
  target: ProfileTarget;
  workspace: WorkspaceApi;
  names: NamesApi;
  readOnly: boolean;
  onBack: () => void;
  onNavigate: (target: ProfileTarget) => void;
  onOpen: (selection: Selection) => void;
  onShowItem: (id: string) => void;
  onSearchName: (name: string) => void;
  onChronology: () => void;
  onEdit: (entity: WorkspaceEntity) => void;
  onAdopt: (name: NameSummary) => void;
  onError: (message: string) => void;
}) {
  const { t } = useLanguage();
  const run = useRunner(onError);
  const data = workspace.data!;
  const entity =
    target.type === "entity"
      ? data.entities.find((e) => e.entity_id === target.id)
      : undefined;
  // La partie automatique est relue quand la fiche du carnet ou le relevé change.
  const key = `${target.type}:${target.id}:${entity?.updated_at ?? ""}:${names.data?.revision ?? ""}:${names.data?.status ?? ""}`;
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [occurrences, setOccurrences] = useState<Occurrences | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    let active = true;
    const failed = (e: unknown): Loaded => ({
      key,
      automatic: null,
      status: "missing",
      forms: [],
      names: [],
      error: (e as Error).message,
    });
    const request: Promise<Loaded> =
      target.type === "entity"
        ? api.entityProfile(dossier, target.id).then((profile) => ({
            key,
            automatic: profile.automatic,
            status: profile.automatic.status,
            forms: profile.forms,
            names: profile.automatic.names,
            error: "",
          }))
        : api.nameProfile(dossier, target.id).then((profile) => ({
            key,
            automatic: profile,
            status: "ready" as const,
            forms: [
              profile.name,
              ...profile.variants
                .filter((variant) => !variant.ambiguous)
                .map((variant) => variant.text),
            ],
            names: [profile],
            error: "",
          }));
    request.catch(failed).then((value) => {
      if (active) setLoaded(value);
    });
    return () => {
      active = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dossier, key]);

  const formsKey = (loaded?.forms ?? []).slice(0, 50).join("\n");
  useEffect(() => {
    let active = true;
    if (!formsKey) {
      setOccurrences(null);
      return;
    }
    api
      .occurrences(dossier, formsKey.split("\n"))
      .then((value) => {
        if (active) setOccurrences(value);
      })
      .catch(() => {
        if (active) setOccurrences(null);
      });
    return () => {
      active = false;
    };
  }, [dossier, formsKey, names.data?.revision]);

  // Un nom relevé déjà repris au carnet s’ouvre sur la fiche du carnet.
  const owner = target.type === "name" ? loaded?.names[0]?.entity_id : null;
  useEffect(() => {
    if (owner) onNavigate({ type: "entity", id: owner });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [owner]);
  useEffect(() => {
    if (target.type === "entity" && !entity) onBack();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target.type, entity]);

  const summary = target.type === "name" ? loaded?.names[0] : undefined;
  const title = entity?.name ?? summary?.name ?? "";
  const kind = entity?.kind ?? summary?.kind;
  const automatic = loaded?.automatic;
  const status = loaded?.status;

  async function pin(excerpt: Excerpt) {
    const item = await workspace.pin({
      document_id: excerpt.document_id,
      document_name: excerpt.document_name,
      text: excerpt.text,
      start: excerpt.start,
      end: excerpt.end,
      page: excerpt.page,
      content_kind: excerpt.content_kind ?? undefined,
      has_original_pdf: excerpt.has_original_pdf,
      origin: "profile",
    });
    if (entity && !entity.item_ids.includes(item.item_id))
      await workspace.updateEntity(entity.entity_id, {
        item_ids: [...entity.item_ids, item.item_id],
      });
  }

  function sourceActions(excerpt: Excerpt) {
    const pinned = workspace.find(excerpt.document_id, excerpt.text);
    return (
      <div className="profile-source-actions">
        <button
          type="button"
          className="profile-citation"
          onClick={() =>
            onOpen({
              document_id: excerpt.document_id,
              name: excerpt.document_name,
              page: excerpt.page ?? 1,
              start: excerpt.start,
              end: excerpt.end,
              text: excerpt.text,
              content_kind: excerpt.content_kind ?? undefined,
              has_original_pdf: excerpt.has_original_pdf,
            })
          }
        >
          <FileText size={13} aria-hidden="true" /> {t("Voir dans le document")}{" "}
          · <bdi>{excerpt.document_name}</bdi>
          {excerpt.page ? ` · ${t("Page")} ${excerpt.page}` : ""}
        </button>
        <PinButton
          pinned={pinned}
          disabled={readOnly}
          onPin={() => void run(() => pin(excerpt))}
          onUnpin={() =>
            pinned && void run(() => workspace.removeItem(pinned.item_id))
          }
        />
        {pinned && <StatusBadge status={pinned.status} />}
      </div>
    );
  }

  function nameChip(link: NameLink) {
    return (
      <button
        key={link.name_id}
        type="button"
        className={`name-chip ${link.entity_id ? "is-attached" : ""}`}
        title={t(
          link.entity_id ? "Ouvrir la fiche du carnet" : "Voir le profil",
        )}
        onClick={() =>
          onNavigate(
            link.entity_id
              ? { type: "entity", id: link.entity_id }
              : { type: "name", id: link.name_id },
          )
        }
      >
        <bdi>{link.name}</bdi>
        {link.count ? ` · ${link.count}` : ""}
      </button>
    );
  }

  const relations = entity
    ? data.relations.filter(
        (r) =>
          r.source_entity === entity.entity_id ||
          r.target_entity === entity.entity_id,
      )
    : [];
  const events = entity
    ? data.events.filter((e) => e.entity_ids.includes(entity.entity_id))
    : [];
  const entityNames = new Map(data.entities.map((e) => [e.entity_id, e.name]));

  return (
    <article className="profile" aria-label={`${t("Profil")} : ${title}`}>
      <div className="profile-back">
        <Button type="button" variant="ghost" onClick={onBack}>
          <ArrowLeft size={15} aria-hidden="true" className="flip-rtl" />
          {t("Retour aux protagonistes")}
        </Button>
      </div>
      <header className="profile-head">
        <div className="profile-identity">
          <h3>
            {title ? (
              <bdi>{title}</bdi>
            ) : (
              <>
                <span
                  className="skeleton profile-title-skeleton"
                  aria-hidden="true"
                />
                <span className="sr-only">{t("Chargement du profil…")}</span>
              </>
            )}
          </h3>
          <p className="profile-tags">
            {kind && <span className="people-kind">{t(kindLabel[kind])}</span>}
            {entity?.role && (
              <span className="people-role" data-role={entity.role}>
                {t(roleLabel[entity.role])}
              </span>
            )}
            {entity ? (
              <span className="provenance provenance-mine">
                {t("Dans le carnet")}
              </span>
            ) : (
              <span className="provenance">
                {t("Nom relevé, pas encore dans le carnet")}
              </span>
            )}
          </p>
          {entity && entity.aliases.length > 0 && (
            <p className="profile-forms" dir="auto">
              {t("Aussi écrit")} : {entity.aliases.join(" ; ")}
            </p>
          )}
          {summary && summary.variants.length > 0 && (
            <p className="profile-forms" dir="auto">
              {t("Autres écritures relevées")} :{" "}
              {summary.variants
                .map(
                  (variant) =>
                    variant.text +
                    (variant.ambiguous
                      ? ` (${t("partagée avec un autre nom")})`
                      : ""),
                )
                .join(" ; ")}
            </p>
          )}
        </div>
        <div className="profile-actions">
          {entity && (
            <Button
              type="button"
              variant="outline"
              disabled={readOnly}
              onClick={() => onEdit(entity)}
            >
              <Pencil size={15} aria-hidden="true" />
              {t("Modifier")}
            </Button>
          )}
          {summary && (
            <Button
              type="button"
              disabled={readOnly}
              onClick={() => onAdopt(summary)}
            >
              <Plus size={15} aria-hidden="true" />
              {t("Ajouter au carnet")}
            </Button>
          )}
          {title && (
            <Button
              type="button"
              variant="outline"
              onClick={() => onSearchName(title)}
            >
              <Search size={15} aria-hidden="true" />
              {t("Rechercher dans le dossier")}
            </Button>
          )}
        </div>
      </header>

      {entity && (
        <section className="profile-zone profile-mine">
          <h4>
            <span className="provenance provenance-mine">
              {t("Établi par l’enquêteur")}
            </span>
          </h4>
          <label className="profile-field">
            <span>{t("Rôle dans l’affaire")}</span>
            <select
              value={entity.role}
              disabled={readOnly}
              onChange={(event) => {
                const role = event.currentTarget.value as EntityRole;
                void run(() =>
                  workspace.updateEntity(entity.entity_id, { role }),
                );
              }}
            >
              {roles.map((role) => (
                <option key={role} value={role}>
                  {t(roleLabel[role])}
                </option>
              ))}
            </select>
          </label>
          <label className="profile-field">
            <span>
              {t("Ce que vous savez de ce protagoniste")}
              {saved && (
                <span className="saved-hint" role="status">
                  {" "}
                  {t("Enregistré")}
                </span>
              )}
            </span>
            <textarea
              key={entity.updated_at}
              dir="auto"
              rows={4}
              maxLength={5000}
              defaultValue={entity.description}
              disabled={readOnly}
              onFocus={() => setSaved(false)}
              onBlur={(event) => {
                const value = event.currentTarget.value;
                if (value !== entity.description)
                  void run(() =>
                    workspace.updateEntity(entity.entity_id, {
                      description: value,
                    }),
                  ).then((ok) => setSaved(ok));
              }}
            />
          </label>
          <LinkedItems
            ids={entity.item_ids}
            items={data.items}
            onShow={onShowItem}
          />
          {data.items.length > 0 && (
            <details className="profile-attach">
              <summary>{t("Rattacher des passages épinglés")}</summary>
              <ItemPicker
                items={data.items}
                selected={entity.item_ids}
                disabled={readOnly}
                onChange={(ids) =>
                  void run(() =>
                    workspace.updateEntity(entity.entity_id, { item_ids: ids }),
                  )
                }
              />
            </details>
          )}
          {relations.length > 0 && (
            <div className="profile-group">
              <h5>
                {t("Relations")} ({relations.length})
              </h5>
              <ul className="profile-relations">
                {relations.map((r) => (
                  <li
                    key={r.relation_id}
                    className="profile-relation"
                    data-status={r.status}
                  >
                    <div>
                      <span dir="auto">
                        <strong>{entityNames.get(r.source_entity)}</strong>{" "}
                        <em>{r.label}</em>{" "}
                        <strong>{entityNames.get(r.target_entity)}</strong>
                      </span>{" "}
                      <StatusBadge status={r.status} />
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {events.length > 0 && (
            <div className="profile-group">
              <h5>
                {t("Événements")} ({events.length})
              </h5>
              <ul className="profile-relations">
                {events.map((e) => (
                  <li
                    key={e.event_id}
                    className="profile-relation"
                    data-status={e.status}
                  >
                    <div>
                      <span dir="auto">
                        {e.date_start ?? t("Date inconnue")}
                        {e.date_end ? ` → ${e.date_end}` : ""} ·{" "}
                        <strong>{e.title}</strong>
                      </span>{" "}
                      <StatusBadge status={e.status} />
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </section>
      )}

      <section className="profile-zone profile-automatic">
        <h4>
          <span className="provenance">{t("Relevé automatique")}</span>{" "}
          {t("Ce que disent les pièces")}
        </h4>
        <p className="people-hint">
          {t(
            "Relevé de ce que disent les pièces, pas un fait établi. Chaque citation a été retrouvée mot pour mot dans sa pièce ; le libellé qui la résume est proposé par Qwen.",
          )}
        </p>
        {loaded?.error && (
          <p className="error-message" role="alert">
            {loaded.error}
          </p>
        )}
        {!loaded && (
          <div className="profile-loading" role="status">
            <span className="sr-only">{t("Chargement du profil…")}</span>
            <span className="skeleton" aria-hidden="true" />
            <span className="skeleton" aria-hidden="true" />
            <span className="skeleton" aria-hidden="true" />
          </div>
        )}
        {status === "unavailable" && (
          <p className="notice notice-warning" role="status">
            {t("Dossier archivé : le relevé des pièces n’est pas consultable.")}
          </p>
        )}
        {status === "missing" && !loaded?.error && (
          <div className="notice">
            <p>
              {t("Le relevé des noms de ce dossier n’est pas encore préparé.")}
            </p>
            {!readOnly && (
              <Button
                type="button"
                variant="outline"
                disabled={names.busy}
                onClick={() => void names.prepare()}
              >
                {t("Préparer le relevé")}
              </Button>
            )}
          </div>
        )}
        {status === "preparing" && (
          <p className="processing-note" role="status">
            <LoaderCircle size={16} aria-hidden="true" className="spin" />
            {t("Préparation du relevé")}…
          </p>
        )}
        {status === "error" && (
          <p className="error-message" role="alert">
            {t("La préparation du relevé a échoué.")}
          </p>
        )}
        {entity && status === "ready" && loaded && !loaded.names.length && (
          <p className="people-empty">
            {t(
              "Aucun nom relevé ne correspond au nom ou aux variantes de ce protagoniste. Ajoutez une variante telle qu’elle est écrite dans les pièces.",
            )}
          </p>
        )}

        {automatic && automatic.details.length > 0 && (
          <div className="profile-block">
            <h5>
              {t("Éléments relevés")} ({automatic.details.length})
            </h5>
            {detailCategories.map((category) => {
              const group = automatic.details.filter(
                (detail) => detail.category === category,
              );
              if (!group.length) return null;
              return (
                <div key={category} className="profile-category">
                  <h6>{t(detailCategoryLabel[category])}</h6>
                  <ul>
                    {group.map((detail) => (
                      <li key={detail.detail_id} className="profile-detail">
                        <p className="profile-detail-label" dir="auto">
                          {detail.label}
                        </p>
                        <figure className="profile-quote-block">
                          <figcaption className="provenance provenance-source">
                            {t(
                              detail.content_kind === "image_description"
                                ? "Description d’image"
                                : "Extrait exact de la pièce",
                            )}
                          </figcaption>
                          <TranslatableExcerpt
                            className="profile-quote"
                            dossier={dossier}
                            documentLanguage={documentLanguage}
                            text={detail.quote}
                          />
                        </figure>
                        {sourceActions({ ...detail, text: detail.quote })}
                      </li>
                    ))}
                  </ul>
                </div>
              );
            })}
          </div>
        )}

        {occurrences && (
          <div className="profile-block">
            <h5>
              {t("Présence dans les pièces")} ({occurrences.total}{" "}
              {t(occurrences.total > 1 ? "occurrences" : "occurrence")})
            </h5>
            <p className="people-hint" dir="auto">
              {t("Écritures cherchées mot pour mot")} :{" "}
              {(loaded?.forms ?? []).join(" ; ")}
            </p>
            {!occurrences.documents.length && (
              <p className="people-empty">
                {t("Aucune occurrence exacte dans les pièces publiées.")}
              </p>
            )}
            {occurrences.documents.map((document, index) => (
              <details
                key={document.document_id}
                className="profile-document"
                open={index === 0}
              >
                <summary>
                  <bdi>{document.name}</bdi> · {document.count}{" "}
                  {t(document.count > 1 ? "occurrences" : "occurrence")}
                </summary>
                <ul>
                  {document.excerpts.map((excerpt) => (
                    <li key={excerpt.start} className="profile-detail">
                      <figure className="profile-quote-block">
                        <figcaption className="provenance provenance-source">
                          {t(
                            excerpt.content_kind === "image_description"
                              ? "Description d’image"
                              : "Extrait exact de la pièce",
                          )}
                        </figcaption>
                        <blockquote className="profile-quote" dir="auto">
                          {highlighted(excerpt)}
                        </blockquote>
                      </figure>
                      {sourceActions({
                        ...excerpt,
                        document_id: document.document_id,
                        document_name: document.name,
                      })}
                    </li>
                  ))}
                </ul>
                {document.count > document.shown && (
                  <p className="people-hint">
                    {t(
                      "Seuls les premiers extraits sont affichés ; la recherche dans le dossier donne les autres passages.",
                    )}
                  </p>
                )}
              </details>
            ))}
          </div>
        )}

        {automatic && automatic.chronology.length > 0 && (
          <div className="profile-block">
            <h5>
              {t("Mentions datées")} ({automatic.chronology.length})
            </h5>
            <ul>
              {automatic.chronology.map((mention) => (
                <li key={mention.mention_id} className="profile-detail">
                  <p className="profile-detail-label" dir="auto">
                    <strong>{mention.date_start ?? mention.date_text}</strong> ·{" "}
                    {mention.label}
                  </p>
                  <blockquote className="profile-quote" dir="auto">
                    {mention.quote}
                  </blockquote>
                  {sourceActions({
                    document_id: mention.document_id,
                    document_name: mention.name,
                    text: mention.quote,
                    start: mention.start,
                    end: mention.end,
                    page: mention.page,
                    content_kind: mention.content_kind,
                    has_original_pdf: mention.has_original_pdf,
                  })}
                </li>
              ))}
            </ul>
            <Button type="button" variant="ghost" onClick={onChronology}>
              {t("Ouvrir la chronologie")}
            </Button>
          </div>
        )}

        {automatic && automatic.cooccurring.length > 0 && (
          <div className="profile-block">
            <h5>{t("Cités dans les mêmes passages")}</h5>
            <p className="profile-chips">
              {automatic.cooccurring.map(nameChip)}
            </p>
          </div>
        )}

        {automatic && automatic.suggestions.length > 0 && (
          <div className="profile-block">
            <h5>{t("Rapprochements proposés")}</h5>
            <p className="people-hint">
              {t(
                "Ces écritures pourraient désigner le même protagoniste. Rien n’est réuni sans votre décision.",
              )}
            </p>
            <ul className="detected-names-list">
              {automatic.suggestions.map((link) => (
                <li key={link.name_id} className="profile-suggestion">
                  <div>
                    {nameChip(link)}{" "}
                    <small>
                      {t(
                        link.reason === "close"
                          ? "Écriture voisine : coquille, ordre des mots ou nom tronqué"
                          : link.reason === "variant"
                            ? "Écriture donnée comme variante dans une pièce"
                            : "Nom contenu dans celui-ci",
                      )}
                    </small>
                  </div>
                  {entity && !link.entity_id && (
                    <Button
                      type="button"
                      variant="outline"
                      disabled={readOnly}
                      onClick={() =>
                        void run(() =>
                          workspace.updateEntity(entity.entity_id, {
                            aliases: [...entity.aliases, link.name],
                          }),
                        ).then((ok) => {
                          if (ok) void names.reload();
                        })
                      }
                    >
                      {t("Ajouter comme variante")}
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          </div>
        )}
      </section>
    </article>
  );
}
