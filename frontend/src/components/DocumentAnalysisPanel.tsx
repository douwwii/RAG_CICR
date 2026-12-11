import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { api } from "../api/client";
import { useLanguage } from "../i18n";
import { AlertCircle, CheckCircle2, CircleDashed, FilePlus2, LoaderCircle, Square, X } from "lucide-react";
import type { Replay } from "../App";
import type { AnalysisFinding, AnalysisInput, AnalysisMode, AnalysisResume, HistoryPassage, Selection } from "../types";
import type { WorkspaceApi } from "../hooks/useWorkspace";
import { PinButton } from "./PinButton";
import { Button } from "./ui/button";

type Piece = { name: string; input: AnalysisInput };
type Result = Piece & {
  /** Mode demandé ; un fichier hors dossier, sans index, est toujours lu en entier. */
  mode: AnalysisMode;
  /** Mode appliqué par le serveur : « full » si la priorisation était impossible. */
  appliedMode?: AnalysisMode;
  total: number;
  analyzed: number;
  failed: number;
  rejectedCitations: number;
  /** Sections lues sans erreur, toutes lectures confondues, et nombre de sections de la pièce. */
  read: number;
  readSections: number[];
  documentSections: number;
  revision?: string;
  /** Relecture finale des constats directs : avancement, absent tant qu’elle n’a pas commencé. */
  review?: { checked: number; total: number };
  findings: AnalysisFinding[];
  selection?: Pick<Selection, "local" | "has_original_pdf">;
  status: "waiting" | "running" | "finished" | "error";
  interrupted?: boolean;
  error?: string;
};

