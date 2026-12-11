import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import {
  AlertTriangle,
  FileText,
  FolderInput,
  LoaderCircle,
  MoreHorizontal,
  Plus,
  RotateCcw,
  ScanText,
  Search,
  Trash2,
} from "lucide-react";
import { useLanguage } from "../i18n";
import type { Selection, SourceDocument } from "../types";
import { Button } from "./ui/button";

interface Props {
  documents: SourceDocument[];
  documentsLoading: boolean;
  documentError: string;
  archived: boolean;
  selectedDocument?: string;
  onImport: () => void;
  onOpen: (selection: Selection) => void;
  onMove: (document: SourceDocument) => void;
  onDelete: (document: SourceDocument) => void;
  retryDocument: (id: string) => Promise<void>;
  /** En-tête de la vue, fourni par l’application. */
  header?: ReactNode;
}

const statusText: Record<SourceDocument["status"], string> = {
  done: "Prêt pour la recherche",
  review: "Transcription à relire",
  running: "En préparation",
  queued: "En attente",
  error: "Échec de la préparation",
  not_indexed: "Pas encore consultable",
};

/** Menu d’actions d’une pièce : les actions rares restent hors de vue. */
function RowMenu({
  doc,
  archived,
  busy,
  onMove,
  onDelete,
  onRetry,
}: {
  doc: SourceDocument;
  archived: boolean;
  busy: boolean;
  onMove: () => void;
  onDelete: () => void;
  onRetry?: () => void;
}) {
  const { t } = useLanguage();
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (event: MouseEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    };
    const key = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
        trigger.current?.focus();
      }
    };
    document.addEventListener("mousedown", away);
    window.addEventListener("keydown", key);
    root.current?.querySelector<HTMLButtonElement>("[role=menuitem]")?.focus();
    return () => {
      document.removeEventListener("mousedown", away);
      window.removeEventListener("keydown", key);
    };
  }, [open]);
  const act = (action: () => void) => () => {
    setOpen(false);
    action();
  };
  return (
    <div className="row-menu" ref={root}>
      <button
        ref={trigger}
        type="button"
        className="row-menu-trigger"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={`${t("Actions pour")} ${doc.name}`}
        title={t("Plus d’actions")}
        onClick={() => setOpen((v) => !v)}
      >
        <MoreHorizontal size={16} aria-hidden="true" />
      </button>
      {open && (
        <div className="row-menu-list" role="menu">
          {onRetry && (
            <button type="button" role="menuitem" onClick={act(onRetry)}>
              <RotateCcw size={15} aria-hidden="true" />
              {t("Relancer la préparation")}
            </button>
          )}
          {!archived && !busy && (
            <button type="button" role="menuitem" onClick={act(onMove)}>
              <FolderInput size={15} aria-hidden="true" />
              {t("Déplacer vers un autre dossier")}
            </button>
          )}
          <button
            type="button"
            role="menuitem"
            className="danger-text"
            onClick={act(onDelete)}
          >
            <Trash2 size={15} aria-hidden="true" />
            {t("Supprimer du dossier…")}
          </button>
        </div>
      )}
    </div>
  );
}

export function DocumentList({
  documents,
  documentsLoading,
  documentError,
  archived,
  selectedDocument,
  onImport,
  onOpen,
  onMove,
  onDelete,
  retryDocument,
  header,
}: Props) {
  const { t } = useLanguage();
  const [filter, setFilter] = useState("");
  const visibleDocuments = documents
    .filter((d) =>
      d.name.toLocaleLowerCase().includes(filter.toLocaleLowerCase()),
    )
    .sort((a, b) => Number(b.has_pdf) - Number(a.has_pdf));
  return (
    <section className="pieces" aria-label={t("Pièces du dossier")}>
      {header}
      {(documents.length > 6 || filter) && (
        <div className="pieces-filter">
          <Search size={16} aria-hidden="true" />
          <input
            type="search"
            aria-label={t("Filtrer les documents")}
            placeholder={t("Retrouver une pièce…")}
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />
        </div>
      )}
      {documentError && (
        <p role="alert" className="error-message">
          {t(documentError)}
        </p>
      )}
      {documentsLoading && !documents.length && (
        <div className="pieces-skeleton" role="status">
          <span className="sr-only">{t("Chargement des documents…")}</span>
          {[0, 1, 2, 3].map((i) => (
            <span key={i} className="skeleton" />
          ))}
        </div>
      )}
      {!documentsLoading && !documentError && !documents.length && (
        <div className="empty-state">
          <FileText size={26} aria-hidden="true" />
          <h3>{t("Aucune pièce dans ce dossier")}</h3>
          <p>
            {t(
              "PDF ou fichiers texte. Pour un document scanné, passez par « Numériser un scan ».",
            )}
          </p>
          {!archived && (
            <Button type="button" onClick={onImport}>
              <Plus size={16} aria-hidden="true" />
              {t("Ajouter des pièces")}
            </Button>
          )}
        </div>
      )}
      {filter && visibleDocuments.length === 0 && (
        <p className="muted" role="status">
          {t("Aucun document correspondant.")}
        </p>
      )}
      {visibleDocuments.length > 0 && (
        <ul className="pieces-list">
          {visibleDocuments.map((doc) => {
            const busy = ["running", "queued"].includes(doc.status);
            const failed = ["error", "not_indexed"].includes(doc.status);
            const pages = doc.job?.page_count;
            return (
              <li
                key={doc.document_id}
                data-status={doc.status}
                className="piece-row"
                aria-current={selectedDocument === doc.document_id || undefined}
              >
                <button
                  className="piece-open"
                  title={t("Ouvrir dans le lecteur")}
                  onClick={() =>
                    onOpen({
                      dossier_id: doc.dossier_id,
                      document_id: doc.document_id,
                      name: doc.name,
                      page: 1,
                    })
                  }
                >
                  <span className="piece-icon" aria-hidden="true">
                    {doc.ocr ? <ScanText size={18} /> : <FileText size={18} />}
                  </span>
                  <span className="piece-text">
                    <strong dir="auto">{doc.name}</strong>
                    <small className="piece-state" data-status={doc.status}>
                      {busy && (
                        <LoaderCircle size={12} className="spin" aria-hidden="true" />
                      )}
                      {failed && <AlertTriangle size={12} aria-hidden="true" />}
                      {busy
                        ? t(doc.job?.stage || statusText[doc.status])
                        : t(statusText[doc.status])}
                      {doc.status === "queued" && doc.job?.blocked_by && (
                        <>
                          {", "}
                          {t("import en cours")} :{" "}
                          <bdi>{doc.job.blocked_by.filename}</bdi>
                        </>
                      )}
                      {doc.ocr && !busy && <>, {t("scan transcrit")}</>}
                    </small>
                  </span>
                  {!!pages && (
                    <span className="piece-pages">
                      {pages} {t(pages > 1 ? "pages" : "page")}
                    </span>
                  )}
                </button>
                <RowMenu
                  doc={doc}
                  archived={archived}
                  busy={busy}
                  onMove={() => onMove(doc)}
                  onDelete={() => onDelete(doc)}
                  onRetry={
                    !archived && doc.job && failed
                      ? () => void retryDocument(doc.document_id)
                      : undefined
                  }
                />
                {(doc.job?.error || doc.job?.warning) && (
                  <details className="piece-details">
                    <summary>
                      {t(doc.job.error ? "Que s’est-il passé ?" : "Remarque")}
                    </summary>
                    <p>{t(doc.job.error || doc.job.warning || "")}</p>
                  </details>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
