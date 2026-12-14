import { useCallback, useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import {
  AlertTriangle,
  Download,
  FileText,
  Folder,
  FolderInput,
  FolderPen,
  FolderPlus,
  FolderUp,
  ListChecks,
  LoaderCircle,
  MoreHorizontal,
  Play,
  Plus,
  RotateCcw,
  ScanText,
  Search,
  Square,
  Trash2,
} from "lucide-react";
import { api } from "../api/client";
import { useLanguage } from "../i18n";
import type { Selection, SourceDocument } from "../types";
import { FolderDialog } from "./FolderDialog";
import { Button } from "./ui/button";

interface Props {
  dossier: string;
  documents: SourceDocument[];
  /** Recharge la liste après une action (OCR, rangement). */
  reload: () => Promise<void>;
  documentsLoading: boolean;
  documentError: string;
  archived: boolean;
  selectedDocument?: string;
  onImport: () => void;
  onImportFolder: () => void;
  /** Ouvre la relecture de la transcription OCR d’une pièce. */
  onReviewOCR: (document: SourceDocument) => void;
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
  stopped: "OCR arrêté",
};

/** OCR en attente ou en cours : c’est lui qu’un arrêt interrompt. */
const ocrRunning = (doc: SourceDocument) =>
  ["queued", "running"].includes(doc.status) && !!doc.job?.stage.startsWith("OCR");

interface MenuAction {
  label: string;
  icon: ReactNode;
  run: () => void;
  danger?: boolean;
}

/** Menu d’actions d’une ligne : les actions rares restent hors de vue. */
function RowMenu({ label, actions }: { label: string; actions: MenuAction[] }) {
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
  if (!actions.length) return null;
  return (
    <div className="row-menu" ref={root}>
      <button
        ref={trigger}
        type="button"
        className="row-menu-trigger"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={`${t("Actions pour")} ${label}`}
        title={t("Plus d’actions")}
        onClick={() => setOpen((v) => !v)}
      >
        <MoreHorizontal size={16} aria-hidden="true" />
      </button>
      {open && (
        <div className="row-menu-list" role="menu">
          {actions.map((action) => (
            <button
              key={action.label}
              type="button"
              role="menuitem"
              className={action.danger ? "danger-text" : undefined}
              onClick={() => {
                setOpen(false);
                action.run();
              }}
            >
              {action.icon}
              {t(action.label)}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

interface FolderNode {
  path: string;
  name: string;
  folders: FolderNode[];
  documents: SourceDocument[];
}

/** Arborescence des sous-dossiers déclarés et de ceux qui contiennent des pièces. */
function buildTree(folders: string[], documents: SourceDocument[]): FolderNode {
  const root: FolderNode = { path: "", name: "", folders: [], documents: [] };
  const nodes = new Map<string, FolderNode>([["", root]]);
  const ensure = (path: string): FolderNode => {
    const existing = nodes.get(path);
    if (existing) return existing;
    const cut = path.lastIndexOf("/");
    const parent = ensure(cut < 0 ? "" : path.slice(0, cut));
    const node: FolderNode = { path, name: path.slice(cut + 1), folders: [], documents: [] };
    parent.folders.push(node);
    nodes.set(path, node);
    return node;
  };
  folders.forEach(ensure);
  for (const doc of documents) ensure(doc.folder ?? "").documents.push(doc);
  const sort = (node: FolderNode) => {
    node.folders.sort((a, b) => a.name.localeCompare(b.name));
    node.documents.sort(
      (a, b) => Number(b.has_pdf) - Number(a.has_pdf) || a.name.localeCompare(b.name),
    );
    node.folders.forEach(sort);
  };
  sort(root);
  return root;
}

const countDocuments = (node: FolderNode): number =>
  node.documents.length + node.folders.reduce((sum, child) => sum + countDocuments(child), 0);

type FolderAction =
  | { kind: "create"; parent: string }
  | { kind: "rename"; path: string }
  | { kind: "file"; doc: SourceDocument };

export function DocumentList({
  dossier,
  documents,
  reload,
  documentsLoading,
  documentError,
  archived,
  selectedDocument,
  onImport,
  onImportFolder,
  onReviewOCR,
  onOpen,
  onMove,
  onDelete,
  retryDocument,
  header,
}: Props) {
  const { t } = useLanguage();
  const [filter, setFilter] = useState("");
  const [folders, setFolders] = useState<string[]>([]);
  const [folderAction, setFolderAction] = useState<FolderAction | null>(null);
  const [actionError, setActionError] = useState("");
  const loadFolders = useCallback(async () => {
    try {
      setFolders((await api.folders(dossier)).folders);
    } catch {
      setFolders([]);
    }
  }, [dossier]);
  const placements = documents.map((d) => d.folder ?? "").join("|");
  useEffect(() => {
    void loadFolders();
  }, [loadFolders, placements]);
  const visibleDocuments = documents
    .filter((d) =>
      d.name.toLocaleLowerCase().includes(filter.toLocaleLowerCase()),
    )
    .sort((a, b) => Number(b.has_pdf) - Number(a.has_pdf));
  const tree = buildTree(folders, documents);

  async function act(action: () => Promise<unknown>) {
    setActionError("");
    try {
      await action();
    } catch (e) {
      setActionError((e as Error).message);
    }
    await Promise.all([reload(), loadFolders()]);
  }

  function documentActions(doc: SourceDocument): MenuAction[] {
    const busy = ["running", "queued"].includes(doc.status);
    const failed = ["error", "not_indexed"].includes(doc.status);
    const job = doc.job;
    const actions: MenuAction[] = [];
    if (job && ocrRunning(doc)) {
      actions.push({ label: "Arrêter l’OCR", icon: <Square size={15} aria-hidden="true" />,
        run: () => void act(() => api.stopOCR(job.job_id)) });
    }
    if (!archived && job && doc.ocr && ["stopped", "error"].includes(doc.status)) {
      actions.push(
        { label: "Reprendre l’OCR", icon: <Play size={15} aria-hidden="true" />,
          run: () => void act(() => api.resumeOCR(job.job_id)) },
        { label: "Indexer les pages déjà transcrites", icon: <ListChecks size={15} aria-hidden="true" />,
          run: () => void act(() => api.indexPartial(job.job_id)) },
      );
    }
    if (!archived && doc.ocr && doc.status === "done") {
      actions.push({ label: "Relire la transcription", icon: <ScanText size={15} aria-hidden="true" />,
        run: () => onReviewOCR(doc) });
    }
    if (!archived && job && failed) {
      actions.push({ label: "Relancer la préparation", icon: <RotateCcw size={15} aria-hidden="true" />,
        run: () => void retryDocument(doc.document_id) });
    }
    if (!archived && job) {
      actions.push({ label: "Ranger dans un sous-dossier…", icon: <Folder size={15} aria-hidden="true" />,
        run: () => setFolderAction({ kind: "file", doc }) });
    }
    if (doc.has_source_file) {
      actions.push({ label: "Télécharger le fichier d’origine", icon: <Download size={15} aria-hidden="true" />,
        run: () => window.open(api.sourceFile(dossier, doc.document_id), "_blank", "noopener") });
    }
    if (!archived && !busy) {
      actions.push({ label: "Déplacer vers un autre dossier", icon: <FolderInput size={15} aria-hidden="true" />,
        run: () => onMove(doc) });
    }
    actions.push({ label: "Supprimer du dossier…", icon: <Trash2 size={15} aria-hidden="true" />,
      run: () => onDelete(doc), danger: true });
    return actions;
  }

  function folderActions(node: FolderNode): MenuAction[] {
    if (archived) return [];
    const actions: MenuAction[] = [
      { label: "Nouveau sous-dossier…", icon: <FolderPlus size={15} aria-hidden="true" />,
        run: () => setFolderAction({ kind: "create", parent: node.path }) },
      { label: "Renommer ou déplacer…", icon: <FolderPen size={15} aria-hidden="true" />,
        run: () => setFolderAction({ kind: "rename", path: node.path }) },
    ];
    if (!countDocuments(node)) {
      actions.push({ label: "Supprimer le sous-dossier", icon: <Trash2 size={15} aria-hidden="true" />,
        run: () => void act(() => api.deleteFolder(dossier, node.path)), danger: true });
    }
    return actions;
  }

  function renderDocument(doc: SourceDocument, showFolder = false) {
    const busy = ["running", "queued"].includes(doc.status);
    const failed = ["error", "not_indexed"].includes(doc.status);
    const pages = doc.job?.page_count;
    const job = doc.job;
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
            {showFolder && doc.folder && (
              <small className="piece-folder">
                <Folder size={12} aria-hidden="true" /> <bdi>{doc.folder}</bdi>
              </small>
            )}
            <small className="piece-state" data-status={doc.status}>
              {busy && <LoaderCircle size={12} className="spin" aria-hidden="true" />}
              {failed && <AlertTriangle size={12} aria-hidden="true" />}
              {busy ? t(doc.job?.stage || statusText[doc.status]) : t(statusText[doc.status])}
              {doc.status === "queued" && doc.job?.blocked_by && (
                <>
                  {", "}
                  {t("import en cours")} : <bdi>{doc.job.blocked_by.filename}</bdi>
                </>
              )}
              {doc.ocr && !busy && doc.status !== "stopped" && <>, {t("scan transcrit")}</>}
            </small>
          </span>
          {!!pages && (
            <span className="piece-pages">
              {pages} {t(pages > 1 ? "pages" : "page")}
            </span>
          )}
        </button>
        {job && ocrRunning(doc) && (
          <Button
            type="button"
            variant="ghost"
            className="piece-stop"
            onClick={() => void act(() => api.stopOCR(job.job_id))}
            disabled={job.stage === "OCR : arrêt demandé"}
          >
            <Square size={14} aria-hidden="true" />
            {t("Arrêter l’OCR")}
          </Button>
        )}
        <RowMenu label={doc.name} actions={documentActions(doc)} />
        {(doc.job?.error || doc.job?.warning) && (
          <details className="piece-details">
            <summary>{t(doc.job.error ? "Que s’est-il passé ?" : "Remarque")}</summary>
            <p>{t(doc.job.error || doc.job.warning || "")}</p>
          </details>
        )}
      </li>
    );
  }

  function renderFolder(node: FolderNode) {
    return (
      <li key={node.path} className="folder-row">
        <details open>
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

  const dialog = folderAction && (
    <FolderDialog
      key={JSON.stringify(folderAction)}
      title={t(
        folderAction.kind === "create"
          ? "Nouveau sous-dossier"
          : folderAction.kind === "rename"
            ? "Renommer ou déplacer le sous-dossier"
            : "Ranger la pièce",
      )}
      initial={
        folderAction.kind === "create"
          ? folderAction.parent && folderAction.parent + "/"
          : folderAction.kind === "rename"
            ? folderAction.path
            : folderAction.doc.folder ?? ""
      }
      allowRoot={folderAction.kind === "file"}
      suggestions={folders}
      submitLabel={t(folderAction.kind === "create" ? "Créer" : folderAction.kind === "rename" ? "Renommer" : "Ranger")}
      onClose={() => setFolderAction(null)}
      onSubmit={async (path) => {
        if (folderAction.kind === "create") await api.createFolder(dossier, path);
        else if (folderAction.kind === "rename") await api.renameFolder(dossier, folderAction.path, path);
        else await api.setDocumentFolder(dossier, folderAction.doc.document_id, path);
        await Promise.all([reload(), loadFolders()]);
      }}
    />
  );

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
      {actionError && (
        <p role="alert" className="error-message">
          {t(actionError)}
        </p>
      )}
      {!archived && documents.length > 0 && (
        <div className="pieces-toolbar">
          <Button type="button" variant="ghost" onClick={() => setFolderAction({ kind: "create", parent: "" })}>
            <FolderPlus size={16} aria-hidden="true" />
            {t("Nouveau sous-dossier")}
          </Button>
        </div>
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
              "Importez un dossier complet ou des fichiers : PDF, Word, tableurs, photos, courriels ou textes. Les scans et les photos sont transcrits automatiquement.",
            )}
          </p>
          {!archived && (
            <div className="empty-state-actions">
              <Button type="button" onClick={onImportFolder}>
                <FolderUp size={16} aria-hidden="true" />
                {t("Importer un dossier")}
              </Button>
              <Button type="button" variant="outline" onClick={onImport}>
                <Plus size={16} aria-hidden="true" />
                {t("Ajouter des pièces")}
              </Button>
            </div>
          )}
        </div>
      )}
      {filter && visibleDocuments.length === 0 && (
        <p className="muted" role="status">
          {t("Aucun document correspondant.")}
        </p>
      )}
      {filter
        ? visibleDocuments.length > 0 && (
            <ul className="pieces-list">{visibleDocuments.map((doc) => renderDocument(doc, true))}</ul>
          )
        : (tree.folders.length > 0 || tree.documents.length > 0) && (
            <ul className="pieces-list">
              {tree.folders.map(renderFolder)}
              {tree.documents.map((doc) => renderDocument(doc))}
            </ul>
          )}
      {dialog}
    </section>
  );
}
