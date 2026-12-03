import { OCRPanel } from "./components/OCRPanel";
import { DeleteDialog } from "./components/DeleteDialog";
import type { DeleteTarget } from "./components/DeleteDialog";
import { useEffect, useRef, useState } from "react";
import {
  Folder,
  Plus,
  Search,
  LoaderCircle,
  Settings2,
  ArrowRight,
} from "lucide-react";
import { useLanguage, LanguageSelector } from "./i18n";
import { api } from "./api/client";
import { useDocuments } from "./hooks/useDocuments";
import { Button } from "./components/ui/button";
import { DocumentList } from "./components/DocumentList";
import { ImportDialog } from "./components/ImportDialog";
import { DocumentAnalysisPanel } from "./components/DocumentAnalysisPanel";
import { GeneralPanel } from "./components/GeneralPanel";
import { HelpDialog } from "./components/HelpDialog";
import { SourceViewer } from "./components/SourceViewer";
import { ExcerptText, ExcerptTranslations, TranslatableExcerpt } from "./components/ExcerptTranslations";
import { SearchAssessment } from "./components/SearchAssessment";
import { PinButton } from "./components/PinButton";
import { WorkspacePanel } from "./components/WorkspacePanel";
import { useWorkspace } from "./hooks/useWorkspace";
import { ManageDialog } from "./components/ManageDialog";
import type { ManagementAction } from "./components/ManageDialog";
import type { Dossier, Hit, SearchResponse, Selection } from "./types";
export default function App() {
  const { t } = useLanguage();
  const ocrWorkspace = "__ocr_workspace__";
  const ocrDocuments = useDocuments(ocrWorkspace);
  const [tab, setTab] = useState<"search" | "ocr" | "general" | "workspace">("search");
  const [searchMode, setSearchMode] = useState<"specific" | "document">("specific");
  const [deleting, setDeleting] = useState<DeleteTarget | null>(null);
  const [dossiers, setDossiers] = useState<Dossier[]>([]);
  const [dossier, setDossier] = useState("");
  const [catalogLoading, setCatalogLoading] = useState(true);
  const [error, setError] = useState("");
  const [question, setQuestion] = useState("");
  const [diversify, setDiversify] = useState(false);
  const [candidateCount, setCandidateCount] = useState(30);
  const [resultCount, setResultCount] = useState(5);
  const [searchDocuments, setSearchDocuments] = useState<string[]>([]);
  const [submitted, setSubmitted] = useState("");
  const [analysis, setAnalysis] = useState<SearchResponse | null>(null);
  const [searching, setSearching] = useState(false);
  const [selection, setSelection] = useState<Selection | null>(null);
  const [importing, setImporting] = useState(false);
  const [management, setManagement] = useState<ManagementAction | null>(null);
  const [archived, setArchived] = useState(false);
  const [catalogError, setCatalogError] = useState("");
  const catalogRequest = useRef(0);
  const [analysisDocuments, setAnalysisDocuments] = useState<string[]>([]);
  const controller = useRef<AbortController | null>(null);
  const {
    documents,
    error: documentError,
    loading: documentsLoading,
    reload,
  } = useDocuments(dossier);
  const workspace = useWorkspace(dossier);
  const active = dossiers.find((d) => d.dossier_id === dossier);
  const pending = documents.filter((d) =>
    ["queued", "running"].includes(d.status),
  );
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
      <div className="search-options">
        <details>
          <summary>{explicit ? t("Sélectionner les pièces du dossier") : t("Limiter aux documents sélectionnés")} ({selected.length})</summary>
          <div className="search-document-options">
            {documents.filter((d) => d.dossier_id === dossier && d.status === "done").map((d) => (
              <label key={d.document_id}>
                <input type="checkbox" checked={selected.includes(d.document_id)}
                  disabled={disabled || !active || active.archived}
                  onChange={(e) => {
                    const checked = e.currentTarget.checked;
                    update((old) => checked
                      ? [...old, d.document_id] : old.filter((id) => id !== d.document_id));
                  }} />
                {d.name}
              </label>
            ))}
          </div>
        </details>
      </div>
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
      const target = data.find((d) => d.dossier_id === selected);
      if (target) {
        setArchived(!!target.archived);
        changeDossier(target.dossier_id);
      } else {
        const visible = data.filter((d) => !!d.archived === archived);
        setDossier((old) => visible.some((d) => d.dossier_id === old)
          ? old : visible[0]?.dossier_id ?? "");
      }
    } catch (e) {
      if (request === catalogRequest.current) setCatalogError((e as Error).message);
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
  }, []);
  async function changed(id?: string) {
    clearSearch();
    await loadCatalog(id);
    if (!id) await reload();
  }
  async function search(e: React.FormEvent) {
    e.preventDefault();
    if (!question.trim() || !active || active.archived) return;
    controller.current?.abort();
    const request = new AbortController();
    controller.current = request;
    setSearching(true);
    setAnalysis(null);
    setError("");
    setSubmitted(question.trim());
    try {
      const result = await api.search(dossier, question.trim(), request.signal,
        searchDocuments.length ? searchDocuments : null, candidateCount, resultCount, diversify);
      if (!request.signal.aborted) setAnalysis(result);
    } catch (e) {
      if (!request.signal.aborted) setError((e as Error).message);
    } finally {
      if (!request.signal.aborted) setSearching(false);
    }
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
      page: hit.page_start ?? 1,
      has_original_pdf: hit.has_original_pdf,
      text: hit.text,
      content_kind: hit.content_kind,
    });
  }
  async function pinHit(hit: Hit) {
    setError("");
    try {
      await workspace.pin({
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
    } catch (e) {
      setError((e as Error).message);
    }
  }
  return (
    <div className={tab === "general" && !selection ? "desk desk-general-wide" : "desk"}>
      <aside className="work-sidebar" aria-label={t("Dossiers et documents")}>
        <div className="desk-brand">
          Sillage <span>SPOC</span>
        </div>
        <Button onClick={() => setManagement({ kind: "create" })}>
          <Plus size={17} />
          {t("Nouveau dossier")}
        </Button>
        <div className="folder-heading">
          <h2>{t("Dossiers")}</h2>
          <label>
            <input
              type="checkbox"
              checked={archived}
              disabled={catalogLoading}
              onChange={(e) => {
                const showArchived = e.target.checked;
                setArchived(showArchived);
                changeDossier(dossiers.find((d) => !!d.archived === showArchived)?.dossier_id ?? "");
              }}
            />
            {t("Archivés")}
          </label>
        </div>
        {catalogLoading && (
          <p className="muted" role="status">
            {t("Chargement…")}
          </p>
        )}
        {catalogError && (
          <div className="error-message" role="alert">
            {t(catalogError)}
            <Button variant="outline" onClick={() => void loadCatalog()}>{t("Réessayer")}</Button>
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
                  <Folder size={17} />
                  <span dir="auto">{d.title}</span>
                </button>
                <Button
                  variant="ghost"
                  size="icon"
                  aria-label={`${t("Gérer le dossier")} : ${d.title}`}
                  onClick={() => setManagement({ kind: "dossier", dossier: d })}
                >
                  <Settings2 size={16} />
                </Button>
              </div>
            ))}
          {!catalogLoading &&
            !dossiers.some((d) => !!d.archived === archived) && (
              <p className="muted">{t("Aucun dossier")}</p>
            )}
        </nav>
        {active && (
          <DocumentList key={dossier} documents={documents} documentsLoading={documentsLoading}
            documentError={documentError} archived={!!active.archived} selectedDocument={selection?.document_id}
            onImport={() => setImporting(true)} onOpen={setSelection}
            onMove={(document) => setManagement({ kind: "move", document })}
            onDelete={(doc) => setDeleting({ dossier, document: doc.document_id, name: doc.name })}
            retryDocument={retryDocument} />
        )}
        <div className="desk-utilities">
          <LanguageSelector />
          <HelpDialog />
        </div>
      </aside>
      <main className="desk-search">
        <header className="desk-heading">
          <h1 dir="auto">
            {tab === "ocr"
              ? t("Espace OCR indépendant")
              : active?.title || (tab === "search" && searchMode === "document"
                ? t("Analyse documentaire") : t("Choisissez un dossier"))}
          </h1>
          {tab !== "ocr" && active?.archived && <span>{t("Archivé")}</span>}
        </header>
        <nav className="ocr-actions" aria-label={t("Outils")}>
          <Button aria-pressed={tab === "general"} variant={tab === "general" ? "default" : "outline"} onClick={() => setTab("general")}>{t("Général")}</Button>
          <Button
            aria-pressed={tab === "search"}
            variant={tab === "search" ? "default" : "outline"}
            onClick={() => setTab("search")}
          >
            {t("Rechercher")}
          </Button>
          <Button
            aria-pressed={tab === "workspace"}
            variant={tab === "workspace" ? "default" : "outline"}
            onClick={() => setTab("workspace")}
          >
            {t("Carnet")}
          </Button>
          <Button
            aria-pressed={tab === "ocr"}
            variant={tab === "ocr" ? "default" : "outline"}
            onClick={() => setTab("ocr")}
          >
            OCR
          </Button>
        </nav>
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
            <details>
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
        {tab === "general" && !active && !catalogLoading && (
          <p className="desk-empty">{t("Choisissez un dossier ou créez-en un pour commencer.")}</p>
        )}
        {tab === "workspace" && !active && !catalogLoading && (
          <p className="desk-empty">{t("Choisissez un dossier ou créez-en un pour commencer.")}</p>
        )}
        {tab === "workspace" && active && <WorkspacePanel key={dossier} dossier={dossier}
          documentLanguage={active.document_language} workspace={workspace}
          readOnly={!!active.archived} onOpen={setSelection} />}
        {tab === "general" && active && <GeneralPanel key={dossier} dossier={dossier} documentLanguage={active.document_language} onOpen={setSelection}
          onSearch={(q) => { setQuestion(q); setSearchMode("specific"); setTab("search"); }} />}
        {tab === "search" && <nav className="ocr-actions" aria-label={t("Modes de recherche")}>
          <Button type="button" aria-pressed={searchMode === "specific"}
            variant={searchMode === "specific" ? "default" : "outline"}
            onClick={() => setSearchMode("specific")}>{t("Recherche spécifique")}</Button>
          <Button type="button" aria-pressed={searchMode === "document"}
            variant={searchMode === "document" ? "default" : "outline"}
            onClick={() => setSearchMode("document")}>{t("Analyse documentaire")}</Button>
        </nav>}
        <div hidden={tab !== "search" || searchMode !== "document"}>
          <DocumentAnalysisPanel workspace={workspace} picker={(disabled) => tab === "search" && searchMode === "document" && active ? documentPicker(disabled, true) : null} onOpen={setSelection}
            pieces={active && !active.archived ? documents
              .filter((doc) => doc.dossier_id === dossier && doc.status === "done" && analysisDocuments.includes(doc.document_id))
              .map((doc) => ({ name: doc.name, input: { dossier, document: doc.document_id } })) : []} />
        </div>
        <div hidden={tab !== "search" || searchMode !== "specific"}>
          <form
            onSubmit={(e) => {
              void search(e);
            }}
            className="desk-search-form"
          >
            <label htmlFor="question">
              {t("Votre question sur ce dossier")}
            </label>
            <textarea
              id="question"
              dir="auto"
              rows={3}
              maxLength={2000}
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              placeholder={t("Écrivez votre question…")}
              disabled={!active || active.archived}
            />
            <div className="search-diversity">
              <label>
                <input id="diversify-documents" type="checkbox" checked={diversify}
                  disabled={searching}
                  onChange={(e) => setDiversify(e.target.checked)} />
                {t("Diversifier les documents")}
              </label>
            </div>
            <div className="search-sliders">
              <div>
                <label htmlFor="candidate-count">
                  {t("Passages à examiner")} <output htmlFor="candidate-count">{candidateCount}</output>
                </label>
                <input id="candidate-count" type="range" min={1} max={100} step={1}
                  value={candidateCount}
                  disabled={searching || !active || active.archived}
                  onChange={(e) => setCandidateCount(Number(e.target.value))} />
                <div className="search-range-bounds" aria-hidden="true"><span>1</span><span>100</span></div>
              </div>
              <div>
                <label htmlFor="result-count">
                  {t("Résultats à afficher")} <output htmlFor="result-count">{resultCount}</output>
                </label>
                <input id="result-count" type="range" min={1} max={100} step={1}
                  value={resultCount}
                  disabled={searching || !active || active.archived}
                  onChange={(e) => setResultCount(Number(e.target.value))} />
                <div className="search-range-bounds" aria-hidden="true"><span>1</span><span>100</span></div>
              </div>
            </div>
            {searchMode === "specific" && documentPicker(searching)}
            <Button
              type="submit"
              disabled={
                !question.trim() || searching || !active || active.archived
              }
            >
              {searching ? (
                <LoaderCircle size={17} className="spin" />
              ) : (
                <Search size={17} />
              )}{" "}
              {t(searching ? "Recherche en cours…" : "Rechercher")}
            </Button>
          </form>
          {error && (
            <div className="error-message" role="alert">
              {t(error)}
              <Button
                variant="ghost"
                onClick={() => setError("")}
              >
                {t("Fermer")}
              </Button>
            </div>
          )}
          {active?.archived ? (
            <p className="desk-empty">
              {t(
                "Restaurez ce dossier pour ajouter des documents ou lancer une recherche.",
              )}
            </p>
          ) : !active ? (
            <p className="desk-empty">
              {t("Choisissez un dossier ou créez-en un pour commencer.")}
            </p>
          ) : !documents.length && !documentsLoading ? (
            <div className="desk-empty">
              <p>{t("Ajoutez des documents pour commencer.")}</p>
              <Button variant="outline" onClick={() => setImporting(true)}>
                {t("Ajouter des documents")}
              </Button>
            </div>
          ) : null}
          {pending.length > 0 && (
            <p className="processing-note" role="status">
              <LoaderCircle className="spin" size={15} />
              {pending.length} {t("documents en traitement")}
            </p>
          )}
          {searching && (
            <p role="status" className="desk-empty">
              {t("Recherche et analyse des passages par Qwen…")}
            </p>
          )}
          {analysis && (
            <section
              aria-label={t("Résultats de recherche")}
              className="desk-results"
            >
              <p className="submitted" dir="auto">
                {submitted}
              </p>
              <SearchAssessment analysis={analysis} onOpen={open} />
              {analysis.results.map((hit, index) => (
                <ExcerptTranslations
                  key={hit.passage_id}
                  dossier={dossier}
                  documentLanguage={active?.document_language}
                  text={hit.content_kind === "image_description" ? "" : hit.title}
                  translateLabel={t("Traduire le titre")}
                >
                  {(translatedTitle, titleControls) => (
                    <article
                      className={`desk-result ${selection?.text === hit.text ? "selected" : ""}`}
                    >
                      <div className="result-source">
                        <span>{index + 1}</span>
                        <span dir="auto">{hit.name}</span>
                        {hit.page_start && (
                          <small>
                            {t("Page")} {hit.page_start}
                            {hit.page_end !== hit.page_start
                              ? `–${hit.page_end}`
                              : ""}
                          </small>
                        )}
                      </div>
                      {hit.content_kind === "image_description"
                        ? <h2>{t("Description d’image")}</h2>
                        : <ExcerptText as="h2" original={hit.title} translation={translatedTitle} />}
                      {hit.relevance && (
                        <span className={`relevance relevance-${hit.relevance}`}>
                          {t(
                            {
                              direct: "Répond directement",
                              partial: "Répond partiellement",
                              context: "Apporte du contexte",
                              unrelated: "Proximité thématique",
                            }[hit.relevance],
                          )}
                        </span>
                      )}
                      <TranslatableExcerpt
                        className="passage-text"
                        dossier={dossier}
                        documentLanguage={active?.document_language}
                        text={hit.text}
                      />
                      <Button variant="outline" onClick={() => open(hit)}>
                        {t("Voir dans le document")}
                        <ArrowRight size={15} aria-hidden="true" />
                      </Button>
                      <PinButton
                        pinned={workspace.find(hit.document_id, hit.text)}
                        disabled={!!active?.archived}
                        onPin={() => void pinHit(hit)}
                        onUnpin={() => void unpinHit(hit)}
                      />
                      <details>
                        <summary>{t("Détails de la recherche")}</summary>
                        <p>
                          {t("Similarité")} : {hit.score.toFixed(3)}
                        </p>
                        {titleControls}
                        {hit.relevance_reason && <TranslatableExcerpt
                          dossier={dossier}
                          documentLanguage={active?.document_language}
                          text={hit.relevance_reason}
                          translateLabel={t("Traduire la justification")}
                        />}
                      </details>
                    </article>
                  )}
                </ExcerptTranslations>
              ))}
              {!analysis.results.length && (
                <p className="desk-empty">
                  {t("Aucun passage retrouvé")} —{" "}
                  {t(
                    "Vérifiez que les documents sont indexés, ou essayez une autre formulation.",
                  )}
                </p>
              )}
            </section>
          )}
        </div>
      </main>
      <SourceViewer
        dossier={selection?.local ? "" : selection?.dossier_id || dossier}
        documentLanguage={selection?.local ? undefined : dossiers.find((item) => item.dossier_id === (selection?.dossier_id || dossier))?.document_language}
        selection={selection}
        onClose={() => setSelection(null)}
      />
      {importing && active && (
        <ImportDialog
          dossier={dossier}
          title={active.title}
          onClose={() => setImporting(false)}
          onImported={reload}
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
              setDossier("");
              await loadCatalog();
            } else await reload();
          }}
        />
      )}
    </div>
  );
}
