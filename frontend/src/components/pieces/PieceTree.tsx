import type { MouseEvent } from "react";
import {
  AlertTriangle,
  FileSpreadsheet,
  FileText,
  FileAudio,
  Folder,
  Globe,
  Image,
  LoaderCircle,
  Mail,
  ScanText,
  Square,
} from "lucide-react";
import { useLanguage } from "../../i18n";
import type { SourceDocument } from "../../types";
import { Button } from "../ui/button";
import {
  busy,
  buildTree,
  countDocuments,
  isFiltering,
  ocrRunning,
  pieceFamily,
  statusText,
  type FolderNode,
  type PieceFamily,
  type PieceFilter,
} from "./pieceModel";
import { RowMenu, type MenuAction } from "./RowMenu";

/** Au-delà, les sous-dossiers s’ouvrent à la demande : l’arbre reste lisible et rapide. */
const COLLAPSE_ABOVE = 200;

const familyIcon: Record<PieceFamily, typeof FileText> = {
  pdf: FileText,
  scan: ScanText,
  image: Image,
  email: Mail,
  office: FileSpreadsheet,
  html: Globe,
  text: FileText,
  audio: FileAudio,
};

interface Props {
  documents: SourceDocument[];
  /** Pièces dans l’ordre affiché (arbre ou liste filtrée). */
  ordered: SourceDocument[];
  folders: string[];
  filter: PieceFilter;
  current: string | null;
  selected: Set<string>;
  onSelect: (doc: SourceDocument, range: boolean) => void;
  onOpen: (doc: SourceDocument) => void;
  onStop: (doc: SourceDocument) => void;
  documentActions: (doc: SourceDocument) => MenuAction[];
  folderActions: (node: FolderNode) => MenuAction[];
  selectable: boolean;
}

export function PieceTree({
  documents,
  ordered,
  folders,
  filter,
  current,
  selected,
  onSelect,
  onOpen,
  onStop,
  documentActions,
  folderActions,
  selectable,
}: Props) {
  const { t } = useLanguage();
  const collapse = documents.length > COLLAPSE_ABOVE;

  function renderDocument(doc: SourceDocument, showFolder = false) {
    const running = busy(doc);
    const failed = ["error", "not_indexed"].includes(doc.status);
    const Icon = familyIcon[pieceFamily(doc)];
    const job = doc.job;
    return (
      <li
        key={doc.document_id}
        data-status={doc.status}
        className="piece-row"
        aria-current={current === doc.document_id || undefined}
      >
        {selectable && (
          <input
            type="checkbox"
            className="piece-check"
            aria-label={`${t("Sélectionner")} ${doc.name}`}
            checked={selected.has(doc.document_id)}
            onChange={() => undefined}
            onClick={(event: MouseEvent<HTMLInputElement>) =>
              onSelect(doc, event.shiftKey)
            }
          />
        )}
        <button
          className="piece-open"
          title={t("Ouvrir la fiche de la pièce")}
          onClick={() => onOpen(doc)}
        >
          <span className="piece-icon" aria-hidden="true">
            <Icon size={18} />
          </span>
          <span className="piece-text">
            <strong dir="auto">{doc.name}</strong>
            {showFolder && doc.folder && (
              <small className="piece-folder">
                <Folder size={12} aria-hidden="true" /> <bdi>{doc.folder}</bdi>
              </small>
            )}
            <small className="piece-state" data-status={doc.status}>
              {running && (
                <LoaderCircle size={12} className="spin" aria-hidden="true" />
              )}
              {failed && <AlertTriangle size={12} aria-hidden="true" />}
              {running
                ? t(job?.stage || statusText[doc.status])
                : t(statusText[doc.status])}
              {doc.status === "queued" && job?.blocked_by && (
                <>
                  {", "}
                  {t("import en cours :")} <bdi>{job.blocked_by.filename}</bdi>
                </>
              )}
              {!running && !!doc.unreviewed_pages && (
                <span className="piece-unreviewed">
                  {"· "}
                  {t("OCR non relu")}
                </span>
              )}
              {doc.audio_unreviewed && (
                <span className="piece-unreviewed"> · {t("Transcription non relue")}</span>
              )}
            </small>
          </span>
          {!!job?.page_count && (
            <span className="piece-pages">
              {job.page_count} {t(job.page_count > 1 ? "pages" : "page")}
            </span>
          )}
        </button>
        {job && ocrRunning(doc) && (
          <Button
            type="button"
            variant="ghost"
            className="piece-stop"
            title={t("Arrêter l’OCR")}
            aria-label={`${t("Arrêter l’OCR")}, ${doc.name}`}
            onClick={() => onStop(doc)}
            disabled={job.stage === "OCR : arrêt demandé"}
          >
            <Square size={14} aria-hidden="true" />
          </Button>
        )}
        <RowMenu label={doc.name} actions={documentActions(doc)} />
      </li>
    );
  }

  function renderFolder(node: FolderNode) {
    return (
      <li key={node.path} className="folder-row">
        <details open={!collapse}>
          <summary>
            <Folder size={16} aria-hidden="true" />
            <strong dir="auto">{node.name}</strong>
            <span className="piece-pages">{countDocuments(node)}</span>
          </summary>
          <ul className="pieces-list folder-children">
            {node.folders.map(renderFolder)}
            {node.documents.map((doc) => renderDocument(doc))}
          </ul>
        </details>
        <RowMenu label={node.path} actions={folderActions(node)} />
      </li>
    );
  }

  if (isFiltering(filter)) {
    return ordered.length ? (
      <ul className="pieces-list">
        {ordered.map((doc) => renderDocument(doc, true))}
      </ul>
    ) : (
      <p className="muted" role="status">
        {t("Aucun document correspondant.")}
      </p>
    );
  }
  const tree = buildTree(folders, documents);
  return (
    <ul className="pieces-list">
      {tree.folders.map(renderFolder)}
      {tree.documents.map((doc) => renderDocument(doc))}
    </ul>
  );
}
