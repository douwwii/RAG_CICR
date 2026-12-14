import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from "react";
import type { ReactNode } from "react";
import {
  ArrowLeft,
  Download,
  FileText,
  Folder,
  FolderInput,
  FolderPen,
  FolderPlus,
  FolderUp,
  ListChecks,
  Play,
  Plus,
  RotateCcw,
  Search,
  Square,
  Trash2,
  X,
} from "lucide-react";
import { api } from "../../api/client";
import { useLanguage } from "../../i18n";
import type { Dossier, SourceDocument } from "../../types";
import { FolderDialog } from "../FolderDialog";
import { Button } from "../ui/button";
import {
  busy,
  chipLabels,
  countDocuments,
  emptyFilter,
  ocrRunning,
  orderedDocuments,
  type FolderNode,
  type PieceChip,
  type PieceFilter,
} from "./pieceModel";
import { IngestionBanner } from "./IngestionBanner";
import { PieceTree } from "./PieceTree";
import type { MenuAction } from "./RowMenu";
import type { PieceRouter } from "./usePieceRoute";

export interface PiecesViewProps {
  dossier: string;
  dossiers: Dossier[];
  documents: SourceDocument[];
  reload: () => Promise<void>;
  documentsLoading: boolean;
  documentError: string;
  archived: boolean;
  route: PieceRouter;
  onImport: () => void;
  onImportFolder: () => void;
  onMove: (document: SourceDocument) => void;
  onDelete: (document: SourceDocument) => void;
  retryDocument: (id: string) => Promise<void>;
  /** Fiche de la pièce ouverte, rendue par l’application (navigation vers les autres onglets). */
  renderSheet: (doc: SourceDocument, context: SheetContext) => ReactNode;
  header?: ReactNode;
}

/** Ce que la vue transmet à la fiche : ordre de navigation et actions de ligne. */
export interface SheetContext {
  ordered: SourceDocument[];
  actions: MenuAction[];
  folders: string[];
}

type FolderAction =
  | { kind: "create"; parent: string }
  | { kind: "rename"; path: string }
  | { kind: "file"; docs: SourceDocument[] };

type Bulk = "move" | "delete" | null;

const CHIPS: PieceChip[] = [
  "attention",
  "unreviewed",
  "audio",
  "scans",
  "emails",
  "office",
];