export function DocumentAnalysisPanel({ pieces, picker, onOpen, workspace, replay }: {
  workspace?: WorkspaceApi;
  replay?: Replay;
  pieces: Piece[];
  picker: (disabled: boolean) => ReactNode;
  onOpen: (selection: Selection) => void;
}) {
  const { t, language } = useLanguage();
  const [question, setQuestion] = useState("");
  const [mode, setMode] = useState<AnalysisMode>("full");
  const [submitted, setSubmitted] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [results, setResults] = useState<Result[]>([]);
  const [running, setRunning] = useState(false);
  const [stopped, setStopped] = useState(false);
  const controller = useRef<AbortController | null>(null);
  const latest = useRef<Result[]>([]);
  const [pinError, setPinError] = useState("");
  useEffect(() => () => controller.current?.abort(), []);
  useEffect(() => {
    if (replay) setQuestion(replay.question);
  }, [replay?.nonce]);

  /** Épingle (ou retire) un constat d’une pièce du dossier ; les dépôts directs ne sont pas épinglables. */
  async function togglePin(result: Result, item: AnalysisFinding, pinned: ReturnType<WorkspaceApi["find"]>) {
    if (!workspace || !("dossier" in result.input)) return;
    setPinError("");
    try {
      if (pinned) await workspace.removeItem(pinned.item_id);
      else {
        // Les positions d’une description d’image portent sur un extrait : le serveur les recalcule.
        const positions = item.content_kind ? {} : { start: item.start, end: item.end };
        await workspace.pin({
          document_id: result.input.document, document_name: result.name, text: item.text, origin: "analysis",
          page: item.page, content_kind: item.content_kind ?? undefined,
          has_original_pdf: result.selection?.has_original_pdf, question: submitted, ...positions,
        });
      }
    } catch (error) {
      setPinError((error as Error).message);
    }
  }
  function pinControl(result: Result, item: AnalysisFinding) {
    if (!workspace || !("dossier" in result.input)) return null;
    const pinned = workspace.find(result.input.document, item.text);
    return <PinButton pinned={pinned} onPin={() => void togglePin(result, item, undefined)}
      onUnpin={() => void togglePin(result, item, pinned)} />;
  }

  function update(index: number, patch: (entry: Result) => Result) {
    latest.current = latest.current.map((entry, current) => current === index ? patch(entry) : entry);
    setResults(latest.current);
  }

  /** Lit une pièce, ou seulement ses sections restantes avec `resume`, et fusionne les constats reçus. */
  async function analyzePiece(index: number, query: string, run: AbortController, resume?: AnalysisResume) {
    const piece = latest.current[index];
    update(index, (entry) => ({
      ...entry, status: "running", error: undefined, interrupted: false, total: 0, analyzed: 0, failed: 0,
      review: undefined,
    }));
    try {
      await api.analyzeDocument(piece.input, query, language, run.signal, (event) => {
        if (run.signal.aborted) return;
        if (event.event === "start") {
          const local = event.local_source && "file" in piece.input ? {
            source: { kind: event.local_source.kind, name: piece.name, text: event.local_source.text ?? undefined },
            pdf: event.local_source.kind === "pdf" ? piece.input.file : undefined,
          } : undefined;
          update(index, (entry) => ({
            ...entry, total: event.total, selection: { local, has_original_pdf: event.has_original_pdf },
            appliedMode: event.mode ?? "full", revision: event.revision,
            documentSections: event.document_sections ?? event.total + entry.read,
          }));
        } else if (event.event === "section") {
          const findings = event.findings;
          const section = event.section;
          update(index, (entry) => {
            if (!findings) return { ...entry, failed: entry.failed + 1 };
            const updates = new Map<number, AnalysisFinding>();
            const legacy: AnalysisFinding[] = [];
            const received = findings.map((item) => ({ ...item, section: item.section ?? section }));
            for (const item of [...entry.findings, ...received]) {
              if (item.finding_id === undefined) legacy.push(item);
              else updates.set(item.finding_id, item);
            }
            return {
              ...entry, analyzed: entry.analyzed + 1, findings: [...legacy, ...updates.values()],
              read: entry.read + 1,
              readSections: section === undefined ? entry.readSections : [...entry.readSections, section],
              rejectedCitations: entry.rejectedCitations + (event.rejected_citations ?? 0),
            };
          });
        } else if (event.event === "review") {
          const related = new Set(event.related);
          update(index, (entry) => ({
            ...entry, review: { checked: event.checked, total: event.total },
            findings: entry.findings.map((item) => item.finding_id !== undefined && related.has(item.finding_id)
              ? { ...item, relevance: "related" } : item),
          }));
        } else if (event.event === "end") {
          update(index, (entry) => ({ ...entry, status: "finished" }));
        }
      }, resume ? { resume } : { mode: piece.mode });
    } catch (error) {
      if (!run.signal.aborted) {
        update(index, (entry) => ({ ...entry, status: "error", error: (error as Error).message }));
      }
    }
  }

  /** Après un arrêt, les pièces en cours ou en attente restent marquées comme interrompues. */
  function finish(run: AbortController) {
    controller.current = null;
    setRunning(false);
    if (!run.signal.aborted) return;
    latest.current = latest.current.map((entry) =>
      entry.status === "running" || entry.status === "waiting" ? { ...entry, interrupted: true } : entry);
    setResults(latest.current);
  }

  function record(query: string, done: Result[]) {
    const passages: HistoryPassage[] = done.flatMap((result) => "document" in result.input
      ? result.findings.map((item) => ({
        document_id: (result.input as { document: string }).document, name: result.name, text: item.text,
        description: item.description, page: item.page, page_end: item.page_end,
        start: item.start, end: item.end, content_kind: item.content_kind, has_original_pdf: result.selection?.has_original_pdf,
      })) : []);
    const count = done.reduce((sum, result) => sum + result.findings.length, 0);
    if (done.some((result) => result.analyzed > 0))
      void workspace?.record("analysis", query, { document_names: done.map((piece) => piece.name), passages }, count);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    const query = question.trim();
    const inputs = [...pieces, ...files.map((file) => ({ name: file.name, input: { file } }))];
    if (!query || !inputs.length || controller.current) return;
    const run = new AbortController();
    controller.current = run;
    setRunning(true);
    setStopped(false);
    setSubmitted(query);
    latest.current = inputs.map((piece): Result => ({
      ...piece, mode: "file" in piece.input ? "full" : mode, total: 0, analyzed: 0, failed: 0, rejectedCitations: 0,
      read: 0, readSections: [], documentSections: 0, findings: [], status: "waiting",
    }));
    setResults(latest.current);
    try {
      for (const index of inputs.keys()) {
        if (run.signal.aborted) break;
        await analyzePiece(index, query, run);
      }
    } finally {
      finish(run);
      record(query, latest.current);
    }
  }

  /** Poursuit vers l’analyse complète : seules les sections non lues sont confiées à Qwen. */
  async function continueAnalysis(index: number) {
    const entry = latest.current[index];
    if (controller.current || !entry?.revision) return;
    const run = new AbortController();
    controller.current = run;
    setRunning(true);
    setStopped(false);
    const resume: AnalysisResume = {
      revision: entry.revision, sections: entry.readSections,
      findings: entry.findings.filter((item) => item.finding_id !== undefined && item.section !== undefined)
        .map(({ finding_id, section, start, end, description, relevance }) => ({ finding_id, section, start, end, description, relevance })),
    };
    update(index, (current) => ({ ...current, mode: "full" }));
    try {
      await analyzePiece(index, submitted, run, resume);
    } finally {
      finish(run);
      record(submitted, [latest.current[index]]);
    }
  }

  function findingCard(result: Result, index: number, item: AnalysisFinding, position: number) {
    const related = item.relevance === "related";
    return (
      <li key={item.finding_id ?? `legacy-${position}`} className="passage analysis-finding">
        <span className="wake-node" data-relevance={related ? "partial" : "direct"} aria-hidden="true" />
        <p dir="auto" className="analysis-finding-description">
          <span className="provenance">{t("Constat automatique")}</span> {item.description}
        </p>
        <blockquote dir="auto" className="analysis-quote">{item.text}</blockquote>
        <div className="analysis-finding-actions">
        <Button variant="outline" onClick={() => onOpen({
          ...result.selection,
          dossier_id: "dossier" in result.input ? result.input.dossier : undefined,
          document_id: "document" in result.input ? result.input.document : `analysis-${index}`,
          name: result.name,
          page: item.page ?? 1,
          text: item.text,
          start: item.start,
          end: item.end,
          content_kind: item.content_kind ?? undefined,
        })}>{t("Voir dans le document")}{item.page && ` · p. ${item.page}`}
          {item.page_end && item.page_end !== item.page && `–${item.page_end}`}
          {item.content_kind && ` · ${t("Description d’image")}`}
        </Button>
        {pinControl(result, item)}
        </div>
      </li>
    );
  }

  return (
    <>
      <form className="analysis-form" onSubmit={(event) => void submit(event)}>
        <label htmlFor="document-analysis-question" className="analysis-question-label">
          {t("Que souhaitez-vous relever dans les pièces ?")}
        </label>
        <textarea id="document-analysis-question" className="analysis-question" dir="auto" rows={2} maxLength={2000}
          placeholder={t("Par exemple : toutes les mentions d’un véhicule, avec sa description")}
          value={question} onChange={(event) => setQuestion(event.target.value)} />
        <div className="analysis-setup">
          {picker(running)}
          <div className="analysis-file-picker">
            <input id="analysis-files" className="sr-only" type="file" multiple accept=".pdf,.txt,.md,text/plain"
              disabled={running} onChange={(event) => {
                const selected = Array.from(event.currentTarget.files ?? []);
                setFiles((old) => [...old, ...selected]);
                event.currentTarget.value = "";
              }} />
            <label htmlFor="analysis-files" className="button button-outline" aria-disabled={running}>
              <FilePlus2 size={15} aria-hidden="true" />{t("Ajouter un fichier hors dossier")}
            </label>
            <small>{t("Il sera analysé pour cette question seulement, sans être ajouté au dossier.")}</small>
          </div>
        </div>
        {files.length > 0 && <ul className="analysis-files">{files.map((file, index) => (
          <li key={index}><bdi>{file.name}</bdi> <Button type="button" variant="ghost"
            disabled={running} onClick={() => setFiles((old) => old.filter((_, position) => position !== index))}>
            <X size={14} aria-hidden="true" />{t("Retirer")}
          </Button></li>
        ))}</ul>}
        <fieldset className="analysis-mode" disabled={running}>
          <legend>{t("Lecture des pièces")}</legend>
          <div className="analysis-mode-options">
            <label data-active={mode === "full"}><input type="radio" name="analysis-mode" value="full" checked={mode === "full"}
              onChange={() => setMode("full")} /> {t("Analyse complète")}</label>
            <label data-active={mode === "quick"}><input type="radio" name="analysis-mode" value="quick" checked={mode === "quick"}
              onChange={() => setMode("quick")} /> {t("Analyse rapide")}</label>
          </div>
          <small>{mode === "quick"
            ? t("Seules les cinq sections les plus proches de la question sont lues : la plupart des éléments d’une longue pièce peuvent manquer. Les fichiers hors dossier, sans index, restent lus en entier.")
            : t("Chaque pièce est lue en entier.")}</small>
        </fieldset>
        <div className="analysis-actions">
          <Button type="submit" disabled={running || !question.trim() || !(pieces.length || files.length)}>
            {running && <LoaderCircle size={16} className="spin" aria-hidden="true" />}
            {t("Analyser les pièces")}
          </Button>
          {running && <Button type="button" variant="outline" onClick={() => {
            setStopped(true);
            controller.current?.abort();
          }}><Square size={13} aria-hidden="true" />{t("Arrêter l’analyse")}</Button>}
        </div>
      </form>
      {results.length > 0 && (
        <section className="analysis-results">
          <h2 dir="auto" className="analysis-results-title">{submitted}</h2>
          <p className="notice">{t("Les constats sont rédigés par l’analyse automatique. Vérifiez chacun dans sa source : une omission reste possible.")}</p>
          {stopped && <p role="status" className="processing-note">{t("Analyse arrêtée")}</p>}
          {pinError && <p role="alert" className="error-message">{t(pinError)}</p>}
          {results.map((result, index) => {
            const direct = result.findings.filter((item) => item.relevance !== "related");
            const related = result.findings.filter((item) => item.relevance === "related");
            const finished = result.status === "finished";
            const unread = result.documentSections > 0 && result.read < result.documentSections;
            const quickPartial = result.appliedMode === "quick" && unread;
            const interrupted = result.interrupted && (result.status === "running" || result.status === "waiting");
            const live = result.status === "running" && !result.interrupted;
            return (
              <section key={index} className="analysis-piece" data-status={interrupted ? "interrupted" : result.status}>
                <header className="analysis-piece-head">
                  <h3 dir="auto">{result.name}</h3>
                  <p role="status" className="analysis-phase">
                    {live && <LoaderCircle size={14} className="spin" aria-hidden="true" />}
                    {finished && <CheckCircle2 size={14} aria-hidden="true" />}
                    {result.status === "error" && <AlertCircle size={14} aria-hidden="true" />}
                    {(result.status === "waiting" || interrupted) && <CircleDashed size={14} aria-hidden="true" />}
                    {interrupted && t("Interrompu")}
                    {result.status === "waiting" && !result.interrupted && t("En attente")}
                    {live && (result.review
                      ? <>{t("Vérification des constats…")} {result.review.checked}/{result.review.total}</>
                      : t("Analyse en cours…"))}
                  </p>
                </header>
                {result.documentSections > 0 && (
                  <div className="analysis-coverage">
                    <progress value={result.read} max={result.documentSections}
                      aria-label={t("sections lues sur")} />
                    <p>
                      <strong>{result.read} {t("sections lues sur")} {result.documentSections}</strong>
                      {result.failed > 0 && <span className="analysis-warn"> · {t("Sections en erreur")} {result.failed}</span>}
                      {result.rejectedCitations > 0 && <span className="analysis-warn"> · {t("Citations non localisées")} {result.rejectedCitations}</span>}
                    </p>
                  </div>
                )}
                {result.mode === "quick" && result.appliedMode === "full" && (
                  <p className="analysis-note">{t("Priorisation impossible pour cette pièce : elle est lue en entier.")}</p>
                )}
                {result.error && <p role="alert" className="error-message">{result.error}</p>}
                {finished && quickPartial && (
                  <p className="notice notice-warning">{t("Analyse rapide : les autres sections n’ont pas été lues. Des éléments peuvent manquer.")}</p>
                )}
                {finished && !quickPartial && (unread || result.rejectedCitations > 0) && (
                  <p className="notice notice-warning">{t("Analyse incomplète")}</p>
                )}
                {!running && unread && result.revision && result.status !== "waiting" && (
                  <div className="analysis-finding-actions">
                    <Button variant="outline" onClick={() => void continueAnalysis(index)}>
                      {t("Poursuivre l’analyse complète")}
                    </Button>
                  </div>
                )}
                {finished && !unread && !result.rejectedCitations && !result.findings.length && (
                  <p className="empty-state analysis-empty">{t("Aucun constat relevé")}</p>
                )}
                {finished && !direct.length && related.length > 0 && (
                  <p className="analysis-note">{t("Aucun constat ne répond directement à la question : voir les éléments connexes.")}</p>
                )}
                {direct.length > 0 && (
                  <ol className="wake analysis-wake">
                    {direct.map((item, position) => findingCard(result, index, item, position))}
                  </ol>
                )}
                {related.length > 0 && (
                  <details className="analysis-related">
                    <summary>{t("Éléments connexes")} <span className="analysis-count">{related.length}</span></summary>
                    <p className="analysis-note">{t("Exacts selon leur citation, ils ne remplissent pas toutes les conditions de la question.")}</p>
                    <ol className="wake wake-flat analysis-wake">
                      {related.map((item, position) => findingCard(result, index, item, direct.length + position))}
                    </ol>
                  </details>
                )}
              </section>
            );
          })}
        </section>
      )}
    </>
  );
}
