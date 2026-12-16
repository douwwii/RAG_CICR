import { DeleteDialog } from "./components/DeleteDialog";
import type { DeleteTarget } from "./components/DeleteDialog";
import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  BookOpen,
  BookOpenCheck,
  FilePlus2,
  Files,
  Folder,
  FolderArchive,
  LoaderCircle,
  NotebookPen,
  Plus,
  FolderUp,
  Search,
  SlidersHorizontal,
  Square,
  X,
  Zap,
} from "lucide-react";
import { useLanguage } from "./i18n";
import { api } from "./api/client";
import { useDocuments } from "./hooks/useDocuments";
import { usePersistentState } from "./hooks/usePersistentState";
import { useServices } from "./hooks/useServices";
import { Button } from "./components/ui/button";
import { ImagesTab } from "./components/pieces/ImagesTab";
import { AudioTab } from "./components/pieces/AudioTab";
import { PagesTab } from "./components/pieces/PagesTab";
import {
  LinksTab,
  hasLinks,
  pieceLinks,
  useImportReports,
} from "./components/pieces/LinksTab";
import { PieceSheet } from "./components/pieces/PieceSheet";
import { PiecesView } from "./components/pieces/PiecesView";
import { SummaryTab } from "./components/pieces/SummaryTab";
import { usePieceRoute } from "./components/pieces/usePieceRoute";
import { ImportDialog } from "./components/ImportDialog";
import { FolderImportDialog } from "./components/FolderImportDialog";
import { SurveyResults } from "./components/SurveyResults";
import { useDocumentSurvey } from "./hooks/useDocumentSurvey";
import { GeneralPanel } from "./components/GeneralPanel";
import { SourceViewer } from "./components/SourceViewer";
import {
  SearchKindPicker,
  isExactSummary,
  isSearchTool,
  searchKinds,
  type SearchTool,
} from "./components/ExactSearch";
import {
  SearchProgress,
  SearchResults,
} from "./components/search/SearchResults";
import { TopBar, type NavItem, type Theme } from "./components/shell/TopBar";
import { DossierPalette } from "./components/shell/DossierPalette";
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