export function PiecesView({
  dossier,
  dossiers,
  documents,
  reload,
  documentsLoading,
  documentError,
  archived,
  route,
  onImport,
  onImportFolder,
  onMove,
  onDelete,
  retryDocument,
  renderSheet,
  header,
}: PiecesViewProps) {
  const { t } = useLanguage();
  const [filter, setFilter] = useState<PieceFilter>(emptyFilter);
  const [folders, setFolders] = useState<string[]>([]);
  const [folderAction, setFolderAction] = useState<FolderAction | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [bulk, setBulk] = useState<Bulk>(null);
  const [message, setMessage] = useState<{
    tone: "done" | "error";
    text: string;
  } | null>(null);
  const anchor = useRef<string | null>(null);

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

  const ordered = useMemo(
    () => orderedDocuments(documents, folders, filter),
    [documents, folders, filter],
  );
  const byId = useMemo(
    () => new Map(documents.map((d) => [d.document_id, d])),
    [documents],
  );
  const current = route.piece ? (byId.get(route.piece) ?? null) : null;

  // Sélection : les pièces disparues (supprimées, déplacées) en sortent.
  useEffect(() => {
    setSelected((old) => {
      const kept = new Set([...old].filter((id) => byId.has(id)));
      return kept.size === old.size ? old : kept;
    });
  }, [byId]);

  // Pièce ouverte disparue du dossier (suppression ailleurs, changement de dossier).
  const lost =
    !!route.piece &&
    !documentsLoading &&
    !documentError &&
    documents.length > 0 &&
    !current;
  useEffect(() => {
    if (!lost) return;
    route.close();
    setMessage({
      tone: "error",
      text: t("Cette pièce n’est plus dans le dossier."),
    });
  }, [lost, route, t]);

  async function act(action: () => Promise<unknown>) {
    setMessage(null);
    try {
      await action();
    } catch (e) {
      setMessage({ tone: "error", text: t((e as Error).message) });
    }
    await Promise.all([reload(), loadFolders()]);
  }

  function documentActions(doc: SourceDocument): MenuAction[] {
    const failed = ["error", "not_indexed"].includes(doc.status);
    const job = doc.job;
    const actions: MenuAction[] = [];
    if (job && ocrRunning(doc)) {
      actions.push({
        label: "Arrêter l’OCR",
        icon: <Square size={15} aria-hidden="true" />,
        run: () => void act(() => api.stopOCR(job.job_id)),
      });
    }
    if (
      !archived &&
      job &&
      doc.ocr &&
      ["stopped", "error"].includes(doc.status)
    ) {
      actions.push(
        {
          label: "Reprendre l’OCR",
          icon: <Play size={15} aria-hidden="true" />,
          run: () => void act(() => api.resumeOCR(job.job_id)),
        },
        {
          label: "Indexer les pages déjà transcrites",
          icon: <ListChecks size={15} aria-hidden="true" />,
          run: () => void act(() => api.indexPartial(job.job_id)),
        },
      );
    }
    if (!archived && job && failed) {
      actions.push({
        label: "Relancer la préparation",
        icon: <RotateCcw size={15} aria-hidden="true" />,
        run: () => void retryDocument(doc.document_id),
      });
    }
    if (!archived && job) {
      actions.push({
        label: "Ranger dans un sous-dossier…",
        icon: <Folder size={15} aria-hidden="true" />,
        run: () => setFolderAction({ kind: "file", docs: [doc] }),
      });
    }
    if (doc.has_source_file) {
      actions.push({
        label: "Télécharger le fichier d’origine",
        icon: <Download size={15} aria-hidden="true" />,
        run: () =>
          window.open(
            api.sourceFile(dossier, doc.document_id),
            "_blank",
            "noopener",
          ),
      });
    }
    if (!archived && !busy(doc)) {
      actions.push({
        label: "Déplacer vers un autre dossier",
        icon: <FolderInput size={15} aria-hidden="true" />,
        run: () => onMove(doc),
      });
    }
    actions.push({
      label: "Supprimer du dossier…",
      icon: <Trash2 size={15} aria-hidden="true" />,
      run: () => onDelete(doc),
      danger: true,
    });
    return actions;
  }

  function folderActions(node: FolderNode): MenuAction[] {
    if (archived) return [];
    const actions: MenuAction[] = [
      {
        label: "Nouveau sous-dossier…",
        icon: <FolderPlus size={15} aria-hidden="true" />,
        run: () => setFolderAction({ kind: "create", parent: node.path }),
      },
      {
        label: "Renommer ou déplacer…",
        icon: <FolderPen size={15} aria-hidden="true" />,
        run: () => setFolderAction({ kind: "rename", path: node.path }),
      },
    ];
    if (!countDocuments(node)) {
      actions.push({
        label: "Supprimer le sous-dossier",
        icon: <Trash2 size={15} aria-hidden="true" />,
        run: () => void act(() => api.deleteFolder(dossier, node.path)),
        danger: true,
      });
    }
    return actions;
  }

  function select(doc: SourceDocument, range: boolean) {
    const start = anchor.current;
    anchor.current = doc.document_id;
    setSelected((old) => {
      const next = new Set(old);
      const ids = ordered.map((d) => d.document_id);
      const from = start ? ids.indexOf(start) : -1;
      const to = ids.indexOf(doc.document_id);
      if (range && from >= 0 && to >= 0) {
        const value = !old.has(doc.document_id);
        for (const id of ids.slice(
          Math.min(from, to),
          Math.max(from, to) + 1,
        )) {
          if (value) next.add(id);
          else next.delete(id);
        }
      } else if (next.has(doc.document_id)) next.delete(doc.document_id);
      else next.add(doc.document_id);
      return next;
    });
  }

  const chosen = [...selected]
    .map((id) => byId.get(id))
    .filter((d): d is SourceDocument => !!d);

  /** Actions groupées : appels un par un, compte rendu des échecs avec le nom des pièces. */
  async function runBulk(
    docs: SourceDocument[],
    run: (doc: SourceDocument) => Promise<unknown>,
  ) {
    setMessage(null);
    const failures: string[] = [];
    const failed = new Set<string>();
    for (const doc of docs) {
      try {
        await run(doc);
      } catch (e) {
        failed.add(doc.document_id);
        failures.push(`${doc.name} (${t((e as Error).message)})`);
      }
    }
    setSelected(failed);
    await Promise.all([reload(), loadFolders()]);
    const done = docs.length - failures.length;
    setMessage({
      tone: failures.length ? "error" : "done",
      text:
        `${done} ${t("pièce(s) traitée(s)")}` +
        (failures.length
          ? ` · ${failures.length} ${t("échec(s) :")} ${failures.join(" ; ")}`
          : ""),
    });
  }

  const resumable = chosen.filter(
    (d) => d.job && d.ocr && ["stopped", "error"].includes(d.status),
  );
  const stoppable = chosen.filter((d) => d.job && ocrRunning(d));
  const idle = chosen.filter((d) => !busy(d));

  const folderDialog = folderAction && (
    <FolderDialog
      key={JSON.stringify(
        folderAction.kind === "file"
          ? folderAction.docs.map((d) => d.document_id)
          : folderAction,
      )}
      title={t(
        folderAction.kind === "create"
          ? "Nouveau sous-dossier"
          : folderAction.kind === "rename"
            ? "Renommer ou déplacer le sous-dossier"
            : folderAction.docs.length > 1
              ? "Ranger les pièces sélectionnées"
              : "Ranger la pièce",
      )}
      initial={
        folderAction.kind === "create"
          ? folderAction.parent && folderAction.parent + "/"
          : folderAction.kind === "rename"
            ? folderAction.path
            : folderAction.docs.length === 1
              ? (folderAction.docs[0].folder ?? "")
              : ""
      }
      allowRoot={folderAction.kind === "file"}
      suggestions={folders}
      submitLabel={t(
        folderAction.kind === "create"
          ? "Créer"
          : folderAction.kind === "rename"
            ? "Renommer"
            : "Ranger",
      )}
      onClose={() => setFolderAction(null)}
      onSubmit={async (path) => {
        if (folderAction.kind === "create")
          await api.createFolder(dossier, path);
        else if (folderAction.kind === "rename")
          await api.renameFolder(dossier, folderAction.path, path);
        else if (folderAction.docs.length === 1)
          await api.setDocumentFolder(
            dossier,
            folderAction.docs[0].document_id,
            path,
          );
        else {
          await runBulk(folderAction.docs, (doc) =>
            api.setDocumentFolder(dossier, doc.document_id, path),
          );
          return;
        }
        await Promise.all([reload(), loadFolders()]);
      }}
    />
  );

  const empty = !documentsLoading && !documentError && !documents.length;
  return (
    <section
      className="pieces-view"
      aria-label={t("Pièces du dossier")}
      data-open={current ? "true" : undefined}
    >
      {header}
      {!empty && (
        <IngestionBanner
          dossier={dossier}
          documents={documents}
          archived={archived}
          onImport={onImport}
          onImportFolder={onImportFolder}
          onShowAttention={() =>
            setFilter({ text: "", chips: new Set(["attention"]) })
          }
          onOpenPiece={(id) => route.open(id)}
        />
      )}
      {documentError && (
        <p role="alert" className="error-message">
          {t(documentError)}
        </p>
      )}
      {message && (
        <p
          role={message.tone === "error" ? "alert" : "status"}
          className={message.tone === "error" ? "error-message" : "notice"}
        >
          {message.text}
          <button
            type="button"
            className="link-button"
            onClick={() => setMessage(null)}
            aria-label={t("Fermer")}
          >
            <X size={14} aria-hidden="true" />
          </button>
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
      {empty && (
        <div className="empty-state">
          <FileText size={26} aria-hidden="true" />
          <h3>{t("Aucune pièce dans ce dossier")}</h3>
          <p>
            {t(
              "Importez un dossier complet ou des fichiers. Les scans, photos et enregistrements audio sont transcrits automatiquement.",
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
      {documents.length > 0 && (
        <div className="pieces-columns">
          <aside
            className="pieces-aside"
            aria-label={t("Arborescence des pièces")}
          >
            <div className="pieces-filter">
              <Search size={16} aria-hidden="true" />
              <input
                type="search"
                aria-label={t("Filtrer les documents")}
                placeholder={t("Retrouver une pièce…")}
                value={filter.text}
                onChange={(e) =>
                  setFilter((old) => ({ ...old, text: e.target.value }))
                }
              />
            </div>
            <div
              className="pieces-chips"
              role="group"
              aria-label={t("Filtres")}
            >
              {CHIPS.map((chip) => (
                <button
                  key={chip}
                  type="button"
                  className="chip"
                  aria-pressed={filter.chips.has(chip)}
                  onClick={() =>
                    setFilter((old) => {
                      const chips = new Set(old.chips);
                      if (chips.has(chip)) chips.delete(chip);
                      else chips.add(chip);
                      return { ...old, chips };
                    })
                  }
                >
                  {t(chipLabels[chip])}
                </button>
              ))}
            </div>
            {!archived && (
              <div className="pieces-toolbar">
                {chosen.length > 0 ? (
                  <div
                    className="bulk-bar"
                    role="toolbar"
                    aria-label={t("Actions sur la sélection")}
                  >
                    <strong>
                      {chosen.length} {t("sélectionnée(s)")}
                    </strong>
                    <Button
                      type="button"
                      variant="ghost"
                      onClick={() =>
                        setFolderAction({ kind: "file", docs: chosen })
                      }
                    >
                      <Folder size={15} aria-hidden="true" />
                      {t("Ranger dans un sous-dossier…")}
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      disabled={!idle.length}
                      onClick={() => setBulk("move")}
                    >
                      <FolderInput size={15} aria-hidden="true" />
                      {t("Déplacer vers un autre dossier")}
                    </Button>
                    {resumable.length > 0 && (
                      <Button
                        type="button"
                        variant="ghost"
                        onClick={() =>
                          void runBulk(resumable, (doc) =>
                            api.resumeOCR(doc.job!.job_id),
                          )
                        }
                      >
                        <Play size={15} aria-hidden="true" />
                        {t("Reprendre l’OCR")}
                      </Button>
                    )}
                    {stoppable.length > 0 && (
                      <Button
                        type="button"
                        variant="ghost"
                        onClick={() =>
                          void runBulk(stoppable, (doc) =>
                            api.stopOCR(doc.job!.job_id),
                          )
                        }
                      >
                        <Square size={15} aria-hidden="true" />
                        {t("Arrêter l’OCR")}
                      </Button>
                    )}
                    <Button
                      type="button"
                      variant="ghost"
                      className="danger-text"
                      disabled={!idle.length}
                      onClick={() => setBulk("delete")}
                    >
                      <Trash2 size={15} aria-hidden="true" />
                      {t("Supprimer")}
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      onClick={() => setSelected(new Set())}
                    >
                      <X size={15} aria-hidden="true" />
                      {t("Désélectionner")}
                    </Button>
                  </div>
                ) : (
                  <>
                    <Button
                      type="button"
                      variant="ghost"
                      onClick={() =>
                        setFolderAction({ kind: "create", parent: "" })
                      }
                    >
                      <FolderPlus size={16} aria-hidden="true" />
                      {t("Nouveau sous-dossier")}
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      onClick={() =>
                        setSelected(new Set(ordered.map((d) => d.document_id)))
                      }
                    >
                      <ListChecks size={16} aria-hidden="true" />
                      {t("Tout sélectionner")}
                    </Button>
                  </>
                )}
              </div>
            )}
            <PieceTree
              documents={documents}
              ordered={ordered}
              folders={folders}
              filter={filter}
              current={route.piece}
              selected={selected}
              selectable={!archived}
              onSelect={select}
              onOpen={(doc) => route.open(doc.document_id, doc.audio ? "audio" : "resume")}
              onStop={(doc) => void act(() => api.stopOCR(doc.job!.job_id))}
              documentActions={documentActions}
              folderActions={folderActions}
            />
          </aside>
          <div className="pieces-main">
            {current ? (
              <>
                <Button
                  type="button"
                  variant="ghost"
                  className="pieces-back"
                  onClick={route.close}
                >
                  <ArrowLeft size={16} aria-hidden="true" />
                  {t("Retour à la liste")}
                </Button>
                {renderSheet(current, {
                  ordered,
                  actions: documentActions(current),
                  folders,
                })}
              </>
            ) : (
              <div className="pieces-placeholder">
                <FileText size={26} aria-hidden="true" />
                <p>
                  {t(
                    "Choisissez une pièce pour voir sa fiche : résumé, pages, images et liens.",
                  )}
                </p>
              </div>
            )}
          </div>
        </div>
      )}
      {folderDialog}
      {bulk === "move" && (
        <BulkMoveDialog
          count={idle.length}
          dossiers={dossiers.filter(
            (d) => !d.archived && d.dossier_id !== dossier,
          )}
          onClose={() => setBulk(null)}
          onSubmit={(destination) =>
            runBulk(idle, (doc) =>
              api.moveDocument(dossier, doc.document_id, destination),
            )
          }
        />
      )}
      {bulk === "delete" && (
        <BulkDeleteDialog
          names={idle.map((d) => d.name)}
          skipped={chosen.length - idle.length}
          onClose={() => setBulk(null)}
          onSubmit={() =>
            runBulk(idle, (doc) => api.deleteItem(dossier, doc.document_id))
          }
        />
      )}
    </section>
  );
}

function useModal() {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    ref.current?.showModal();
  }, []);
  return ref;
}

function BulkMoveDialog({
  count,
  dossiers,
  onClose,
  onSubmit,
}: {
  count: number;
  dossiers: Dossier[];
  onClose: () => void;
  onSubmit: (destination: string) => Promise<void>;
}) {
  const { t } = useLanguage();
  const ref = useModal();
  const id = useId();
  const [destination, setDestination] = useState(dossiers[0]?.dossier_id ?? "");
  const [working, setWorking] = useState(false);
  return (
    <dialog
      ref={ref}
      className="manage-dialog"
      aria-labelledby={`${id}-title`}
      onCancel={(e) => (working ? e.preventDefault() : onClose())}
    >
      <form
        method="dialog"
        onSubmit={async (event) => {
          event.preventDefault();
          setWorking(true);
          await onSubmit(destination);
          onClose();
        }}
      >
        <h2 id={`${id}-title`}>
          {t("Déplacer")} {count} {t("pièce(s) vers un autre dossier")}
        </h2>
        {dossiers.length ? (
          <>
            <label htmlFor={`${id}-target`}>
              {t("Dossier de destination")}
            </label>
            <select
              id={`${id}-target`}
              value={destination}
              onChange={(e) => setDestination(e.target.value)}
            >
              {dossiers.map((d) => (
                <option key={d.dossier_id} value={d.dossier_id}>
                  {d.title}
                </option>
              ))}
            </select>
            <p className="muted">
              {t(
                "Les passages épinglés restent dans le carnet du dossier d’origine. Les pièces arrivent à la racine du dossier de destination.",
              )}
            </p>
          </>
        ) : (
          <p className="muted">{t("Aucun autre dossier actif.")}</p>
        )}
        <div className="dialog-actions">
          <Button
            type="button"
            variant="outline"
            disabled={working}
            onClick={onClose}
          >
            {t("Annuler")}
          </Button>
          <Button type="submit" disabled={working || !destination}>
            {t("Déplacer")}
          </Button>
        </div>
      </form>
    </dialog>
  );
}

function BulkDeleteDialog({
  names,
  skipped,
  onClose,
  onSubmit,
}: {
  names: string[];
  skipped: number;
  onClose: () => void;
  onSubmit: () => Promise<void>;
}) {
  const { t } = useLanguage();
  const ref = useModal();
  const id = useId();
  const [confirmed, setConfirmed] = useState(false);
  const [working, setWorking] = useState(false);
  return (
    <dialog
      ref={ref}
      className="manage-dialog"
      aria-labelledby={`${id}-title`}
      onCancel={(e) => (working ? e.preventDefault() : onClose())}
    >
      <form
        method="dialog"
        onSubmit={async (event) => {
          event.preventDefault();
          setWorking(true);
          await onSubmit();
          onClose();
        }}
      >
        <h2 id={`${id}-title`}>
          {t("Supprimer")} {names.length} {t("pièce(s) du dossier")}
        </h2>
        <ul className="bulk-names">
          {names.slice(0, 12).map((name) => (
            <li key={name}>
              <bdi>{name}</bdi>
            </li>
          ))}
          {names.length > 12 && (
            <li>
              … {names.length - 12} {t("autre(s)")}
            </li>
          )}
        </ul>
        {skipped > 0 && (
          <p className="muted">
            {skipped}{" "}
            {t("pièce(s) en cours de traitement ne seront pas supprimées.")}
          </p>
        )}
        <p>
          {t(
            "La suppression retire les passages, les fichiers reçus et les artefacts. Les passages épinglés restent lisibles dans le carnet.",
          )}
        </p>
        <label className="check">
          <input
            type="checkbox"
            checked={confirmed}
            onChange={(e) => setConfirmed(e.target.checked)}
          />
          {t("Je confirme la suppression définitive.")}
        </label>
        <div className="dialog-actions">
          <Button
            type="button"
            variant="outline"
            disabled={working}
            onClick={onClose}
          >
            {t("Annuler")}
          </Button>
          <Button
            type="submit"
            className="danger"
            disabled={working || !confirmed}
          >
            {t("Supprimer")}
          </Button>
        </div>
      </form>
    </dialog>
  );
}
