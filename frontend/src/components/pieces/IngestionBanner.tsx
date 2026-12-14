import { useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  FolderUp,
  LoaderCircle,
  Plus,
} from "lucide-react";
import { api } from "../../api/client";
import { useLanguage } from "../../i18n";
import type { ImportReport, Ingestion, SourceDocument } from "../../types";
import { Button } from "../ui/button";
import { duration } from "./pieceModel";

interface Props {
  dossier: string;
  documents: SourceDocument[];
  archived: boolean;
  onImport: () => void;
  onImportFolder: () => void;
  /** Filtre l’arborescence sur les pièces à régler. */
  onShowAttention: () => void;
  onOpenPiece: (documentId: string) => void;
}

/** Bandeau d’ingestion : avancement global, OCR en cours avec estimation, bilan du dernier import. */
export function IngestionBanner({
  dossier,
  documents,
  archived,
  onImport,
  onImportFolder,
  onShowAttention,
  onOpenPiece,
}: Props) {
  const { t } = useLanguage();
  const [state, setState] = useState<Ingestion | null>(null);
  const [report, setReport] = useState<ImportReport | null>(null);
  // Recalculé quand une pièce change d’état ou d’étape (la liste est interrogée toutes les 2,5 s).
  const signature = documents
    .map((d) => `${d.document_id}:${d.status}:${d.job?.stage ?? ""}`)
    .join("|");
  useEffect(() => {
    let live = true;
    api
      .ingestion(dossier)
      .then((value) => live && setState(value))
      .catch(() => live && setState(null));
    return () => {
      live = false;
    };
  }, [dossier, signature]);
  useEffect(() => {
    let live = true;
    api
      .importReports(dossier)
      .then((reports) => live && setReport(reports[0] ?? null))
      .catch(() => live && setReport(null));
    return () => {
      live = false;
    };
  }, [dossier, documents.length]);

  const skipped = report ? report.ignored.length + report.duplicates.length : 0;
  return (
    <section className="ingestion-banner" aria-label={t("État de l’ingestion")}>
      <div className="ingestion-figures">
        {state && (
          <>
            <span className="ingestion-figure" data-tone="done">
              <CheckCircle2 size={15} aria-hidden="true" />
              {state.ready} {t("prête(s)")}
            </span>
            {state.ocr && (
              <button
                type="button"
                className="ingestion-figure link-button"
                data-tone="running"
                onClick={() => onOpenPiece(state.ocr!.document_id)}
              >
                <LoaderCircle size={15} className="spin" aria-hidden="true" />
                {t("OCR en cours :")} <bdi>{state.ocr.name}</bdi>, {t("page")}{" "}
                {state.ocr.page}/{state.ocr.pages}
              </button>
            )}
            {state.eta_seconds !== null && (
              <span className="ingestion-figure" data-tone="running">
                <Clock size={15} aria-hidden="true" />
                {t("OCR restant :")} {state.ocr_pages_left}{" "}
                {t(state.ocr_pages_left > 1 ? "pages" : "page")}, ≈{" "}
                {duration(state.eta_seconds)}
              </span>
            )}
            {state.audio_running && (
              <button
                type="button"
                className="ingestion-figure link-button"
                data-tone="running"
                onClick={() => onOpenPiece(state.audio_running!.document_id)}
              >
                <LoaderCircle size={15} className="spin" aria-hidden="true" />
                {t(state.audio_running.stage)} · <bdi>{state.audio_running.name}</bdi>
              </button>
            )}
            {state.waiting_index + state.waiting_ocr + state.waiting_audio > 0 && (
              <span className="ingestion-figure">
                {state.waiting_index + state.waiting_ocr + state.waiting_audio} {t("en attente")}
              </span>
            )}
            {state.attention > 0 && (
              <button
                type="button"
                className="ingestion-figure link-button"
                data-tone="warning"
                onClick={onShowAttention}
              >
                <AlertTriangle size={15} aria-hidden="true" />
                {state.attention} {t("à régler")}
              </button>
            )}
          </>
        )}
        {skipped > 0 && report && (
          <details className="ingestion-report">
            <summary>
              {skipped} {t("fichier(s) non importé(s) au dernier import")}
            </summary>
            <p className="muted">
              <bdi>{report.root}</bdi> ·{" "}
              {new Date(report.created_at).toLocaleString()}
            </p>
            <ul>
              {report.ignored.map((item) => (
                <li key={"i" + item.path}>
                  <bdi>{item.path}</bdi> — {t(item.reason)}
                </li>
              ))}
              {report.duplicates.map((item) => (
                <li key={"d" + item.path}>
                  <bdi>{item.path}</bdi> —{" "}
                  {t("doublon d’une pièce déjà présente")}{" "}
                  <button
                    type="button"
                    className="link-button"
                    onClick={() => onOpenPiece(item.document_id)}
                  >
                    {t("Voir la pièce")}
                  </button>
                </li>
              ))}
            </ul>
          </details>
        )}
      </div>
      {!archived && (
        <div className="ingestion-actions">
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
    </section>
  );
}
