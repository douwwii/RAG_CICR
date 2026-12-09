import { OCRPanel } from "./components/OCRPanel";
import { DeleteDialog } from "./components/DeleteDialog";
import type { DeleteTarget } from "./components/DeleteDialog";
import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  BookOpen,
  Folder,
  FolderArchive,
  LoaderCircle,
  NotebookPen,
  Plus,
  ScanText,
  Search,
  Settings2,
  SlidersHorizontal,
  X,
  Zap,
} from "lucide-react";
import { useLanguage, LanguageSelector } from "./i18n";
import { api } from "./api/client";
import { useDocuments } from "./hooks/useDocuments";
import { usePersistentState } from "./hooks/usePersistentState";
import { useServices } from "./hooks/useServices";
import { Button } from "./components/ui/button";
import { DocumentList } from "./components/DocumentList";
import { ImportDialog } from "./components/ImportDialog";
import { DocumentAnalysisPanel } from "./components/DocumentAnalysisPanel";
import { GeneralPanel } from "./components/GeneralPanel";
import { HelpDialog } from "./components/HelpDialog";
import { SourceViewer } from "./components/SourceViewer";
import {
  ExcerptText,
  ExcerptTranslations,
  TranslatableExcerpt,
} from "./components/ExcerptTranslations";
import { SearchAssessment } from "./components/SearchAssessment";
import {
  ExactPager,
  ExactTotals,
  FusionNote,
  SearchKindPicker,
  isExactSummary,
  isSearchKind,
  relativeMatches,
} from "./components/ExactSearch";
import { PinButton } from "./components/PinButton";
import { ServiceStatus } from "./components/ServiceStatus";
import { useToast } from "./components/Toast";
import { WorkspacePanel } from "./components/WorkspacePanel";
import type { ProfileTarget } from "./components/workspace/ProfileView";
import { useWorkspace, type WorkspaceApi } from "./hooks/useWorkspace";
import { ManageDialog } from "./components/ManageDialog";
import type { ManagementAction } from "./components/ManageDialog";
import type {
  Dossier,
  HistoryEntry,
  HistoryPassage,
  Hit,
  SearchKind,
  SearchResponse,
  Selection,
  WorkspaceItem,
} from "./types";

type Tab = "search" | "ocr" | "general" | "workspace";
const tabs: Tab[] = ["general", "search", "workspace", "ocr"];
/** Profil à ouvrir dans le carnet depuis un autre onglet ; sans cible, la liste des noms. */
export type ProfileRequest = {
  target: ProfileTarget | null;
  nonce: number;
} | null;
export type Replay = {
  kind: HistoryEntry["kind"];
  question: string;
  nonce: number;
} | null;

const relevanceLabel = {
  direct: "Répond directement",
  partial: "Répond en partie",
  context: "Apporte du contexte",
  unrelated: "Sujet voisin seulement",
} as const;

function hitPassage(hit: Hit): HistoryPassage {
  return {
    document_id: hit.document_id,
    name: hit.name,
    text: hit.text,
    title: hit.title,
    page: hit.page_start,
    page_end: hit.page_end,
    relevance: hit.relevance,
    content_kind: hit.content_kind ?? null,
    has_original_pdf: hit.has_original_pdf,
  };
}

