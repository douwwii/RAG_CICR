import { ArrowRight, Check, Pin, X } from "lucide-react";
import { useState } from "react";
import type { WorkspaceApi } from "../../hooks/useWorkspace";
import { useLanguage } from "../../i18n";
import { originLabel, statusLabel, statuses } from "../../lib/workspace";
import type {
  DocumentLanguage,
  Selection,
  WorkspaceItem,
  WorkspaceStatus,
} from "../../types";
import { TranslatableExcerpt } from "../ExcerptTranslations";
import { Button } from "../ui/button";
import { ConfirmButton, StatusChips, useRunner } from "./shared";

export function openItem(item: WorkspaceItem): Selection {
  return {
    dossier_id: item.dossier_id,
    document_id: item.document_id,
    name: item.document_name,
    page: item.page ?? 1,
    start: item.start ?? undefined,
    end: item.end ?? undefined,
    text: item.text,
    content_kind: item.content_kind ?? undefined,
    has_original_pdf: item.has_original_pdf,
  };
}

function ItemCard({
  item,
  dossier,
  documentLanguage,
  readOnly,
  workspace,
  highlighted,
  onOpen,
  onError,
}: {
  item: WorkspaceItem;
  dossier: string;
  documentLanguage?: DocumentLanguage | null;
  readOnly: boolean;
  workspace: WorkspaceApi;
  highlighted: boolean;
  onOpen: (selection: Selection) => void;
  onError: (message: string) => void;
}) {
  const { t, language } = useLanguage();
  const run = useRunner(onError);
  const [saved, setSaved] = useState(false);
  const unavailable = item.source_state !== "present";
  const entities = workspace.data?.entities ?? [];
  const linked = entities.filter((e) => e.item_ids.includes(item.item_id));
  const others = entities.filter((e) => !e.item_ids.includes(item.item_id));
  return (
    <article
      id={`item-${item.item_id}`}
      className={`workspace-card workspace-item ${highlighted ? "is-highlighted" : ""}`}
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
        <time dateTime={item.created_at}>
          {t("Épinglé le")}{" "}
          {new Date(item.created_at).toLocaleDateString(language, {
            dateStyle: "medium",
          })}
        </time>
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
      <figure className="workspace-quote-block">
        <figcaption className="provenance provenance-source">
          {t("Extrait exact de la pièce")}
        </figcaption>
        <TranslatableExcerpt
          className="workspace-quote"
          dossier={dossier}
          documentLanguage={documentLanguage}
          text={item.text}
        />
      </figure>
      <p className="workspace-origin">
        {t("Trouvé par")} : {t(originLabel[item.origin])}
        {item.question && (
          <>
            {" "}
            · {t("Question")} : <q dir="auto">{item.question}</q>
          </>
        )}
      </p>
      {entities.length > 0 && (
        <div className="workspace-item-people">
          <span>{t("Protagonistes concernés")} :</span>
          {linked.map((e) => (
            <span key={e.entity_id} className="name-chip is-attached">
              <bdi>{e.name}</bdi>
              <button
                type="button"
                disabled={readOnly}
                aria-label={`${t("Détacher")} : ${e.name}`}
                title={t("Détacher")}
                onClick={() =>
                  void run(() =>
                    workspace.updateEntity(e.entity_id, {
                      item_ids: e.item_ids.filter((id) => id !== item.item_id),
                    }),
                  )
                }
              >
                <X size={12} aria-hidden="true" />
              </button>
            </span>
          ))}
          {others.length > 0 && (
            <select
              value=""
              disabled={readOnly}
              aria-label={t("Rattacher à un protagoniste")}
              onChange={(event) => {
                const target = others.find(
                  (e) => e.entity_id === event.currentTarget.value,
                );
                if (target)
                  void run(() =>
                    workspace.updateEntity(target.entity_id, {
                      item_ids: [...target.item_ids, item.item_id],
                    }),
                  );
              }}
            >
              <option value="">{t("Rattacher à un protagoniste…")}</option>
              {others.map((e) => (
                <option key={e.entity_id} value={e.entity_id}>
                  {e.name}
                </option>
              ))}
            </select>
          )}
        </div>
      )}
      <StatusChips
        value={item.status}
        disabled={readOnly}
        onChange={(status) =>
          void run(() => workspace.updateItem(item.item_id, { status }))
        }
      />
      <label className="workspace-comment">
        <span className="provenance provenance-mine">
          {t("Votre annotation")}
          {saved && (
            <span className="saved-hint" role="status">
              <Check size={13} aria-hidden="true" />
              {t("Enregistré")}
            </span>
          )}
        </span>
        <textarea
          key={item.updated_at}
          dir="auto"
          rows={2}
          maxLength={5000}
          defaultValue={item.comment}
          disabled={readOnly}
          placeholder={t("Pourquoi ce passage compte, ce qu’il faut vérifier…")}
          onFocus={() => setSaved(false)}
          onBlur={(event) => {
            const value = event.currentTarget.value;
            if (value !== item.comment)
              void run(() =>
                workspace.updateItem(item.item_id, { comment: value }),
              ).then((ok) => setSaved(ok));
          }}
        />
      </label>
      <div className="workspace-actions">
        <Button
          type="button"
          variant="outline"
          disabled={unavailable}
          onClick={() => onOpen(openItem(item))}
        >
          {t("Voir dans le document")}
          <ArrowRight size={15} aria-hidden="true" className="flip-rtl" />
        </Button>
        <ConfirmButton
          disabled={readOnly}
          label={t("Retirer du carnet")}
          question={t("Retirer ce passage du carnet ?")}
          onConfirm={() => void run(() => workspace.removeItem(item.item_id))}
        />
      </div>
    </article>
  );
}

