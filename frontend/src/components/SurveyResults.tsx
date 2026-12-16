import { useState } from "react";
import { useLanguage } from "../i18n";
import {
  AlertCircle,
  CheckCircle2,
  CircleDashed,
  LoaderCircle,
} from "lucide-react";
import type { AnalysisFinding, Selection } from "../types";
import type { WorkspaceApi } from "../hooks/useWorkspace";
import {
  numberFindings,
  splitFindings,
  type SummaryState,
  type SurveyResult,
} from "../hooks/useDocumentSurvey";
import { PinButton } from "./PinButton";
import { Button } from "./ui/button";

type Result = SurveyResult;

/** Résultats du relevé complet, pièce par pièce. */
export function SurveyResults({
  results,
  submitted,
  running,
  stopped,
  summary,
  workspace,
  onOpen,
  onResume,
}: {
  results: SurveyResult[];
  submitted: string;
  running: boolean;
  stopped: boolean;
  summary: SummaryState;
  workspace?: WorkspaceApi;
  onOpen: (selection: Selection) => void;
  onResume: (index: number) => void;
}) {
  const { t } = useLanguage();
  const [pinError, setPinError] = useState("");

  /** Épingle (ou retire) un constat d’une pièce du dossier ; les dépôts directs ne sont pas épinglables. */
  async function togglePin(
    result: Result,
    item: AnalysisFinding,
    pinned: ReturnType<WorkspaceApi["find"]>,
  ) {
    if (!workspace || !("dossier" in result.input)) return;
    setPinError("");
    try {
      if (pinned) await workspace.removeItem(pinned.item_id);
      else {
        // Les positions d’une description d’image portent sur un extrait : le serveur les recalcule.
        const positions = item.content_kind
          ? {}
          : { start: item.start, end: item.end };
        await workspace.pin({
          document_id: result.input.document,
          document_name: result.name,
          text: item.text,
          origin: "analysis",
          page: item.page,
          content_kind: item.content_kind ?? undefined,
          has_original_pdf: result.selection?.has_original_pdf,
          question: submitted,
          ...positions,
        });
      }
    } catch (error) {
      setPinError((error as Error).message);
    }
  }
  function pinControl(result: Result, item: AnalysisFinding) {
    if (!workspace || !("dossier" in result.input)) return null;
    const pinned = workspace.find(result.input.document, item.text);
    return (
      <PinButton
        pinned={pinned}
        onPin={() => void togglePin(result, item, undefined)}
        onUnpin={() => void togglePin(result, item, pinned)}
      />
    );
  }

  function openFinding(result: Result, index: number, item: AnalysisFinding) {
    onOpen({
      ...result.selection,
      dossier_id: "dossier" in result.input ? result.input.dossier : undefined,
      document_id:
        "document" in result.input
          ? result.input.document
          : `analysis-${index}`,
      name: result.name,
      page: item.page ?? 1,
      text: item.text,
      start: item.start,
      end: item.end,
      content_kind: item.content_kind ?? undefined,
    });
  }

  function findingCard(
    result: Result,
    index: number,
    item: AnalysisFinding,
    position: number,
    ref: number,
  ) {
    const related = item.relevance === "related";
    return (
      <li
        key={item.finding_id ?? `legacy-${position}`}
        className="passage analysis-finding"
      >
        <span
          className="wake-node"
          data-relevance={related ? "partial" : "direct"}
          aria-hidden="true"
        />
        <p dir="auto" className="analysis-finding-description">
          <span className="finding-ref" dir="ltr">
            [{ref}]
          </span>{" "}
          <span className="provenance">{t("Constat automatique")}</span>{" "}
          {item.description}
        </p>
        <blockquote dir="auto" className="analysis-quote">
          {item.text}
        </blockquote>
        <div className="analysis-finding-actions">
          <Button
            variant="outline"
            onClick={() => openFinding(result, index, item)}
          >
            {t("Voir dans le document")}
            {item.page && ` · p. ${item.page}`}
            {item.page_end &&
              item.page_end !== item.page &&
              `–${item.page_end}`}
            {item.content_kind && ` · ${t("Description d’image")}`}
          </Button>
          {pinControl(result, item)}
        </div>
      </li>
    );
  }

  if (!results.length) return null;
  const numbered = numberFindings(results);
  // Premier numéro [n] de chaque pièce : les cartes suivent l’ordre de numberFindings.
  const offsets = results.map((_, index) =>
    numbered.findIndex((entry) => entry.result === index),
  );
  const settled =
    !running &&
    results.every((r) => r.status === "finished" || r.status === "error");

  /** Chiffres du relevé, calculés sans Qwen. */
  function figures() {
    const direct = numbered.filter((entry) => entry.relevance === "direct");
    const pieces = new Set(direct.map((entry) => entry.result)).size;
    const related = numbered.length - direct.length;
    const empty = results.filter(
      (r) => r.status === "finished" && !r.findings.length,
    ).length;
    return (
      <small className="survey-figures">
        {direct.length} {t("constats directs dans")} {pieces} {t("pièces sur")}{" "}
        {results.length} · {related} {t("éléments connexes")} · {empty}{" "}
        {t("pièces sans constat")}
      </small>
    );
  }

  /** Synthèse rédigée de tous les constats, avec renvois cliquables. */
  function summaryBlock() {
    if (summary.status === "idle" && !(settled && !stopped && !numbered.length))
      return null;
    return (
      <div
        className="assessment survey-summary"
        aria-label={t("Synthèse des constats (analyse automatique)")}
      >
        <span className="provenance">
          {t("Synthèse des constats (analyse automatique)")}
        </span>
        {summary.status === "loading" && (
          <p role="status" className="analysis-phase">
            <LoaderCircle size={14} className="spin" aria-hidden="true" />
            {t("Synthèse en cours…")}
          </p>
        )}
        {summary.status === "error" && (
          <p role="status" className="analysis-note">
            {t(
              "Synthèse indisponible. Les constats restent affichés ci-dessous.",
            )}
          </p>
        )}
        {summary.status === "idle" && (
          <p dir="auto">{t("Aucun constat relevé")}</p>
        )}
        {summary.status === "done" &&
          summary.sentences.map((sentence, index) => (
            <p key={index} dir="auto">
              {sentence.text}{" "}
              {sentence.refs.map((ref) => {
                const entry = numbered[ref - 1];
                return entry ? (
                  <Button
                    key={ref}
                    variant="ghost"
                    className="citation"
                    onClick={() =>
                      openFinding(
                        results[entry.result],
                        entry.result,
                        entry.item,
                      )
                    }
                    aria-label={`${t("Consulter le constat")} ${ref}`}
                  >
                    [{ref}]
                  </Button>
                ) : null;
              })}
            </p>
          ))}
        {figures()}
        {summary.status === "done" && summary.steps > 1 && (
          <small>
            {t("Synthèse cumulative des")} {summary.total}{" "}
            {t("constats, en")} {summary.steps} {t("lots successifs")}
          </small>
        )}
        {summary.status === "done" && (
          <small>
            {t(
              "Vérifiez chaque constat cité : cette synthèse peut omettre ou mal relier des éléments.",
            )}
          </small>
        )}
      </div>
    );
  }
  return (
    <section className="analysis-results">
      <h2 dir="auto" className="analysis-results-title">
        {submitted}
      </h2>
      <p className="notice">
        {t(
          "Les constats sont rédigés par l’analyse automatique. Vérifiez chacun dans sa source : une omission reste possible.",
        )}
      </p>
      {stopped && (
        <p role="status" className="processing-note">
          {t("Analyse arrêtée")}
        </p>
      )}
      {pinError && (
        <p role="alert" className="error-message">
          {t(pinError)}
        </p>
      )}
      {summaryBlock()}
      {results.map((result, index) => {
        const { direct, related } = splitFindings(result);
        const first = offsets[index];
        const finished = result.status === "finished";
        const unread =
          result.documentSections > 0 && result.read < result.documentSections;
        const interrupted =
          result.interrupted &&
          (result.status === "running" || result.status === "waiting");
        const live = result.status === "running" && !result.interrupted;
        return (
          <section
            key={index}
            className="analysis-piece"
            data-status={interrupted ? "interrupted" : result.status}
          >
            <header className="analysis-piece-head">
              <h3 dir="auto">{result.name}</h3>
              <p role="status" className="analysis-phase">
                {live && (
                  <LoaderCircle size={14} className="spin" aria-hidden="true" />
                )}
                {finished && <CheckCircle2 size={14} aria-hidden="true" />}
                {result.status === "error" && (
                  <AlertCircle size={14} aria-hidden="true" />
                )}
                {(result.status === "waiting" || interrupted) && (
                  <CircleDashed size={14} aria-hidden="true" />
                )}
                {interrupted && t("Interrompu")}
                {result.status === "waiting" &&
                  !result.interrupted &&
                  t("En attente")}
                {live &&
                  (result.review ? (
                    <>
                      {t("Vérification des constats…")} {result.review.checked}/
                      {result.review.total}
                    </>
                  ) : (
                    t("Analyse en cours…")
                  ))}
              </p>
            </header>
            {result.documentSections > 0 && (
              <div className="analysis-coverage">
                <progress
                  value={result.read}
                  max={result.documentSections}
                  aria-label={t("sections lues sur")}
                />
                <p>
                  <strong>
                    {result.read} {t("sections lues sur")}{" "}
                    {result.documentSections}
                  </strong>
                  {result.failed > 0 && (
                    <span className="analysis-warn">
                      {" "}
                      · {t("Sections en erreur")} {result.failed}
                    </span>
                  )}
                  {result.rejectedCitations > 0 && (
                    <span className="analysis-warn">
                      {" "}
                      · {t("Citations non localisées")}{" "}
                      {result.rejectedCitations}
                    </span>
                  )}
                </p>
              </div>
            )}
            {result.error && (
              <p role="alert" className="error-message">
                {result.error}
              </p>
            )}
            {finished && (unread || result.rejectedCitations > 0) && (
              <p className="notice notice-warning">{t("Analyse incomplète")}</p>
            )}
            {!running &&
              unread &&
              result.revision &&
              result.status !== "waiting" && (
                <div className="analysis-finding-actions">
                  <Button variant="outline" onClick={() => onResume(index)}>
                    {t("Reprendre le relevé")}
                  </Button>
                </div>
              )}
            {finished &&
              !unread &&
              !result.rejectedCitations &&
              !result.findings.length && (
                <p className="empty-state analysis-empty">
                  {t("Aucun constat relevé")}
                </p>
              )}
            {finished && !direct.length && related.length > 0 && (
              <p className="analysis-note">
                {t(
                  "Aucun constat ne répond directement à la question : voir les éléments connexes.",
                )}
              </p>
            )}
            {direct.length > 0 && (
              <ol className="wake analysis-wake">
                {direct.map((item, position) =>
                  findingCard(
                    result,
                    index,
                    item,
                    position,
                    first + position + 1,
                  ),
                )}
              </ol>
            )}
            {related.length > 0 && (
              <details className="analysis-related">
                <summary>
                  {t("Éléments connexes")}{" "}
                  <span className="analysis-count">{related.length}</span>
                </summary>
                <p className="analysis-note">
                  {t(
                    "Exacts selon leur citation, ils ne remplissent pas toutes les conditions de la question.",
                  )}
                </p>
                <ol className="wake wake-flat analysis-wake">
                  {related.map((item, position) =>
                    findingCard(
                      result,
                      index,
                      item,
                      direct.length + position,
                      first + direct.length + position + 1,
                    ),
                  )}
                </ol>
              </details>
            )}
          </section>
        );
      })}
    </section>
  );
}