export default function App() {
  const { t } = useLanguage();
  const notify = useToast();
  const services = useServices();
  const ocrWorkspace = "__ocr_workspace__";
  const ocrDocuments = useDocuments(ocrWorkspace);
  const [tab, setTab] = usePersistentState<Tab>("sillage-tab", "search", (v) =>
    tabs.includes(v as Tab),
  );
  const [searchMode, setSearchMode] = usePersistentState<
    "specific" | "document"
  >(
    "sillage-search-mode",
    "specific",
    (v) => v === "specific" || v === "document",
  );
  const [savedDossier, setSavedDossier] = usePersistentState(
    "sillage-dossier",
    "",
    (v) => typeof v === "string",
  );
  const [guideSeen, setGuideSeen] = usePersistentState(
    "sillage-guide-vu",
    false,
    (v) => typeof v === "boolean",
  );
  const [deleting, setDeleting] = useState<DeleteTarget | null>(null);
  const [dossiers, setDossiers] = useState<Dossier[]>([]);
  const [dossier, setDossierState] = useState("");
  const [catalogLoading, setCatalogLoading] = useState(true);
  const [error, setError] = useState("");
  const [question, setQuestion] = useState("");
  const [diversify, setDiversify] = useState(false);
  const [quick, setQuick] = useState(false);
  const [searchKind, setSearchKind] = usePersistentState<SearchKind>(
    "sillage-search-kind",
    "semantic",
    isSearchKind,
  );
  const [prefix, setPrefix] = useState(false);
  const exactKind = searchKind === "exact";
  const [candidateCount, setCandidateCount] = useState(50);
  const [resultCount, setResultCount] = useState(5);
  const [searchDocuments, setSearchDocuments] = useState<string[]>([]);
  const [submitted, setSubmitted] = useState("");
  const [analysis, setAnalysis] = useState<SearchResponse | null>(null);
  const [recorded, setRecorded] = useState(false);
  const [searching, setSearching] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [selection, setSelection] = useState<Selection | null>(null);
  const [importing, setImporting] = useState(false);
  const [management, setManagement] = useState<ManagementAction | null>(null);
  const [archived, setArchived] = useState(false);
  const [catalogError, setCatalogError] = useState("");
  const [focus, setFocus] = useState<{ item: string; nonce: number } | null>(
    null,
  );
  const [replay, setReplay] = useState<Replay>(null);
  const [profileRequest, setProfileRequest] = useState<ProfileRequest>(null);
  const catalogRequest = useRef(0);
  const [analysisDocuments, setAnalysisDocuments] = useState<string[]>([]);
  const controller = useRef<AbortController | null>(null);
  const questionField = useRef<HTMLTextAreaElement>(null);
  const {
    documents,
    error: documentError,
    loading: documentsLoading,
    reload,
  } = useDocuments(dossier);
  const workspace = useWorkspace(dossier);
  const active = dossiers.find((d) => d.dossier_id === dossier);
  // Mode « Sens + mot exact » : un terme entre guillemets absent des pièces vide la recherche.
  const requiredMissing =
    !!analysis &&
    !analysis.results.length &&
    !!analysis.exact &&
    !isExactSummary(analysis.exact) &&
    analysis.exact.required.length > 0;
  const pending = documents.filter((d) =>
    ["queued", "running"].includes(d.status),
  );
  const ready = documents.filter(
    (d) => d.dossier_id === dossier && d.status === "done",
  );
  const analysisDown = services?.analysis.status === "unreachable";

  /** Le carnet, avec une confirmation visible à chaque épinglage. */
  const notebook: WorkspaceApi = {
    ...workspace,
    async pin(values) {
      const existing = workspace.find(values.document_id, values.text);
      const item: WorkspaceItem = await workspace.pin(values);
      notify(
        existing
          ? "Ce passage était déjà dans le carnet"
          : "Passage épinglé dans le carnet",
        {
          action: {
            label: "Voir dans le carnet",
            run: () => showInNotebook(item.item_id),
          },
        },
      );
      return item;
    },
  };

  function showInNotebook(item: string) {
    setTab("workspace");
    setFocus({ item, nonce: Date.now() });
  }

  function setDossier(id: string) {
    setDossierState(id);
    if (id) setSavedDossier(id);
  }

  useEffect(() => {
    if (!searching) return;
    const started = Date.now();
    setElapsed(0);
    const timer = setInterval(
      () => setElapsed(Math.round((Date.now() - started) / 1000)),
      1000,
    );
    return () => clearInterval(timer);
  }, [searching]);

  function clearSearch() {
    controller.current?.abort();
    setQuestion("");
    setSearchDocuments([]);
    setAnalysisDocuments([]);
    setSubmitted("");
    setAnalysis(null);
    setSelection(null);
    setSearching(false);
    setError("");
  }
  function changeDossier(id: string) {
    clearSearch();
    setDossier(id);
  }
  function openPublishedDossier(id: string) {
    setArchived(false);
    changeDossier(id);
    setSearchMode("specific");
    setTab("search");
  }
  function documentPicker(disabled: boolean, explicit = false) {
    const selected = explicit ? analysisDocuments : searchDocuments;
    const update = explicit ? setAnalysisDocuments : setSearchDocuments;
    return (
      <details
        className="search-options"
        open={explicit && !selected.length ? true : undefined}
      >
        <summary>
          {explicit ? t("Pièces à analyser") : t("Limiter à certaines pièces")}{" "}
          <span className="summary-hint">
            {selected.length
              ? `${selected.length} ${t("sélectionnée(s)")}`
              : explicit
                ? t("aucune sélectionnée")
                : t("toutes les pièces")}
          </span>
        </summary>
        <div className="search-document-options">
          {ready.length > 1 && (
            <div className="search-document-bulk">
              <button
                type="button"
                disabled={disabled}
                onClick={() => update(ready.map((d) => d.document_id))}
              >
                {t("Tout sélectionner")}
              </button>
              <button
                type="button"
                disabled={disabled || !selected.length}
                onClick={() => update([])}
              >
                {t("Tout désélectionner")}
              </button>
            </div>
          )}
          {ready.map((d) => (
            <label key={d.document_id}>
              <input
                type="checkbox"
                checked={selected.includes(d.document_id)}
                disabled={disabled || !active || active.archived}
                onChange={(e) => {
                  const checked = e.currentTarget.checked;
                  update((old) =>
                    checked
                      ? [...old, d.document_id]
                      : old.filter((id) => id !== d.document_id),
                  );
                }}
              />
              <span dir="auto">{d.name}</span>
            </label>
          ))}
          {!ready.length && (
            <p className="muted">{t("Aucune pièce prête pour l’instant.")}</p>
          )}
        </div>
      </details>
    );
  }
  async function loadCatalog(selected?: string) {
    const request = ++catalogRequest.current;
    setCatalogLoading(true);
    setCatalogError("");
    try {
      const data = await api.dossiers();
      if (request !== catalogRequest.current) return;
      setDossiers(data);
      const target = data.find(
        (d) =>
          d.dossier_id === (selected ?? (dossier ? undefined : savedDossier)),
      );
      if (target) {
        setArchived(!!target.archived);
        changeDossier(target.dossier_id);
      } else {
        const visible = data.filter((d) => !!d.archived === archived);
        setDossierState((old) => {
          const next = visible.some((d) => d.dossier_id === old)
            ? old
            : (visible[0]?.dossier_id ?? "");
          if (next) setSavedDossier(next);
          return next;
        });
      }
    } catch (e) {
      if (request === catalogRequest.current)
        setCatalogError((e as Error).message);
    } finally {
      if (request === catalogRequest.current) setCatalogLoading(false);
    }
  }
  useEffect(() => {
    void loadCatalog();
    return () => {
      catalogRequest.current++;
      controller.current?.abort();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  async function changed(id?: string) {
    clearSearch();
    await loadCatalog(id);
    if (!id) await reload();
  }
  async function search(e: React.FormEvent) {
    e.preventDefault();
    await runSearch(question.trim());
  }
  /** Relance la dernière question sans ses guillemets, qui rendent un terme obligatoire. */
  function searchWithoutQuotes() {
    const plain = submitted
      .replace(/["“”„‟″‶«»〝〞＂]/g, " ")
      .replace(/\s+/g, " ")
      .trim();
    setQuestion(plain);
    void runSearch(plain);
  }
  async function runSearch(query: string) {
    if (!query || !active || active.archived) return;
    controller.current?.abort();
    const request = new AbortController();
    controller.current = request;
    const quickRun = quick;
    const kind = searchKind;
    setSearching(true);
    setAnalysis(null);
    setRecorded(false);
    setError("");
    setSubmitted(query);
    try {
      const result = await api.search(
        dossier,
        query,
        request.signal,
        searchDocuments.length ? searchDocuments : null,
        candidateCount,
        resultCount,
        diversify,
        !quickRun,
        { mode: kind, prefix: kind === "exact" && prefix },
      );
      if (request.signal.aborted) return;
      setAnalysis(result);
      const names = searchDocuments
        .map((id) => documents.find((d) => d.document_id === id)?.name)
        .filter(Boolean) as string[];
      void workspace
        .record(
          "search",
          query,
          {
            quick: quickRun || result.reranking.status === "skipped",
            coverage: result.assessment?.coverage ?? null,
            document_names: names,
            passages: result.results.map(hitPassage),
            ...(kind !== "semantic" ? { search_mode: kind } : {}),
            ...(isExactSummary(result.exact)
              ? { occurrences: result.exact.total }
              : {}),
          },
          result.results.length,
        )
        .then((entry) => {
          if (!request.signal.aborted) setRecorded(!!entry);
        });
    } catch (e) {
      if (!request.signal.aborted) setError((e as Error).message);
    } finally {
      if (!request.signal.aborted) setSearching(false);
    }
  }
  /** Autre page de passages du mode exact : même terme, mêmes pièces, totaux inchangés. */
  async function exactPage(offset: number) {
    const summary = analysis?.exact;
    if (!analysis || !isExactSummary(summary) || !active) return;
    controller.current?.abort();
    const request = new AbortController();
    controller.current = request;
    setSearching(true);
    setError("");
    try {
      const result = await api.search(
        dossier,
        submitted,
        request.signal,
        analysis.retrieval.document_ids,
        candidateCount,
        summary.limit,
        false,
        true,
        { mode: "exact", offset, prefix: summary.prefix },
      );
      if (request.signal.aborted) return;
      setAnalysis(result);
    } catch (e) {
      if (!request.signal.aborted) setError((e as Error).message);
    } finally {
      if (!request.signal.aborted) setSearching(false);
    }
  }
  function cancelSearch() {
    controller.current?.abort();
    setSearching(false);
    notify("Recherche annulée");
  }
  async function retryDocument(document: string) {
    try {
      await api.retryDocument(dossier, document);
      await reload();
    } catch (e) {
      setError((e as Error).message);
    }
  }
  function open(hit: Hit) {
    setSelection({
      dossier_id: hit.dossier_id,
      document_id: hit.document_id,
      name: hit.name,
      page: hit.page ?? hit.page_start ?? 1,
      has_original_pdf: hit.has_original_pdf,
      text: hit.text,
      content_kind: hit.content_kind,
    });
  }
  async function pinHit(hit: Hit) {
    setError("");
    try {
      await notebook.pin({
        document_id: hit.document_id,
        document_name: hit.name,
        text: hit.text,
        origin: "search",
        page: hit.page_start,
        content_kind: hit.content_kind,
        has_original_pdf: hit.has_original_pdf,
        question: submitted,
      });
    } catch (e) {
      setError((e as Error).message);
    }
  }
  async function unpinHit(hit: Hit) {
    const item = workspace.find(hit.document_id, hit.text);
    if (!item) return;
    setError("");
    try {
      await workspace.removeItem(item.item_id);
      notify("Passage retiré du carnet");
    } catch (e) {
      setError((e as Error).message);
    }
  }
  function replayEntry(entry: HistoryEntry) {
    if (entry.kind === "search") {
      setQuestion(entry.question);
      setSearchKind(entry.details.search_mode ?? "semantic");
      setAnalysis(null);
      setSubmitted("");
      setSearchMode("specific");
      setTab("search");
      requestAnimationFrame(() => questionField.current?.focus());
    } else {
      if (entry.kind === "analysis") {
        setSearchMode("document");
        setTab("search");
      } else setTab("general");
      setReplay({
        kind: entry.kind,
        question: entry.question,
        nonce: Date.now(),
      });
    }
  }

  const selectionDossier = selection?.local
    ? ""
    : selection?.dossier_id || dossier;
  const canPinSelection =
    !!selection &&
    !selection.local &&
    selectionDossier === dossier &&
    !!active &&
    !active.archived;
  const tabInfo: Record<Tab, { label: string; icon: typeof Search }> = {
    general: { label: "Vue d’ensemble", icon: BookOpen },
    search: { label: "Rechercher", icon: Search },
    workspace: { label: "Carnet", icon: NotebookPen },
    ocr: { label: "Numériser un scan", icon: ScanText },
  };
  const description = {
    general:
      "Lisez les résumés du dossier et sa chronologie, puis posez une question d’ensemble.",
    search:
      searchMode === "specific"
        ? "Posez une question en langage courant : Sillage retrouve les passages des pièces qui y répondent le mieux."
        : "Faites relever, pièce par pièce, tout ce qui correspond à votre demande, avec la citation exacte.",
    workspace: "",
    ocr: "Transformez un document scanné en texte, relisez-le, puis ajoutez-le à un dossier.",
  }[tab];
  const pinnedCount = workspace.data?.items.length ?? 0;

  const emptyDossier = (
    <div className="empty-state empty-state-wide">
      <Folder size={28} aria-hidden="true" />
      <h3>{t("Aucun dossier ouvert")}</h3>
      <p>
        {t(
          "Choisissez un dossier dans la colonne de gauche, ou créez-en un pour y ranger les pièces d’une affaire.",
        )}
      </p>
      <Button type="button" onClick={() => setManagement({ kind: "create" })}>
        <Plus size={16} aria-hidden="true" />
        {t("Créer un dossier")}
      </Button>
    </div>
  );

  return (
    <div className={`desk ${selection ? "" : "desk-no-source"}`}>
      <aside className="work-sidebar" aria-label={t("Dossiers et documents")}>
        <div className="desk-brand">
          <span className="desk-brand-name">Sillage</span>
          <span className="desk-brand-tagline">
            {t("Carnet d’enquête documentaire")}
          </span>
        </div>
        <ServiceStatus health={services} />
        <div className="folder-heading">
          <h2>{t(archived ? "Dossiers archivés" : "Dossiers")}</h2>
          <Button
            variant="ghost"
            size="icon"
            aria-label={t("Nouveau dossier")}
            title={t("Nouveau dossier")}
            onClick={() => setManagement({ kind: "create" })}
          >
            <Plus size={17} aria-hidden="true" />
          </Button>
        </div>
        {catalogLoading && (
          <p className="muted" role="status">
            {t("Chargement…")}
          </p>
        )}
        {catalogError && (
          <div className="error-message" role="alert">
            {t(catalogError)}
            <Button variant="outline" onClick={() => void loadCatalog()}>
              {t("Réessayer")}
            </Button>
          </div>
        )}
        <nav className="folder-list" aria-label={t("Dossiers")}>
          {dossiers
            .filter((d) => !!d.archived === archived)
            .map((d) => (
              <div
                className={`folder-row ${dossier === d.dossier_id ? "active" : ""}`}
                key={d.dossier_id}
              >
                <button
                  onClick={() => changeDossier(d.dossier_id)}
                  aria-current={dossier === d.dossier_id ? "true" : undefined}
                >
                  {d.archived ? (
                    <FolderArchive size={17} aria-hidden="true" />
                  ) : (
                    <Folder size={17} aria-hidden="true" />
                  )}
                  <span dir="auto">{d.title}</span>
                </button>
                <Button
                  variant="ghost"
                  size="icon"
                  aria-label={`${t("Gérer le dossier")} : ${d.title}`}
                  title={t("Gérer le dossier")}
                  onClick={() => setManagement({ kind: "dossier", dossier: d })}
                >
                  <Settings2 size={16} aria-hidden="true" />
                </Button>
              </div>
            ))}
          {!catalogLoading &&
            !dossiers.some((d) => !!d.archived === archived) && (
              <p className="muted">
                {t(archived ? "Aucun dossier archivé" : "Aucun dossier")}
              </p>
            )}
        </nav>
        <button
          type="button"
          className="archive-toggle"
          disabled={catalogLoading}
          onClick={() => {
            const showArchived = !archived;
            setArchived(showArchived);
            changeDossier(
              dossiers.find((d) => !!d.archived === showArchived)?.dossier_id ??
                "",
            );
          }}
        >
          {t(
            archived
              ? "Revenir aux dossiers en cours"
              : "Voir les dossiers archivés",
          )}
        </button>
        {active && (
          <DocumentList
            key={dossier}
            documents={documents}
            documentsLoading={documentsLoading}
            documentError={documentError}
            archived={!!active.archived}
            selectedDocument={selection?.document_id}
            onImport={() => setImporting(true)}
            onOpen={setSelection}
            onMove={(document) => setManagement({ kind: "move", document })}
            onDelete={(doc) =>
              setDeleting({
                dossier,
                document: doc.document_id,
                name: doc.name,
              })
            }
            retryDocument={retryDocument}
          />
        )}
        <div className="desk-utilities">
          <LanguageSelector />
          <HelpDialog />
        </div>
      </aside>
      <main className="desk-search">
        <header className="desk-heading">
          <div>
            <h1 dir="auto">
              {tab === "ocr"
                ? t("Numériser un scan")
                : active?.title || t("Aucun dossier ouvert")}
            </h1>
            {tab !== "ocr" && active && (
              <p className="desk-heading-meta">
                {active.archived && (
                  <span className="archived-badge">{t("Archivé")}</span>
                )}
                {ready.length} {t("pièce(s) prête(s)")}
                {pending.length > 0 && (
                  <>
                    {" "}
                    · {pending.length} {t("en préparation")}
                  </>
                )}
                {" · "}
                {pinnedCount} {t("passage(s) dans le carnet")}
              </p>
            )}
          </div>
        </header>
        <nav className="main-tabs" aria-label={t("Outils")}>
          {tabs.map((id) => {
            const { label, icon: Icon } = tabInfo[id];
            return (
              <button
                key={id}
                type="button"
                className="main-tab"
                aria-current={tab === id ? "page" : undefined}
                onClick={() => setTab(id)}
              >
                <Icon size={17} aria-hidden="true" />
                {t(label)}
                {id === "workspace" && pinnedCount > 0 && (
                  <span className="tab-count">{pinnedCount}</span>
                )}
              </button>
            );
          })}
        </nav>
        {description ? <p className="tab-description">{t(description)}</p> : <div className="tab-description-gap" />}
        <div hidden={tab !== "ocr"}>
          {ocrDocuments.error ? (
            <p role="alert">
              {t(
                "L’espace OCR n’est pas encore disponible sur le serveur. Rechargez l’interface après son redémarrage.",
              )}
            </p>
          ) : (
            <OCRPanel
              dossier={ocrWorkspace}
              dossiers={dossiers}
              documents={ocrDocuments.documents}
              reload={ocrDocuments.reload}
              onPublished={openPublishedDossier}
              onOpen={(s) => setSelection({ ...s, dossier_id: ocrWorkspace })}
            />
          )}
          {active && documents.some((d) => d.ocr) && (
            <details className="ocr-history">
              <summary>{t("Anciennes transcriptions de ce dossier")}</summary>
              <OCRPanel
                key={dossier}
                uploadAllowed={false}
                dossier={dossier}
                dossiers={dossiers}
                documents={documents}
                reload={reload}
                onPublished={openPublishedDossier}
                onOpen={setSelection}
              />
            </details>
          )}
        </div>
        {(tab === "general" || tab === "workspace") &&
          !active &&
          !catalogLoading &&
          emptyDossier}
        {tab === "workspace" && active && (
          <WorkspacePanel
            key={dossier}
            dossier={dossier}
            documentLanguage={active.document_language}
            workspace={notebook}
            readOnly={!!active.archived}
            focus={focus}
            onOpen={setSelection}
            onReplay={replayEntry}
            onSearch={() => {
              setSearchMode("specific");
              setTab("search");
            }}
            onSearchName={(name) => {
              setQuestion(name);
              setSearchMode("specific");
              setTab("search");
            }}
            onChronology={() => setTab("general")}
            profileRequest={profileRequest}
            onProfileShown={() => setProfileRequest(null)}
          />
        )}
        {tab === "general" && active && (
          <GeneralPanel
            key={dossier}
            dossier={dossier}
            documentLanguage={active.document_language}
            onOpen={setSelection}
            workspace={active.archived ? undefined : notebook}
            replay={replay?.kind === "general" ? replay : null}
            onShowNotebook={() => setTab("workspace")}
            onProfile={(target) => {
              setProfileRequest({ target, nonce: Date.now() });
              setTab("workspace");
            }}
            onSearch={(q) => {
              setQuestion(q);
              setSearchMode("specific");
              setTab("search");
            }}
          />
        )}
        {tab === "search" && (
          <nav className="mode-switch" aria-label={t("Modes de recherche")}>
            <button
              type="button"
              aria-pressed={searchMode === "specific"}
              onClick={() => setSearchMode("specific")}
            >
              {t("Retrouver un passage")}
            </button>
            <button
              type="button"
              aria-pressed={searchMode === "document"}
              onClick={() => setSearchMode("document")}
            >
              {t("Analyser des pièces une à une")}
            </button>
          </nav>
        )}
        <div hidden={tab !== "search" || searchMode !== "document"}>
          {!active && !catalogLoading ? (
            emptyDossier
          ) : (
            <DocumentAnalysisPanel
              workspace={active?.archived ? undefined : notebook}
              replay={replay?.kind === "analysis" ? replay : null}
              picker={(disabled) =>
                tab === "search" && searchMode === "document" && active
                  ? documentPicker(disabled, true)
                  : null
              }
              onOpen={setSelection}
              pieces={
                active && !active.archived
                  ? documents
                      .filter(
                        (doc) =>
                          doc.dossier_id === dossier &&
                          doc.status === "done" &&
                          analysisDocuments.includes(doc.document_id),
                      )
                      .map((doc) => ({
                        name: doc.name,
                        input: { dossier, document: doc.document_id },
                      }))
                  : []
              }
            />
          )}
        </div>
        <div hidden={tab !== "search" || searchMode !== "specific"}>
          {active?.archived ? (
            <div className="empty-state empty-state-wide">
              <FolderArchive size={28} aria-hidden="true" />
              <h3>{t("Dossier archivé")}</h3>
              <p>
                {t(
                  "Restaurez ce dossier pour ajouter des documents ou lancer une recherche.",
                )}
              </p>
              <Button
                type="button"
                variant="outline"
                onClick={() =>
                  setManagement({ kind: "dossier", dossier: active })
                }
              >
                {t("Gérer le dossier")}
              </Button>
            </div>
          ) : !active ? (
            !catalogLoading && emptyDossier
          ) : !documents.length && !documentsLoading ? (
            <div className="empty-state empty-state-wide">
              <h3>{t("Pour commencer")}</h3>
              <ol className="steps">
                <li>
                  <strong>{t("Ajoutez les pièces de l’affaire.")}</strong>{" "}
                  {t(
                    "PDF ou fichiers texte. Pour un document scanné, passez par « Numériser un scan ».",
                  )}
                </li>
                <li>
                  <strong>{t("Posez vos questions.")}</strong>{" "}
                  {t(
                    "Sillage retrouve les passages utiles et vous montre la page d’origine.",
                  )}
                </li>
                <li>
                  <strong>{t("Gardez l’essentiel.")}</strong>{" "}
                  {t(
                    "Épinglez les passages importants dans le carnet et annotez-les.",
                  )}
                </li>
              </ol>
              <Button type="button" onClick={() => setImporting(true)}>
                <Plus size={16} aria-hidden="true" />
                {t("Ajouter des pièces")}
              </Button>
            </div>
          ) : (
            <>
              {analysisDown && !quick && !exactKind && (
                <div className="notice notice-warning" role="status">
                  <AlertTriangle size={18} aria-hidden="true" />
                  <p>
                    {t(
                      "L’analyse automatique est injoignable : une recherche complète risque d’échouer ou d’être très longue.",
                    )}
                  </p>
                  <Button
                    type="button"
                    variant="outline"
                    onClick={() => setQuick(true)}
                  >
                    <Zap size={15} aria-hidden="true" />
                    {t("Passer en recherche rapide")}
                  </Button>
                </div>
              )}
              <form
                onSubmit={(e) => void search(e)}
                className="desk-search-form"
              >
                <SearchKindPicker
                  value={searchKind}
                  onChange={setSearchKind}
                  disabled={searching}
                />
                <label htmlFor="question">
                  {exactKind ? t("Mot ou expression") : t("Votre question")}
                </label>
                <textarea
                  ref={questionField}
                  id="question"
                  dir="auto"
                  rows={3}
                  maxLength={2000}
                  value={question}
                  onChange={(e) => setQuestion(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
                      e.preventDefault();
                      e.currentTarget.form?.requestSubmit();
                    }
                  }}
                  placeholder={
                    exactKind
                      ? t("Par exemple : Anwar Raslan")
                      : searchKind === "semantic_exact"
                        ? t("Par exemple : que dit-il sur la torture « Raslan » ?")
                        : t(
                            "Par exemple : Qui a vu la personne pour la dernière fois, et où ?",
                          )
                  }
                />
                {exactKind && (
                  <label className="quick-toggle">
                    <input
                      type="checkbox"
                      checked={prefix}
                      disabled={searching}
                      onChange={(e) => setPrefix(e.target.checked)}
                    />
                    <span>
                      <strong>{t("Début de mot")}</strong>
                      <small>
                        {t(
                          "Trouve aussi les mots qui commencent par ce terme : tortur trouve torture et tortured.",
                        )}
                      </small>
                    </span>
                  </label>
                )}
                {!exactKind && (
                <label className="quick-toggle">
                  <input
                    type="checkbox"
                    checked={quick}
                    disabled={searching}
                    onChange={(e) => setQuick(e.target.checked)}
                  />
                  <span>
                    <strong>
                      <Zap size={14} aria-hidden="true" />
                      {t("Recherche rapide")}
                    </strong>
                    <small>
                      {t(
                        "Quelques secondes, sans avis de l’analyse automatique sur la pertinence des passages.",
                      )}
                    </small>
                  </span>
                </label>
                )}
                {documentPicker(searching)}
                <details className="search-options">
                  <summary>
                    <SlidersHorizontal size={14} aria-hidden="true" />
                    {t("Réglages avancés")}{" "}
                    <span className="summary-hint">
                      {exactKind
                        ? `${resultCount} ${t("par page")}`
                        : `${candidateCount} ${t("examinés")}, ${resultCount} ${t("affichés")}`}
                    </span>
                  </summary>
                  <div className="search-advanced">
                    <div className="search-sliders">
                      {!exactKind && (
                      <div>
                        <label htmlFor="candidate-count">
                          {t("Passages examinés")}{" "}
                          <output htmlFor="candidate-count">
                            {candidateCount}
                          </output>
                        </label>
                        <input
                          id="candidate-count"
                          type="range"
                          min={1}
                          max={100}
                          step={1}
                          value={candidateCount}
                          disabled={searching}
                          onChange={(e) =>
                            setCandidateCount(Number(e.target.value))
                          }
                        />
                        <small>
                          {t(
                            "Plus il y en a, plus la recherche est complète, mais longue.",
                          )}
                        </small>
                      </div>
                      )}
                      <div>
                        <label htmlFor="result-count">
                          {exactKind
                            ? t("Passages par page")
                            : t("Passages affichés")}{" "}
                          <output htmlFor="result-count">{resultCount}</output>
                        </label>
                        <input
                          id="result-count"
                          type="range"
                          min={1}
                          max={100}
                          step={1}
                          value={resultCount}
                          disabled={searching}
                          onChange={(e) =>
                            setResultCount(Number(e.target.value))
                          }
                        />
                        <small>
                          {t("Nombre de passages présentés à la fin.")}
                        </small>
                      </div>
                    </div>
                    {!exactKind && (
                    <label className="search-diversity">
                      <input
                        id="diversify-documents"
                        type="checkbox"
                        checked={diversify}
                        disabled={searching}
                        onChange={(e) => setDiversify(e.target.checked)}
                      />
                      {t("Varier les pièces dans les résultats")}
                    </label>
                    )}
                  </div>
                </details>
                <div className="search-submit">
                  <Button
                    type="submit"
                    disabled={!question.trim() || searching}
                  >
                    {searching ? (
                      <LoaderCircle
                        size={17}
                        className="spin"
                        aria-hidden="true"
                      />
                    ) : (
                      <Search size={17} aria-hidden="true" />
                    )}
                    {searching
                      ? `${t("Recherche en cours…")} ${elapsed} s`
                      : t("Rechercher")}
                  </Button>
                  {searching && (
                    <Button
                      type="button"
                      variant="outline"
                      onClick={cancelSearch}
                    >
                      <X size={15} aria-hidden="true" />
                      {t("Annuler")}
                    </Button>
                  )}
                  {!searching && (
                    <small className="shortcut-hint">
                      {t("Ctrl + Entrée pour lancer")}
                    </small>
                  )}
                </div>
                {searching && !quick && !exactKind && elapsed >= 40 && (
                  <p className="notice" role="status">
                    {t(
                      "L’analyse automatique lit chaque passage examiné ; cela peut prendre plusieurs minutes. Vous pouvez annuler et relancer en recherche rapide.",
                    )}
                  </p>
                )}
              </form>
              {error && (
                <div className="error-message" role="alert">
                  {t(error)}
                  <Button variant="ghost" onClick={() => setError("")}>
                    {t("Fermer")}
                  </Button>
                </div>
              )}
              {pending.length > 0 && (
                <p className="processing-note" role="status">
                  <LoaderCircle className="spin" size={15} aria-hidden="true" />
                  {pending.length}{" "}
                  {t(
                    "pièce(s) en préparation : elles seront consultables à la fin.",
                  )}
                </p>
              )}
              {!analysis && !searching && !guideSeen && (
                <aside className="guide-card">
                  <ol className="steps">
                    <li>
                      <strong>{t("Posez une question")}</strong>{" "}
                      {t("comme vous la poseriez à un collègue.")}
                    </li>
                    <li>
                      <strong>{t("Vérifiez dans la pièce")}</strong>{" "}
                      {t(
                        "avec « Voir dans le document » : la page d’origine s’ouvre à droite.",
                      )}
                    </li>
                    <li>
                      <strong>{t("Épinglez ce qui compte")}</strong>{" "}
                      {t(
                        "pour le retrouver dans le carnet, avec votre annotation.",
                      )}
                    </li>
                  </ol>
                  <p className="muted">
                    {t(
                      "Chaque recherche est aussi notée dans le journal du carnet.",
                    )}
                  </p>
                  <Button
                    type="button"
                    variant="ghost"
                    onClick={() => setGuideSeen(true)}
                  >
                    {t("J’ai compris")}
                  </Button>
                </aside>
              )}
              {analysis && (
                <section
                  aria-label={t("Résultats de recherche")}
                  className="desk-results"
                >
                  <header className="results-heading">
                    <q className="submitted" dir="auto">
                      {submitted}
                    </q>
                    {recorded && (
                      <small>{t("Notée dans le journal du carnet")}</small>
                    )}
                  </header>
                  {analysis.reranking.status === "skipped" &&
                    analysis.retrieval.mode !== "exact" && (
                    <p className="notice">
                      {t(
                        "Recherche rapide : les passages sont classés par proximité de sens, sans avis de l’analyse automatique. Lisez-les avec attention.",
                      )}
                    </p>
                  )}
                  {isExactSummary(analysis.exact) && (
                    <ExactTotals summary={analysis.exact} />
                  )}
                  {analysis.exact && !isExactSummary(analysis.exact) && (
                    <FusionNote summary={analysis.exact} />
                  )}
                  <SearchAssessment analysis={analysis} onOpen={open} />
                  {analysis.results.map((hit, index) => (
                    <ExcerptTranslations
                      key={hit.passage_id}
                      dossier={dossier}
                      documentLanguage={active?.document_language}
                      text={
                        hit.content_kind === "image_description"
                          ? ""
                          : hit.title
                      }
                      translateLabel={t("Traduire le titre")}
                    >
                      {(translatedTitle, titleControls) => (
                        <article
                          className={`desk-result ${selection?.text === hit.text ? "selected" : ""}`}
                          data-pinned={
                            !!workspace.find(hit.document_id, hit.text)
                          }
                        >
                          <div className="result-source">
                            <span className="result-rank">{index + 1}</span>
                            <span dir="auto">{hit.name}</span>
                            {hit.page_start && (
                              <small>
                                {t("Page")} {hit.page_start}
                                {hit.page_end !== hit.page_start
                                  ? `–${hit.page_end}`
                                  : ""}
                              </small>
                            )}
                            {hit.relevance && (
                              <span
                                className={`relevance relevance-${hit.relevance}`}
                              >
                                {t(relevanceLabel[hit.relevance])}
                              </span>
                            )}
                          </div>
                          {hit.content_kind === "image_description" ? (
                            <h2>{t("Description d’image")}</h2>
                          ) : (
                            <ExcerptText
                              as="h2"
                              original={hit.title}
                              translation={translatedTitle}
                            />
                          )}
                          <TranslatableExcerpt
                            className="passage-text"
                            dossier={dossier}
                            documentLanguage={active?.document_language}
                            text={hit.text}
                            highlights={relativeMatches(hit)}
                          />
                          <div className="result-actions">
                            <Button variant="outline" onClick={() => open(hit)}>
                              {t("Voir dans le document")}
                              <ArrowRight
                                size={15}
                                aria-hidden="true"
                                className="flip-rtl"
                              />
                            </Button>
                            <PinButton
                              pinned={workspace.find(hit.document_id, hit.text)}
                              disabled={!!active?.archived}
                              onPin={() => void pinHit(hit)}
                              onUnpin={() => void unpinHit(hit)}
                            />
                          </div>
                          {(hit.relevance_reason || titleControls) && (
                            <details>
                              <summary>{t("Pourquoi ce passage ?")}</summary>
                              {titleControls}
                              {hit.relevance_reason && (
                                <TranslatableExcerpt
                                  dossier={dossier}
                                  documentLanguage={active?.document_language}
                                  text={hit.relevance_reason}
                                  translateLabel={t(
                                    "Traduire la justification",
                                  )}
                                />
                              )}
                              {hit.score != null && (
                              <p className="muted">
                                {t("Proximité de sens (indicateur technique)")}{" "}
                                : {hit.score.toFixed(2)}
                              </p>
                              )}
                            </details>
                          )}
                        </article>
                      )}
                    </ExcerptTranslations>
                  ))}
                  {isExactSummary(analysis.exact) && (
                    <ExactPager
                      summary={analysis.exact}
                      shown={analysis.results.length}
                      disabled={searching}
                      onPage={(offset) => void exactPage(offset)}
                    />
                  )}
                  {!analysis.results.length && (
                    <div className="empty-state">
                      <h3>{t("Aucun passage retrouvé")}</h3>
                      <p>
                        {analysis.retrieval.mode === "exact"
                          ? t(
                              "Ce terme n’apparaît dans aucune pièce prête. Vérifiez son orthographe, ou essayez la recherche par le sens pour ses variantes.",
                            )
                          : requiredMissing
                            ? t(
                                "Aucun passage ne contient le terme placé entre guillemets. Les guillemets le rendent obligatoire : retirez-les pour chercher par le sens, surtout si la question n’est pas écrite dans la langue des pièces.",
                              )
                            : t(
                                "Essayez une autre formulation, des mots plus simples, ou vérifiez que les pièces sont prêtes pour la recherche.",
                              )}
                      </p>
                      {requiredMissing && (
                        <Button
                          type="button"
                          variant="outline"
                          disabled={searching}
                          onClick={searchWithoutQuotes}
                        >
                          {t("Relancer sans les guillemets")}
                        </Button>
                      )}
                    </div>
                  )}
                </section>
              )}
            </>
          )}
        </div>
      </main>
      <SourceViewer
        dossier={selectionDossier}
        documentLanguage={
          selection?.local
            ? undefined
            : dossiers.find((item) => item.dossier_id === selectionDossier)
                ?.document_language
        }
        selection={selection}
        onClose={() => setSelection(null)}
        pinning={
          canPinSelection
            ? {
                isPinned: (text) =>
                  !!selection && !!workspace.find(selection.document_id, text),
                pin: (values) =>
                  notebook
                    .pin({ ...values, origin: "reader" })
                    .then(() => undefined),
              }
            : undefined
        }
      />
      {importing && active && (
        <ImportDialog
          dossier={dossier}
          title={active.title}
          onClose={() => setImporting(false)}
          onImported={reload}
          onScan={() => {
            setImporting(false);
            setTab("ocr");
          }}
        />
      )}
      {management && (
        <ManageDialog
          key={management.kind}
          action={management}
          dossier={dossier}
          dossiers={dossiers}
          onDelete={() => {
            if (management.kind === "dossier") {
              setDeleting({
                dossier: management.dossier.dossier_id,
                name: management.dossier.title,
              });
              setManagement(null);
            }
          }}
          onClose={() => setManagement(null)}
          onDone={changed}
        />
      )}
      {deleting && (
        <DeleteDialog
          target={deleting}
          onClose={() => setDeleting(null)}
          onDone={async () => {
            clearSearch();
            if (!deleting.document) {
              setDossierState("");
              setSavedDossier("");
              await loadCatalog();
            } else await reload();
          }}
        />
      )}
    </div>
  );
}
