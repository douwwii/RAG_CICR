import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { api } from "../api/client";
import { useLanguage } from "../i18n";
import type { AnalysisFinding, AnalysisInput, Selection } from "../types";
import type { WorkspaceApi } from "../hooks/useWorkspace";
import { PinButton } from "./PinButton";
import { Button } from "./ui/button";

type Piece = { name: string; input: AnalysisInput };
type Result = Piece & {
  total: number;
  analyzed: number;
  failed: number;
  rejectedCitations: number;
  findings: AnalysisFinding[];
  selection?: Pick<Selection, "local" | "has_original_pdf">;
  status: "waiting" | "running" | "finished" | "error";
  error?: string;
};

export function DocumentAnalysisPanel({ pieces, picker, onOpen, workspace }: {
  workspace?: WorkspaceApi;
  pieces: Piece[];
  picker: (disabled: boolean) => ReactNode;
  onOpen: (selection: Selection) => void;
}) {
  const { t, language } = useLanguage();
  const [question, setQuestion] = useState("");
  const [submitted, setSubmitted] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [results, setResults] = useState<Result[]>([]);
  const [running, setRunning] = useState(false);
  const [stopped, setStopped] = useState(false);
  const controller = useRef<AbortController | null>(null);
  const [pinError, setPinError] = useState("");
  useEffect(() => () => controller.current?.abort(), []);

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
    setResults(inputs.map((piece) => ({
      ...piece, total: 0, analyzed: 0, failed: 0, rejectedCitations: 0, findings: [], status: "waiting",
    })));
    function update(index: number, patch: (entry: Result) => Result) {
      setResults((old) => old.map((entry, current) => current === index ? patch(entry) : entry));
    }
    try {
      for (const [index, piece] of inputs.entries()) {
        if (run.signal.aborted) break;
        update(index, (entry) => ({ ...entry, status: "running" }));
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
              }));
            } else if (event.event === "section") {
              const findings = event.findings;
              update(index, (entry) => {
                if (!findings) return { ...entry, failed: entry.failed + 1 };
                const updates = new Map<number, AnalysisFinding>();
                const legacy: AnalysisFinding[] = [];
                for (const item of [...entry.findings, ...findings]) {
                  if (item.finding_id === undefined) legacy.push(item);
                  else updates.set(item.finding_id, item);
                }
                return {
                  ...entry, analyzed: entry.analyzed + 1, findings: [...legacy, ...updates.values()],
                  rejectedCitations: entry.rejectedCitations + (event.rejected_citations ?? 0),
                };
              });
            } else {
              update(index, (entry) => ({ ...entry, status: "finished" }));
            }
          });
        } catch (error) {
          if (!run.signal.aborted) {
            update(index, (entry) => ({ ...entry, status: "error", error: (error as Error).message }));
          }
        }
      }
    } finally {
      controller.current = null;
      setRunning(false);
    }
  }

  return (
    <>
      <form className="desk-search-form" onSubmit={(event) => void submit(event)}>
        <label htmlFor="document-analysis-question">{t("Que souhaitez-vous relever dans les pièces ?")}</label>
        <textarea id="document-analysis-question" dir="auto" rows={3} maxLength={2000}
          value={question} onChange={(event) => setQuestion(event.target.value)} />
        {picker(running)}
        <label htmlFor="analysis-files">{t("Ajouter des fichiers à cette analyse")}</label>
        <input id="analysis-files" type="file" multiple accept=".pdf,.txt,.md,text/plain"
          disabled={running} onChange={(event) => {
            const selected = Array.from(event.currentTarget.files ?? []);
            setFiles((old) => [...old, ...selected]);
            event.currentTarget.value = "";
          }} />
        {files.length > 0 && <ul className="analysis-files">{files.map((file, index) => (
          <li key={index}><bdi>{file.name}</bdi> <Button type="button" variant="ghost"
            disabled={running} onClick={() => setFiles((old) => old.filter((_, position) => position !== index))}>
            {t("Retirer")}
          </Button></li>
        ))}</ul>}
        <div className="ocr-actions">
          <Button type="submit" disabled={running || !question.trim() || !(pieces.length || files.length)}>
            {t("Analyser les pièces")}
          </Button>
          {running && <Button type="button" variant="outline" onClick={() => {
            setStopped(true);
            controller.current?.abort();
          }}>{t("Arrêter l’analyse")}</Button>}
        </div>
      </form>
      {results.length > 0 && (
        <section className="document-analysis-results">
          <h2 dir="auto">{submitted}</h2>
          <p>{t("Les constats sont générés. Vérifiez chaque constat dans sa source. Une omission reste possible.")}</p>
          {stopped && <p role="status">{t("Analyse arrêtée")}</p>}
          {pinError && <p role="alert">{pinError}</p>}
          {results.map((result, index) => (
            <section key={index} className="document-analysis-piece">
              <h3 dir="auto">{result.name}</h3>
              <p role="status">
                {stopped && (result.status === "running" || result.status === "waiting") && t("Interrompu")}
                {result.status === "waiting" && !stopped && t("En attente")}
                {result.status === "running" && !stopped && t("Analyse en cours…")}
                {result.total > 0 && <> {t("Sections analysées")} {result.analyzed}/{result.total}
                  {result.failed > 0 && <> · {t("Sections en erreur")} {result.failed}</>}
                  {result.rejectedCitations > 0 && <> · {t("Citations non localisées")} {result.rejectedCitations}</>}
                </>}
              </p>
              {result.error && <p role="alert">{result.error}</p>}
              {result.status === "finished" && (result.analyzed < result.total || result.rejectedCitations > 0) && (
                <p>{t("Analyse incomplète")}</p>
              )}
              {result.status === "finished" && result.analyzed === result.total && !result.rejectedCitations && !result.findings.length && (
                <p>{t("Aucun constat relevé")}</p>
              )}
              {result.findings.map((item, position) => (
                <article key={item.finding_id ?? `legacy-${position}`} className="desk-result">
                  <p dir="auto">{item.description}</p>
                  <blockquote dir="auto">{item.text}</blockquote>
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
                  })}>{t("Source")}{item.page && ` · p. ${item.page}`}
                    {item.page_end && item.page_end !== item.page && `–${item.page_end}`}
                    {item.content_kind && ` · ${t("Description d’image")}`}
                  </Button>
                  {pinControl(result, item)}
                </article>
              ))}
            </section>
          ))}
        </section>
      )}
    </>
  );
}
