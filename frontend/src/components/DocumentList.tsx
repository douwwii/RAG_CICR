import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  FileText,
  FolderInput,
  LoaderCircle,
  MoreHorizontal,
  Plus,
  RotateCcw,
  ScanText,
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
}: Props) {
  const { t } = useLanguage();
  const [filter, setFilter] = useState("");
  const visibleDocuments = documents
    .filter((d) =>
      d.name.toLocaleLowerCase().includes(filter.toLocaleLowerCase()),
    )
    .sort((a, b) => Number(b.has_pdf) - Number(a.has_pdf));
  return (
    <section className="work-documents" aria-label={t("Pièces du dossier")}>
      <div className="folder-heading">
        <h2>{t("Pièces du dossier")}</h2>
        <span>{documents.length}</span>
      </div>
      {!archived && (
        <Button variant="outline" onClick={onImport}>
          <Plus size={16} aria-hidden="true" />
          {t("Ajouter des pièces")}
        </Button>
      )}
      {(documents.length > 6 || filter) && (
        <input
          className="document-find"
          type="search"
          aria-label={t("Filtrer les documents")}
          placeholder={t("Retrouver une pièce…")}
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        />
      )}
      {documentsLoading && (
        <p role="status" className="muted">
          {t("Chargement des documents…")}
        </p>
      )}
      {documentError && (
        <p role="alert" className="error-message">
          {t(documentError)}
        </p>
      )}
      <div className="work-document-list">
        {filter && visibleDocuments.length === 0 && (
          <p className="muted" role="status">
            {t("Aucun document correspondant.")}
          </p>
        )}
        {visibleDocuments.map((doc) => {
          const busy = ["running", "queued"].includes(doc.status);
          const failed = ["error", "not_indexed"].includes(doc.status);
          return (
            <div
              key={doc.document_id}
              data-status={doc.status}
              className={`work-document ${selectedDocument === doc.document_id ? "selected" : ""}`}
            >
              <button
                className="work-document-open"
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
                {doc.ocr ? (
                  <ScanText size={17} aria-hidden="true" />
                ) : (
                  <FileText size={17} aria-hidden="true" />
                )}
                <span>
                  <strong dir="auto">{doc.name}</strong>
                  <small className="document-state">
                    {busy && (
                      <LoaderCircle
                        size={12}
                        className="spin"
                        aria-hidden="true"
                      />
                    )}
                    {failed && <AlertTriangle size={12} aria-hidden="true" />}
                    {busy
                      ? t(doc.job?.stage || statusText[doc.status])
                      : t(statusText[doc.status])}
                    {doc.status === "queued" && doc.job?.blocked_by && (
                      <>
                        {" · "}
                        {t("import en cours")} :{" "}
                        <bdi>{doc.job.blocked_by.filename}</bdi>
                      </>
                    )}
                    {doc.ocr && !busy && <> · {t("scan transcrit")}</>}
                  </small>
                </span>
              </button>
              {(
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
              )}
              {(doc.job?.error || doc.job?.warning) && (
                <details className="document-details">
                  <summary>
                    {t(doc.job.error ? "Que s’est-il passé ?" : "Remarque")}
                  </summary>
                  <p>{t(doc.job.error || doc.job.warning || "")}</p>
                </details>
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}
