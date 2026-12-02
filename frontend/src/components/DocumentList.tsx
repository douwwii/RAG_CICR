import { useState } from "react";
import { FileText, Plus } from "lucide-react";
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
    <section className="work-documents" aria-label={t("Documents")}>
      <div className="folder-heading">
        <h2>{t("Documents")}</h2>
        <span>{documents.length}</span>
      </div>
      {!archived && (
        <Button variant="outline" onClick={onImport}>
          <Plus size={16} />
          {t("Ajouter des documents")}
        </Button>
      )}
      {(documents.length > 6 || filter) && (
        <input
          className="document-find"
          aria-label={t("Filtrer les documents")}
          placeholder={t("Retrouver un document…")}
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
        {visibleDocuments.map((doc) => (
          <div
            key={doc.document_id}
            className={`work-document ${selectedDocument === doc.document_id ? "selected" : ""}`}
          >
            <button
              className="work-document-open"
              onClick={() =>
                onOpen({
                  dossier_id: doc.dossier_id,
                  document_id: doc.document_id,
                  name: doc.name,
                  page: 1,
                })
              }
            >
              <FileText size={17} />
              <span>
                <strong dir="auto">
                  {doc.name}
                  {doc.ocr && <small> · OCR</small>}
                </strong>
                <small>
                  {t(
                    {
                      done: "Disponible",
                      review: "OCR à vérifier",
                      running: "En traitement",
                      queued: "En attente",
                      error: "Échec — Réessayer",
                      not_indexed: "Non indexé",
                    }[doc.status],
                  )}
                </small>
              </span>
            </button>
            {["running", "queued"].includes(doc.status) ? (
              <p className="muted" role="status">
                {t(doc.job?.stage || "En attente")}
              </p>
            ) : (
              !archived && (
                <div className="document-tools">
                  <button onClick={() => onMove(doc)}>{t("Déplacer")}</button>
                  {doc.job && ["error", "not_indexed"].includes(doc.status) && (
                    <button
                      onClick={() => {
                        void retryDocument(doc.document_id);
                      }}
                    >
                      {t("Réessayer")}
                    </button>
                  )}
                </div>
              )
            )}
            <button
              className="delete-document danger-text"
              onClick={() => onDelete(doc)}
            >
              {t("Supprimer")}
            </button>
            {(doc.job?.error || doc.job?.warning) && (
              <details>
                <summary>{t("Détails")}</summary>
                <p>{t(doc.job.error || doc.job.warning || "")}</p>
              </details>
            )}
          </div>
        ))}
      </div>
    </section>
  );
}