type Tab = "search" | "general" | "workspace" | "pieces";
const tabs: Tab[] = ["general", "search", "workspace", "pieces"];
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
  const [tab, setTab] = usePersistentState<Tab>("sillage-tab", "search", (v) =>
    tabs.includes(v as Tab),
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
  const [searchTool, setSearchTool] = usePersistentState<SearchTool>(
    "sillage-search-kind",
    "semantic",
    isSearchTool,
  );
  const survey = searchTool === "survey";
  /** Type de recherche de passages ; le relevé n’en est pas un et garde le sens par défaut. */
  const searchKind: SearchKind =
    searchTool === "survey" ? "semantic" : searchTool;
  const [prefix, setPrefix] = useState(false);
  const exactKind = searchKind === "exact" && !survey;
  const [candidateCount, setCandidateCount] = useState(50);
  const [resultCount, setResultCount] = useState(5);
  const [searchDocuments, setSearchDocuments] = useState<string[]>([]);
  /** Sous-dossier où limiter la recherche (avec ses descendants) ; vide : tout le dossier. */
  const [searchFolder, setSearchFolder] = useState("");
  const [submitted, setSubmitted] = useState("");
  const [analysis, setAnalysis] = useState<SearchResponse | null>(null);
  const [recorded, setRecorded] = useState(false);
  const [searching, setSearching] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [selection, setSelection] = useState<Selection | null>(null);
  const [importing, setImporting] = useState(false);
  const [folderImporting, setFolderImporting] = useState(false);
  // Pièce ouverte dans l’onglet Pièces (dans l’adresse : ?piece=…&vue=…&page=…).
  const pieceRoute = usePieceRoute();
  const [management, setManagement] = useState<ManagementAction | null>(null);
  const [archived, setArchived] = useState(false);
  const [catalogError, setCatalogError] = useState("");
  const [focus, setFocus] = useState<{ item: string; nonce: number } | null>(
    null,
  );
  const [replay, setReplay] = useState<Replay>(null);
  const [profileRequest, setProfileRequest] = useState<ProfileRequest>(null);
  const catalogRequest = useRef(0);
  const controller = useRef<AbortController | null>(null);
  const questionField = useRef<HTMLTextAreaElement>(null);
  const [theme, setTheme] = usePersistentState<Theme>(
    "sillage-theme",
    "night",
    (v) => v === "night" || v === "day",
  );
  const [paletteOpen, setPaletteOpen] = useState(false);
  const askOptions = useRef<HTMLDivElement>(null);

  // Lien direct vers une pièce : l’onglet Pièces s’ouvre sur sa fiche.
  useEffect(() => {
    if (pieceRoute.piece) setTab("pieces");
    // Au chargement seulement : ensuite, l’onglet suit les choix de l’enquêteur.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    document
      .querySelector('meta[name="theme-color"]')
      ?.setAttribute("content", theme === "night" ? "#0f1b2a" : "#eef2f6");
  }, [theme]);

  // Changer d’outil ramène en haut de la vue et y place le focus (lecteurs d’écran).
  const firstTab = useRef(true);
  useEffect(() => {
    if (firstTab.current) {
      firstTab.current = false;
      return;
    }
    window.scrollTo({ top: 0 });
    document.getElementById("main")?.focus({ preventScroll: true });
  }, [tab]);

  // Ctrl K (ou ⌘ K) ouvre la palette des dossiers depuis n’importe quel écran.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setPaletteOpen(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // Les panneaux « Pièces » et « Réglages » du formulaire se ferment au clic extérieur ou sur Échap.
  useEffect(() => {
    const close = (keep?: Node | null) =>
      askOptions.current
        ?.querySelectorAll<HTMLDetailsElement>("details[open]")
        .forEach((details) => {
          if (!keep || !details.contains(keep)) details.open = false;
        });
    const onPointer = (event: PointerEvent) => close(event.target as Node);
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      const open =
        askOptions.current?.querySelector<HTMLDetailsElement>("details[open]");
      if (!open) return;
      close();
      open.querySelector("summary")?.focus();
    };
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, []);
  const {
    documents,
    error: documentError,
    loading: documentsLoading,
    reload,
  } = useDocuments(dossier);
  const importReports = useImportReports(dossier, documents.length);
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
  // Sous-dossiers qui contiennent des pièces prêtes, parents compris.
  const searchFolders = [
    ...new Set(
      ready.flatMap((d) => {
        const parts = (d.folder ?? "").split("/").filter(Boolean);
        return parts.map((_, i) => parts.slice(0, i + 1).join("/"));
      }),
    ),
  ].sort((a, b) => a.localeCompare(b));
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

  const surveyRun = useDocumentSurvey(active?.archived ? undefined : notebook);
  const surveyPieces = documents
    .filter(
      (doc) =>
        doc.dossier_id === dossier &&
        doc.status === "done" &&
        searchDocuments.includes(doc.document_id),
    )
    .map((doc) => ({
      name: doc.name,
      input: { dossier, document: doc.document_id },
    }));
  const surveyEmpty = !surveyPieces.length && !surveyRun.files.length;
  const submitButton = useRef<HTMLButtonElement>(null);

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
    setSearchFolder("");
    surveyRun.reset();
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
  function documentPicker(disabled: boolean) {
    const selected = searchDocuments;
    const update = setSearchDocuments;
    return (
      <details className="ask-popover">
        <summary>
          <Files size={15} aria-hidden="true" />
          <span>
            {selected.length
              ? `${selected.length} ${t("sélectionnée(s)")}`
              : survey
                ? t("aucune sélectionnée")
                : searchFolder
                  ? searchFolder
                  : t("Toutes les pièces")}
          </span>
          <span className="sr-only">{t("Limiter à certaines pièces")}</span>
        </summary>
        <div className="search-document-options">
          {!survey && searchFolders.length > 0 && (
            <label className="search-folder">
              <span>{t("Sous-dossier")}</span>
              <select
                value={searchFolder}
                disabled={disabled}
                onChange={(e) => setSearchFolder(e.target.value)}
              >
                <option value="">{t("Tout le dossier")}</option>
                {searchFolders.map((folder) => (
                  <option key={folder} value={folder}>
                    {folder}
                  </option>
                ))}
              </select>
            </label>
          )}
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
    if (!survey) await runSearch(question.trim());
    else if (!surveyEmpty && active && !active.archived)
      await surveyRun.start(question, surveyPieces);
  }
  /** Une recherche lancée d’ailleurs (aperçu, carnet) revient à un type de passages. */
  function leaveSurvey() {
    setSearchTool((old) => (old === "survey" ? "semantic" : old));
  }
  /** Prépare un relevé complet sur les pièces trouvées, sans le lancer : il peut durer plusieurs minutes. */
  function prepareSurvey(documentIds: string[]) {
    setSearchDocuments(documentIds);
    setSearchTool("survey");
    requestAnimationFrame(() => submitButton.current?.focus());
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
        {
          mode: kind,
          prefix: kind === "exact" && prefix,
          folder: searchFolder || undefined,
        },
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
  /** Fiche d’une pièce du dossier actif, à une page précise si elle est connue. */
  function openPiece(documentId: string, page?: number, audio = false) {
    setSelection(null);
    setTab("pieces");
    pieceRoute.open(
      documentId,
      audio ? "audio" : page ? "pages" : "resume",
      audio ? null : (page ?? null),
    );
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
      start: hit.start,
      end: hit.end,
      audio_ms: hit.audio_ms,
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
      setSearchTool(entry.details.search_mode ?? "semantic");
      setAnalysis(null);
      setSubmitted("");
      setTab("search");
      requestAnimationFrame(() => questionField.current?.focus());
    } else if (entry.kind === "analysis") {
      setQuestion(entry.question);
      setSearchTool("survey");
      setTab("search");
      requestAnimationFrame(() => questionField.current?.focus());
    } else {
      setTab("general");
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
  const pinnedCount = workspace.data?.items.length ?? 0;
  const navItems: NavItem<Tab>[] = [
    { id: "general", label: "Vue d’ensemble", short: "Aperçu", icon: BookOpen },
    { id: "search", label: "Rechercher", icon: Search },
    { id: "workspace", label: "Carnet", icon: NotebookPen, count: pinnedCount },
    { id: "pieces", label: "Pièces", icon: Files, count: documents.length },
  ];
  const kindHint =
    searchKinds.find((item) => item.kind === searchTool)?.hint ?? "";

  function selectDossier(target: Dossier) {
    setArchived(!!target.archived);
    if (target.dossier_id !== dossier) changeDossier(target.dossier_id);
    setPaletteOpen(false);
  }

  /** En-tête des vues du dossier : titre, état des pièces et du carnet. */
  function viewHeader(title: string, lead?: string, actions?: React.ReactNode) {
    return (
      <header className="view-header">
        <div className="view-header-text">
          <h1>
            <bdi>{title}</bdi>
          </h1>
          {active && (
            <p className="view-header-meta">
              {active.archived && (
                <span className="archived-badge">{t("Archivé")}</span>
              )}
              {documentsLoading && !documents.length ? (
                <span className="view-header-pending">
                  <LoaderCircle size={13} className="spin" aria-hidden="true" />
                  {t("Chargement des documents…")}
                </span>
              ) : (
                <span>
                  {ready.length} {t("pièce(s) prête(s)")}
                </span>
              )}
              {pending.length > 0 && (
                <span className="view-header-pending">
                  <LoaderCircle size={13} className="spin" aria-hidden="true" />
                  {pending.length} {t("en préparation")}
                </span>
              )}
              <span>
                {pinnedCount} {t("passage(s) dans le carnet")}
              </span>
            </p>
          )}
          {lead && <p className="view-header-lead">{t(lead)}</p>}
        </div>
        {actions && <div className="view-header-actions">{actions}</div>}
      </header>
    );
  }

  const emptyDossier = (
    <div className="empty-state empty-state-wide">
      <Folder size={28} aria-hidden="true" />
      <h3>{t("Aucun dossier ouvert")}</h3>
      <p>
        {t(
          "Ouvrez un dossier avec Ctrl K, ou créez-en un pour y ranger les pièces d’une affaire.",
        )}
      </p>
      <div className="empty-state-actions">
        <Button type="button" onClick={() => setManagement({ kind: "create" })}>
          <Plus size={16} aria-hidden="true" />
          {t("Créer un dossier")}
        </Button>
        {dossiers.length > 0 && (
          <Button
            type="button"
            variant="outline"
            onClick={() => setPaletteOpen(true)}
          >
            <Folder size={16} aria-hidden="true" />
            {t("Ouvrir un dossier")}
          </Button>
        )}
      </div>
    </div>
  );
  const catalogLoadingState = (
    <div className="view-loading" role="status">
      <span className="skeleton" style={{ width: "40%", height: 30 }} />
      <span className="skeleton" style={{ width: "70%", height: 16 }} />
      <span className="skeleton" style={{ width: "100%", height: 120 }} />
      <span className="sr-only">{t("Chargement…")}</span>
    </div>
  );
  const catalogFailure = catalogError && !dossiers.length && (
    <div className="error-message" role="alert">
      {t(catalogError)}
      <Button variant="outline" onClick={() => void loadCatalog()}>
        {t("Réessayer")}
      </Button>
    </div>
  );
  const noDossier = !active
    ? catalogLoading
      ? catalogLoadingState
      : catalogFailure || emptyDossier
    : null;

  return (
    <div className="app" data-reader={selection ? "open" : "closed"}>
      <a className="skip-link" href="#main">
        {t("Aller au contenu")}
      </a>
      <TopBar
        active={active}
        catalogLoading={catalogLoading}
        onOpenDossiers={() => setPaletteOpen(true)}
        items={navItems}
        current={tab}
        onNavigate={setTab}
        services={services}
        theme={theme}
        onTheme={setTheme}
      />
      <div className="stage">
        <main id="main" className="stage-main" tabIndex={-1}>
          {tab === "general" && (
            <div className="view view-general">
              {active
                ? viewHeader(
                    active.title,
                    "Lisez les résumés du dossier et sa chronologie, puis posez une question d’ensemble.",
                  )
                : noDossier}
              {active && (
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
                    leaveSurvey();
                    setTab("search");
                  }}
                />
              )}
            </div>
          )}

          {tab === "workspace" && (
            <div className="view view-workspace">
              {active ? viewHeader(t("Carnet")) : noDossier}
              {active && (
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
                    leaveSurvey();
                    setTab("search");
                  }}
                  onSearchName={(name) => {
                    setQuestion(name);
                    leaveSurvey();
                    setTab("search");
                  }}
                  onChronology={() => setTab("general")}
                  profileRequest={profileRequest}
                  onProfileShown={() => setProfileRequest(null)}
                />
              )}
            </div>
          )}

          {tab === "pieces" && (
            <div className="view view-pieces">
              {active ? (
                <PiecesView
                  key={dossier}
                  dossier={dossier}
                  dossiers={dossiers}
                  documents={documents}
                  reload={reload}
                  documentsLoading={documentsLoading}
                  documentError={documentError}
                  archived={!!active.archived}
                  route={pieceRoute}
                  onImport={() => setImporting(true)}
                  onImportFolder={() => setFolderImporting(true)}
                  onMove={(document) =>
                    setManagement({ kind: "move", document })
                  }
                  onDelete={(doc) =>
                    setDeleting({
                      dossier,
                      document: doc.document_id,
                      name: doc.name,
                    })
                  }
                  retryDocument={retryDocument}
                  renderSheet={(doc, context) => (
                    <PieceSheet
                      document={doc}
                      ordered={context.ordered}
                      actions={context.actions}
                      view={pieceRoute.view}
                      onView={(view) => pieceRoute.show(view)}
                      onNavigate={(next) =>
                        pieceRoute.open(next.document_id, pieceRoute.view)
                      }
                      tabs={{
                        resume: (
                          <SummaryTab
                            dossier={dossier}
                            document={doc}
                            notebook={workspace.data?.items}
                            notebookError={workspace.error}
                            readOnly={!!active.archived}
                            onSearchIn={(piece) => {
                              setSearchDocuments([piece.document_id]);
                              leaveSurvey();
                              setTab("search");
                              requestAnimationFrame(() =>
                                questionField.current?.focus(),
                              );
                            }}
                            onAnalyse={(piece) => {
                              setSearchDocuments([piece.document_id]);
                              setSearchTool("survey");
                              setTab("search");
                            }}
                            onOpenName={(id) => {
                              setProfileRequest({
                                target: { type: "name", id },
                                nonce: Date.now(),
                              });
                              setTab("workspace");
                            }}
                            onOpenSelection={setSelection}
                            onPublished={reload}
                          />
                        ),
                        audio: doc.audio ? (
                          <AudioTab
                            key={doc.document_id}
                            dossier={dossier}
                            document={doc}
                            readOnly={!!active.archived}
                            onPublished={reload}
                          />
                        ) : undefined,
                        pages: !doc.audio ? (
                          <PagesTab
                            dossier={dossier}
                            document={doc}
                            page={pieceRoute.page}
                            readOnly={!!active.archived}
                            onPage={(page) => pieceRoute.show("pages", page)}
                            onChanged={reload}
                          />
                        ) : undefined,
                        images: doc.ocr ? (
                          <ImagesTab
                            dossier={dossier}
                            document={doc}
                            readOnly={!!active.archived}
                            onOpenPage={(page) =>
                              pieceRoute.show("pages", page)
                            }
                          />
                        ) : undefined,
                        liens: (() => {
                          const links = pieceLinks(
                            doc,
                            documents,
                            importReports,
                          );
                          return hasLinks(links) ? (
                            <LinksTab
                              links={links}
                              onOpen={(other) =>
                                pieceRoute.open(other.document_id)
                              }
                            />
                          ) : undefined;
                        })(),
                      }}
                    />
                  )}
                  header={viewHeader(t("Pièces du dossier"))}
                />
              ) : (
                noDossier
              )}
            </div>
          )}

          <div hidden={tab !== "search"} className="view view-search">
            <h1 className="sr-only">{t("Rechercher")}</h1>
            <div>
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
                noDossier
              ) : !documents.length && documentsLoading ? (
                catalogLoadingState
              ) : !documents.length ? (
                <div className="empty-state empty-state-wide">
                  <h3>{t("Pour commencer")}</h3>
                  <ol className="steps">
                    <li>
                      <strong>{t("Ajoutez les pièces de l’affaire.")}</strong>{" "}
                      {t(
                        "Importez un dossier complet ou des fichiers : PDF, Word, tableurs, photos, courriels ou textes. Les scans et les photos sont transcrits automatiquement.",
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
                  <div className="empty-state-actions">
                    <Button
                      type="button"
                      onClick={() => setFolderImporting(true)}
                    >
                      <FolderUp size={16} aria-hidden="true" />
                      {t("Importer un dossier")}
                    </Button>
                    <Button
                      type="button"
                      variant="outline"
                      onClick={() => setImporting(true)}
                    >
                      <Plus size={16} aria-hidden="true" />
                      {t("Ajouter des pièces")}
                    </Button>
                  </div>
                </div>
              ) : (
                <>
                  {analysisDown && !quick && !exactKind && !survey && (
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
                    className="ask"
                    aria-busy={searching || undefined}
                  >
                    <label htmlFor="question" className="sr-only">
                      {exactKind
                        ? t("Mot ou expression")
                        : survey
                          ? t("Que souhaitez-vous relever dans les pièces ?")
                          : t("Votre question")}
                    </label>
                    <textarea
                      ref={questionField}
                      id="question"
                      className="ask-question"
                      dir="auto"
                      rows={2}
                      maxLength={2000}
                      value={question}
                      onChange={(e) => setQuestion(e.target.value)}
                      onKeyDown={(e) => {
                        if (
                          e.key === "Enter" &&
                          (e.ctrlKey || e.metaKey) &&
                          !e.nativeEvent.isComposing
                        ) {
                          e.preventDefault();
                          e.currentTarget.form?.requestSubmit();
                        }
                      }}
                      placeholder={
                        survey
                          ? t(
                              "Par exemple : toutes les mentions d’un véhicule, avec sa description",
                            )
                          : exactKind
                            ? t("Par exemple : Anwar Raslan")
                            : searchKind === "semantic_exact"
                              ? t(
                                  "Par exemple : que dit-il sur la torture « Raslan » ?",
                                )
                              : t(
                                  "Par exemple : Qui a vu la personne pour la dernière fois, et où ?",
                                )
                      }
                    />
                    <div className="ask-options" ref={askOptions}>
                      <SearchKindPicker
                        value={searchTool}
                        onChange={setSearchTool}
                        disabled={searching || surveyRun.running}
                      />
                      <span className="ask-divider" aria-hidden="true" />
                      {survey ? null : exactKind ? (
                        <label className="ask-toggle">
                          <input
                            type="checkbox"
                            checked={prefix}
                            disabled={searching}
                            onChange={(e) => setPrefix(e.target.checked)}
                          />
                          {t("Début de mot")}
                        </label>
                      ) : (
                        <label className="ask-toggle">
                          <input
                            type="checkbox"
                            checked={quick}
                            disabled={searching}
                            onChange={(e) => setQuick(e.target.checked)}
                          />
                          <Zap size={14} aria-hidden="true" />
                          {t("Recherche rapide")}
                        </label>
                      )}
                      {documentPicker(searching || surveyRun.running)}
                      {!survey && (
                        <details className="ask-popover">
                          <summary>
                            <SlidersHorizontal size={15} aria-hidden="true" />
                            <span>
                              {exactKind
                                ? `${resultCount} ${t("par page")}`
                                : `${candidateCount} ${t("examinés")}, ${resultCount} ${t("affichés")}`}
                            </span>
                            <span className="sr-only">
                              {t("Réglages avancés")}
                            </span>
                          </summary>
                          <div className="ask-popover-panel search-advanced">
                            {!exactKind && (
                              <div className="ask-slider">
                                <label htmlFor="candidate-count">
                                  {t("Passages examinés")}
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
                            <div className="ask-slider">
                              <label htmlFor="result-count">
                                {exactKind
                                  ? t("Passages par page")
                                  : t("Passages affichés")}
                                <output htmlFor="result-count">
                                  {resultCount}
                                </output>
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
                            {!exactKind && (
                              <label className="ask-check">
                                <input
                                  id="diversify-documents"
                                  type="checkbox"
                                  checked={diversify}
                                  disabled={searching}
                                  onChange={(e) =>
                                    setDiversify(e.target.checked)
                                  }
                                />
                                {t("Varier les pièces dans les résultats")}
                              </label>
                            )}
                          </div>
                        </details>
                      )}
                    </div>
                    {survey && (
                      <>
                        <div className="analysis-file-picker">
                          <input
                            id="analysis-files"
                            className="sr-only"
                            type="file"
                            multiple
                            accept=".pdf,.txt,.md,text/plain"
                            disabled={surveyRun.running}
                            onChange={(e) => {
                              const selected = Array.from(
                                e.currentTarget.files ?? [],
                              );
                              surveyRun.setFiles((old) => [
                                ...old,
                                ...selected,
                              ]);
                              e.currentTarget.value = "";
                            }}
                          />
                          <label
                            htmlFor="analysis-files"
                            className="button button-outline"
                            aria-disabled={surveyRun.running}
                          >
                            <FilePlus2 size={15} aria-hidden="true" />
                            {t("Ajouter un fichier hors dossier")}
                          </label>
                          <small>
                            {t(
                              "Il sera analysé pour cette question seulement, sans être ajouté au dossier.",
                            )}
                          </small>
                        </div>
                        {surveyRun.files.length > 0 && (
                          <ul className="analysis-files">
                            {surveyRun.files.map((file, index) => (
                              <li key={index}>
                                <bdi>{file.name}</bdi>{" "}
                                <Button
                                  type="button"
                                  variant="ghost"
                                  disabled={surveyRun.running}
                                  onClick={() =>
                                    surveyRun.setFiles((old) =>
                                      old.filter(
                                        (_, position) => position !== index,
                                      ),
                                    )
                                  }
                                >
                                  <X size={14} aria-hidden="true" />
                                  {t("Retirer")}
                                </Button>
                              </li>
                            ))}
                          </ul>
                        )}
                      </>
                    )}
                    <div className="ask-footer">
                      <div className="ask-hint">
                        <p>{t(kindHint)}</p>
                        {survey && surveyEmpty && (
                          <p role="status">
                            {t(
                              "Cochez les pièces à lire en entier ou ajoutez un fichier.",
                            )}
                          </p>
                        )}
                      </div>
                      <div className="ask-submit">
                        {!searching && !surveyRun.running && (
                          <span className="ask-shortcut" aria-hidden="true">
                            <kbd>Ctrl</kbd> <kbd>{t("Entrée")}</kbd>
                          </span>
                        )}
                        {searching && (
                          <Button
                            type="button"
                            variant="ghost"
                            onClick={cancelSearch}
                          >
                            <X size={15} aria-hidden="true" />
                            {t("Annuler")}
                          </Button>
                        )}
                        {survey && surveyRun.running ? (
                          <Button
                            type="button"
                            className="ask-go"
                            onClick={surveyRun.stop}
                          >
                            <Square size={15} aria-hidden="true" />
                            {t("Arrêter le relevé")}
                          </Button>
                        ) : (
                          <Button
                            ref={submitButton}
                            type="submit"
                            className="ask-go"
                            disabled={
                              !question.trim() ||
                              searching ||
                              (survey && surveyEmpty)
                            }
                          >
                            {survey ? (
                              <BookOpenCheck size={17} aria-hidden="true" />
                            ) : searching ? (
                              <LoaderCircle
                                size={17}
                                className="spin"
                                aria-hidden="true"
                              />
                            ) : (
                              <Search size={17} aria-hidden="true" />
                            )}
                            {survey
                              ? t("Lancer le relevé")
                              : searching
                                ? `${t("Recherche en cours…")} ${elapsed} s`
                                : t("Rechercher")}
                          </Button>
                        )}
                      </div>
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
                      <LoaderCircle
                        className="spin"
                        size={15}
                        aria-hidden="true"
                      />
                      {pending.length}{" "}
                      {t(
                        "pièce(s) en préparation : elles seront consultables à la fin.",
                      )}
                    </p>
                  )}
                  {!survey && !analysis && !searching && !guideSeen && (
                    <aside
                      className="guide-card"
                      aria-label={t("Premiers pas")}
                    >
                      <ol className="guide-steps">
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
                      <div className="guide-card-footer">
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
                      </div>
                    </aside>
                  )}
                  {!survey && searching && !analysis && (
                    <SearchProgress quick={quick || exactKind} />
                  )}
                  {survey && (
                    <SurveyResults
                      results={surveyRun.results}
                      submitted={surveyRun.submitted}
                      running={surveyRun.running}
                      stopped={surveyRun.stopped}
                      summary={surveyRun.summary}
                      workspace={active.archived ? undefined : notebook}
                      onOpen={setSelection}
                      onResume={(index) => void surveyRun.resume(index)}
                    />
                  )}
                  {!survey && analysis && (
                    <SearchResults
                      analysis={analysis}
                      submitted={submitted}
                      recorded={recorded}
                      searching={searching}
                      documents={documents}
                      selection={selection}
                      dossier={dossier}
                      documentLanguage={active?.document_language}
                      workspace={workspace}
                      archived={!!active?.archived}
                      requiredMissing={requiredMissing}
                      onOpen={open}
                      onPin={(hit) => void pinHit(hit)}
                      onUnpin={(hit) => void unpinHit(hit)}
                      onExactPage={(offset) => void exactPage(offset)}
                      onRetryWithoutQuotes={searchWithoutQuotes}
                      onSurvey={prepareSurvey}
                    />
                  )}
                </>
              )}
            </div>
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
          marks={
            analysis && selection && tab === "search"
              ? analysis.results
                  .filter((hit) => hit.document_id === selection.document_id)
                  .map((hit) => hit.page ?? hit.page_start)
                  .filter((page): page is number => !!page)
              : undefined
          }
          onClose={() => setSelection(null)}
          onOpenPiece={
            selection && !selection.local && selectionDossier === dossier
              ? openPiece
              : undefined
          }
          pinning={
            canPinSelection
              ? {
                  isPinned: (text) =>
                    !!selection &&
                    !!workspace.find(selection.document_id, text),
                  pin: (values) =>
                    notebook
                      .pin({ ...values, origin: "reader" })
                      .then(() => undefined),
                }
              : undefined
          }
        />
      </div>
      <DossierPalette
        open={paletteOpen}
        dossiers={dossiers}
        current={dossier}
        loading={catalogLoading}
        error={catalogError}
        onRetry={() => void loadCatalog()}
        onClose={() => setPaletteOpen(false)}
        onSelect={selectDossier}
        onManage={(target) => {
          setPaletteOpen(false);
          setManagement({ kind: "dossier", dossier: target });
        }}
        onCreate={() => {
          setPaletteOpen(false);
          setManagement({ kind: "create" });
        }}
      />
      {importing && active && (
        <ImportDialog
          dossier={dossier}
          title={active.title}
          onClose={() => setImporting(false)}
          onImported={reload}
          onFolder={() => {
            setImporting(false);
            setFolderImporting(true);
          }}
        />
      )}
      {folderImporting && active && (
        <FolderImportDialog
          dossier={dossier}
          title={active.title}
          onClose={() => setFolderImporting(false)}
          onImported={reload}
          onDossierCreated={async (id) => {
            await loadCatalog(id);
            setTab("pieces");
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
