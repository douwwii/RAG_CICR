import { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import { useLanguage } from "../i18n";
import type {
  AnalysisFinding,
  AnalysisInput,
  AnalysisResume,
  HistoryPassage,
  Selection,
  SurveySummary,
  SurveySummaryFinding,
} from "../types";
import type { WorkspaceApi } from "./useWorkspace";

export type SurveyPiece = { name: string; input: AnalysisInput };
export type SurveyResult = SurveyPiece & {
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

export type SummaryState =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "error" }
  | ({ status: "done" } & SurveySummary);

/** Constats d’une pièce dans l’ordre d’affichage : les directs, puis les connexes. */
export function splitFindings(result: SurveyResult) {
  return {
    direct: result.findings.filter((item) => item.relevance !== "related"),
    related: result.findings.filter((item) => item.relevance === "related"),
  };
}

/** Numérotation globale [n] de tous les constats, pièce après pièce, directs puis connexes. */
export function numberFindings(results: SurveyResult[]) {
  const numbered: {
    ref: number;
    result: number;
    item: AnalysisFinding;
    relevance: "direct" | "related";
  }[] = [];
  results.forEach((result, index) => {
    const { direct, related } = splitFindings(result);
    for (const [items, relevance] of [
      [direct, "direct"],
      [related, "related"],
    ] as const)
      for (const item of items)
        numbered.push({
          ref: numbered.length + 1,
          result: index,
          item,
          relevance,
        });
  });
  return numbered;
}

/** Relevé complet : lecture en entier des pièces choisies, une à une, avec arrêt et reprise. */
export function useDocumentSurvey(workspace?: WorkspaceApi) {
  const { language } = useLanguage();
  const [submitted, setSubmitted] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [results, setResults] = useState<SurveyResult[]>([]);
  const [running, setRunning] = useState(false);
  const [stopped, setStopped] = useState(false);
  const [summary, setSummary] = useState<SummaryState>({ status: "idle" });
  const summaryRun = useRef<AbortController | null>(null);
  const controller = useRef<AbortController | null>(null);
  const latest = useRef<SurveyResult[]>([]);
  useEffect(
    () => () => {
      controller.current?.abort();
      summaryRun.current?.abort();
    },
    [],
  );

  function update(index: number, patch: (entry: SurveyResult) => SurveyResult) {
    latest.current = latest.current.map((entry, current) =>
      current === index ? patch(entry) : entry,
    );
    setResults(latest.current);
  }

  /** Lit une pièce, ou seulement ses sections restantes avec `resume`, et fusionne les constats reçus. */
  async function analyzePiece(
    index: number,
    query: string,
    run: AbortController,
    resume?: AnalysisResume,
  ) {
    const piece = latest.current[index];
    update(index, (entry) => ({
      ...entry,
      status: "running",
      error: undefined,
      interrupted: false,
      total: 0,
      analyzed: 0,
      failed: 0,
      review: undefined,
    }));
    try {
      await api.analyzeDocument(
        piece.input,
        query,
        language,
        run.signal,
        (event) => {
          if (run.signal.aborted) return;
          if (event.event === "start") {
            const local =
              event.local_source && "file" in piece.input
                ? {
                    source: {
                      kind: event.local_source.kind,
                      name: piece.name,
                      text: event.local_source.text ?? undefined,
                    },
                    pdf:
                      event.local_source.kind === "pdf"
                        ? piece.input.file
                        : undefined,
                  }
                : undefined;
            update(index, (entry) => ({
              ...entry,
              total: event.total,
              selection: { local, has_original_pdf: event.has_original_pdf },
              revision: event.revision,
              documentSections:
                event.document_sections ?? event.total + entry.read,
            }));
          } else if (event.event === "section") {
            const findings = event.findings;
            const section = event.section;
            update(index, (entry) => {
              if (!findings) return { ...entry, failed: entry.failed + 1 };
              const updates = new Map<number, AnalysisFinding>();
              const legacy: AnalysisFinding[] = [];
              const received = findings.map((item) => ({
                ...item,
                section: item.section ?? section,
              }));
              for (const item of [...entry.findings, ...received]) {
                if (item.finding_id === undefined) legacy.push(item);
                else updates.set(item.finding_id, item);
              }
              return {
                ...entry,
                analyzed: entry.analyzed + 1,
                findings: [...legacy, ...updates.values()],
                read: entry.read + 1,
                readSections:
                  section === undefined
                    ? entry.readSections
                    : [...entry.readSections, section],
                rejectedCitations:
                  entry.rejectedCitations + (event.rejected_citations ?? 0),
              };
            });
          } else if (event.event === "review") {
            const related = new Set(event.related);
            update(index, (entry) => ({
              ...entry,
              review: { checked: event.checked, total: event.total },
              findings: entry.findings.map((item) =>
                item.finding_id !== undefined && related.has(item.finding_id)
                  ? { ...item, relevance: "related" }
                  : item,
              ),
            }));
          } else if (event.event === "end") {
            update(index, (entry) => ({ ...entry, status: "finished" }));
          }
        },
        resume ? { resume } : {},
      );
    } catch (error) {
      if (!run.signal.aborted) {
        update(index, (entry) => ({
          ...entry,
          status: "error",
          error: (error as Error).message,
        }));
      }
    }
  }

  /** Synthèse rédigée de tous les constats, sans appel s’il n’y en a aucun. */
  async function summarize(query: string) {
    summaryRun.current?.abort();
    const numbered = numberFindings(latest.current);
    if (!numbered.length) return setSummary({ status: "idle" });
    const run = new AbortController();
    summaryRun.current = run;
    setSummary({ status: "loading" });
    try {
      const result = await api.summarizeSurvey(
        query,
        language,
        numbered.map(
          ({ ref, result, item, relevance }): SurveySummaryFinding => ({
            ref,
            document: latest.current[result].name,
            relevance,
            description: item.description,
            quote: item.text,
          }),
        ),
        run.signal,
      );
      if (!run.signal.aborted) setSummary({ status: "done", ...result });
    } catch {
      if (!run.signal.aborted) setSummary({ status: "error" });
    }
  }

  /** Après un arrêt, les pièces en cours ou en attente restent marquées comme interrompues. */
  function finish(run: AbortController) {
    controller.current = null;
    setRunning(false);
    if (!run.signal.aborted) return;
    latest.current = latest.current.map((entry) =>
      entry.status === "running" || entry.status === "waiting"
        ? { ...entry, interrupted: true }
        : entry,
    );
    setResults(latest.current);
  }

  function record(query: string, done: SurveyResult[]) {
    const passages: HistoryPassage[] = done.flatMap((result) =>
      "document" in result.input
        ? result.findings.map((item) => ({
            document_id: (result.input as { document: string }).document,
            name: result.name,
            text: item.text,
            description: item.description,
            page: item.page,
            page_end: item.page_end,
            start: item.start,
            end: item.end,
            content_kind: item.content_kind,
            has_original_pdf: result.selection?.has_original_pdf,
          }))
        : [],
    );
    const count = done.reduce((sum, result) => sum + result.findings.length, 0);
    if (done.some((result) => result.analyzed > 0))
      void workspace?.record(
        "analysis",
        query,
        { document_names: done.map((piece) => piece.name), passages },
        count,
      );
  }

  /** Lit les pièces du dossier choisies, puis les fichiers hors dossier ajoutés. */
  async function start(question: string, pieces: SurveyPiece[]) {
    const query = question.trim();
    const inputs = [
      ...pieces,
      ...files.map((file) => ({ name: file.name, input: { file } })),
    ];
    if (!query || !inputs.length || controller.current) return;
    const run = new AbortController();
    controller.current = run;
    setRunning(true);
    setStopped(false);
    setSubmitted(query);
    summaryRun.current?.abort();
    setSummary({ status: "idle" });
    latest.current = inputs.map(
      (piece): SurveyResult => ({
        ...piece,
        total: 0,
        analyzed: 0,
        failed: 0,
        rejectedCitations: 0,
        read: 0,
        readSections: [],
        documentSections: 0,
        findings: [],
        status: "waiting",
      }),
    );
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
    if (!run.signal.aborted) await summarize(query);
  }

  function stop() {
    setStopped(true);
    controller.current?.abort();
  }

  /** Reprend une pièce interrompue : seules les sections non lues sont confiées à Qwen. */
  async function resume(index: number) {
    const entry = latest.current[index];
    if (controller.current || !entry?.revision) return;
    const run = new AbortController();
    controller.current = run;
    setRunning(true);
    setStopped(false);
    summaryRun.current?.abort();
    setSummary({ status: "idle" });
    const resumed: AnalysisResume = {
      revision: entry.revision,
      sections: entry.readSections,
      findings: entry.findings
        .filter(
          (item) => item.finding_id !== undefined && item.section !== undefined,
        )
        .map(({ finding_id, section, start, end, description, relevance }) => ({
          finding_id,
          section,
          start,
          end,
          description,
          relevance,
        })),
    };
    try {
      await analyzePiece(index, submitted, run, resumed);
    } finally {
      finish(run);
      record(submitted, [latest.current[index]]);
    }
    if (!run.signal.aborted) await summarize(submitted);
  }

  /** Abandonne la lecture en cours et efface résultats et fichiers (changement de dossier). */
  function reset() {
    controller.current?.abort();
    controller.current = null;
    summaryRun.current?.abort();
    setSummary({ status: "idle" });
    latest.current = [];
    setResults([]);
    setRunning(false);
    setStopped(false);
    setSubmitted("");
    setFiles([]);
  }

  return {
    results,
    running,
    stopped,
    submitted,
    summary,
    files,
    setFiles,
    start,
    stop,
    resume,
    reset,
  };
}