export function ItemsSection({
  dossier,
  documentLanguage,
  workspace,
  readOnly,
  statusFilter,
  setStatusFilter,
  highlighted,
  onOpen,
  onError,
  onSearch,
}: {
  dossier: string;
  documentLanguage?: DocumentLanguage | null;
  workspace: WorkspaceApi;
  readOnly: boolean;
  statusFilter: WorkspaceStatus | "all";
  setStatusFilter: (value: WorkspaceStatus | "all") => void;
  highlighted: string | null;
  onOpen: (selection: Selection) => void;
  onError: (message: string) => void;
  onSearch: () => void;
}) {
  const { t } = useLanguage();
  const items = workspace.data?.items ?? [];
  const [documentFilter, setDocumentFilter] = useState("all");
  const [text, setText] = useState("");
  const documents = [
    ...new Map(items.map((item) => [item.document_id, item.document_name])),
  ];
  const needle = text.trim().toLocaleLowerCase();
  const shown = items.filter(
    (item) =>
      (statusFilter === "all" || item.status === statusFilter) &&
      (documentFilter === "all" || item.document_id === documentFilter) &&
      (!needle ||
        `${item.text} ${item.comment} ${item.document_name}`
          .toLocaleLowerCase()
          .includes(needle)),
  );

  if (!items.length)
    return (
      <div className="empty-state">
        <Pin size={26} aria-hidden="true" />
        <h3>{t("Aucun passage épinglé")}</h3>
        <p>
          {t(
            "Pendant une recherche, cliquez sur « Épingler » sous un passage utile : il sera conservé ici, mot pour mot, avec sa pièce et sa page.",
          )}
        </p>
        <Button type="button" onClick={onSearch}>
          {t("Faire une recherche")}
        </Button>
      </div>
    );
  return (
    <>
      <div className="workspace-filters">
        <label>
          <span>{t("Chercher dans le carnet")}</span>
          <input
            type="search"
            dir="auto"
            value={text}
            onChange={(event) => setText(event.currentTarget.value)}
            placeholder={t("Un mot, un nom…")}
          />
        </label>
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
        {documents.length > 1 && (
          <label>
            <span>{t("Pièce")}</span>
            <select
              value={documentFilter}
              onChange={(event) => setDocumentFilter(event.currentTarget.value)}
            >
              <option value="all">{t("Toutes les pièces")}</option>
              {documents.map(([id, name]) => (
                <option key={id} value={id}>
                  {name}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>
      {!shown.length && (
        <p className="workspace-empty">
          {t("Aucun passage ne correspond à ces filtres.")}
        </p>
      )}
      <div className="workspace-list">
        {shown.map((item) => (
          <ItemCard
            key={item.item_id}
            item={item}
            dossier={dossier}
            documentLanguage={documentLanguage}
            readOnly={readOnly}
            workspace={workspace}
            highlighted={highlighted === item.item_id}
            onOpen={onOpen}
            onError={onError}
          />
        ))}
      </div>
    </>
  );
}
