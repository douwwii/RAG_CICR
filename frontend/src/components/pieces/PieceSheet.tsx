import { useEffect, type ReactNode } from "react";
import { ChevronDown, ChevronUp } from "lucide-react";
import { useLanguage } from "../../i18n";
import type { SourceDocument } from "../../types";
import { Button } from "../ui/button";
import { statusText } from "./pieceModel";
import { RowMenu, type MenuAction } from "./RowMenu";
import type { PieceView } from "./usePieceRoute";

const VIEWS: { id: PieceView; label: string }[] = [
  { id: "resume", label: "Résumé" },
  { id: "pages", label: "Pages" },
  { id: "audio", label: "Transcription" },
  { id: "images", label: "Images" },
  { id: "liens", label: "Liens" },
];

/** Fiche d’une pièce : en-tête, navigation dans l’ordre de l’arbre et onglets. */
export function PieceSheet({
  document: doc,
  ordered,
  actions,
  view,
  onView,
  onNavigate,
  tabs,
}: {
  document: SourceDocument;
  /** Pièces dans l’ordre de l’arbre filtré, pour précédente et suivante. */
  ordered: SourceDocument[];
  actions: MenuAction[];
  view: PieceView;
  onView: (view: PieceView) => void;
  onNavigate: (doc: SourceDocument) => void;
  /** Contenu de chaque onglet ; un onglet absent n’est pas proposé. */
  tabs: Partial<Record<PieceView, ReactNode>>;
}) {
  const { t } = useLanguage();
  const index = ordered.findIndex((d) => d.document_id === doc.document_id);
  const previous = index > 0 ? ordered[index - 1] : null;
  const next =
    index >= 0 && index < ordered.length - 1 ? ordered[index + 1] : null;
  const available = VIEWS.filter((v) => tabs[v.id] !== undefined);
  const shown = tabs[view] !== undefined ? view : "resume";

  useEffect(() => {
    function key(event: KeyboardEvent) {
      if (!event.altKey || event.ctrlKey || event.metaKey) return;
      const target =
        event.key === "ArrowUp"
          ? previous
          : event.key === "ArrowDown"
            ? next
            : null;
      if (!target) return;
      event.preventDefault();
      onNavigate(target);
    }
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [previous, next, onNavigate]);

  return (
    <article className="piece-sheet" aria-labelledby="piece-sheet-title">
      <header className="piece-sheet-head">
        <div className="piece-sheet-title">
          <h2 id="piece-sheet-title" dir="auto">
            {doc.name}
          </h2>
          <p className="muted">
            {doc.folder ? <bdi>{doc.folder}</bdi> : t("Racine du dossier")} ·{" "}
            {t(statusText[doc.status])}
            {doc.unreviewed_pages ? (
              <span className="piece-unreviewed"> · {t("OCR non relu")}</span>
            ) : null}
            {doc.audio_unreviewed && (
              <span className="piece-unreviewed"> · {t("Transcription non relue")}</span>
            )}
          </p>
        </div>
        <div className="piece-sheet-nav">
          <Button
            type="button"
            variant="ghost"
            size="icon"
            disabled={!previous}
            onClick={() => previous && onNavigate(previous)}
            aria-label={t("Pièce précédente")}
            title={`${t("Pièce précédente")} (Alt+↑)`}
          >
            <ChevronUp size={16} aria-hidden="true" />
          </Button>
          <span className="muted">
            {index >= 0 ? `${index + 1}/${ordered.length}` : ""}
          </span>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            disabled={!next}
            onClick={() => next && onNavigate(next)}
            aria-label={t("Pièce suivante")}
            title={`${t("Pièce suivante")} (Alt+↓)`}
          >
            <ChevronDown size={16} aria-hidden="true" />
          </Button>
          {actions.length > 0 && <RowMenu label={doc.name} actions={actions} />}
        </div>
      </header>
      <div
        className="piece-sheet-tabs"
        role="tablist"
        aria-label={t("Vues de la pièce")}
      >
        {available.map((v) => (
          <button
            key={v.id}
            type="button"
            role="tab"
            id={`piece-tab-${v.id}`}
            aria-selected={shown === v.id}
            aria-controls="piece-sheet-panel"
            onClick={() => onView(v.id)}
          >
            {t(v.id === "pages" && !doc.has_pdf ? "Texte" : v.label)}
          </button>
        ))}
      </div>
      <div
        id="piece-sheet-panel"
        role="tabpanel"
        aria-labelledby={`piece-tab-${shown}`}
        className="piece-sheet-panel"
      >
        {tabs[shown]}
      </div>
    </article>
  );
}
