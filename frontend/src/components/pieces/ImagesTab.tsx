import { Suspense, lazy } from "react";
import { api } from "../../api/client";
import { useLanguage } from "../../i18n";
import type { PiecePage, SourceDocument } from "../../types";
import { Button } from "../ui/button";
import { busy } from "./pieceModel";
import { usePageDraft, usePiecePages } from "./PagesTab";

const PdfPage = lazy(() => import("../PdfPage"));

const description = (entry: PiecePage) =>
  entry.draft ? entry.draft.image_description : (entry.image_description ?? "");

function ImageCard({
  dossier,
  doc,
  entry,
  locked,
  onSaved,
  onOpenPage,
}: {
  dossier: string;
  doc: SourceDocument;
  entry: PiecePage;
  locked: boolean;
  onSaved: (entry: PiecePage) => void;
  onOpenPage: (page: number) => void;
}) {
  const { t } = useLanguage();
  const draft = usePageDraft(dossier, doc, entry, onSaved);
  return (
    <li className="image-card">
      <button
        type="button"
        className="image-card-thumb"
        onClick={() => onOpenPage(entry.page)}
        aria-label={`${t("Ouvrir la page")} ${entry.page}`}
      >
        <Suspense fallback={null}>
          <PdfPage
            file={api.file(dossier, doc.document_id)}
            page={entry.page}
            width={160}
            onLoad={() => undefined}
            onText={() => undefined}
            onError={() => undefined}
          />
        </Suspense>
      </button>
      <label className="field">
        <span>
          {t("Page")} {entry.page}
          {entry.draft ? (
            <span className="muted">
              {" "}
              · {t("Correction enregistrée, pas encore publiée")}
            </span>
          ) : null}
        </span>
        <textarea
          dir="auto"
          rows={4}
          maxLength={2000}
          value={draft.fields.image_description}
          disabled={locked || !!entry.retrying}
          onChange={(e) => draft.change({ image_description: e.target.value })}
        />
      </label>
      {draft.error && <p className="error-message">{t(draft.error)}</p>}
    </li>
  );
}

/** Onglet « Images » : descriptions des photos et illustrations rédigées par Qwen, modifiables. */
export function ImagesTab({
  dossier,
  document: doc,
  readOnly,
  onOpenPage,
}: {
  dossier: string;
  document: SourceDocument;
  readOnly: boolean;
  onOpenPage: (page: number) => void;
}) {
  const { t } = useLanguage();
  const { pages, error, replace } = usePiecePages(dossier, doc);
  if (error) return <p className="error-message">{t(error)}</p>;
  if (!pages) return <p className="muted">{t("Chargement…")}</p>;
  const images = pages.filter(
    (p) => p.origin === "ocr" && description(p).trim(),
  );
  if (!images.length)
    return (
      <p className="muted">{t("Aucune image décrite dans cette pièce.")}</p>
    );
  return (
    <div className="images-tab">
      <p className="muted">
        {t(
          "Les corrections s’ajoutent à celles de l’onglet Pages et se publient avec « Mettre à jour la recherche ».",
        )}
      </p>
      <ul className="image-cards">
        {images.map((entry) => (
          <ImageCard
            key={`${entry.page}:${entry.retrying ? "r" : ""}`}
            dossier={dossier}
            doc={doc}
            entry={entry}
            locked={readOnly || busy(doc)}
            onSaved={replace}
            onOpenPage={onOpenPage}
          />
        ))}
      </ul>
      {images.some((p) => p.draft) && !readOnly && (
        <Button
          type="button"
          variant="ghost"
          onClick={() => onOpenPage(images.find((p) => p.draft)!.page)}
        >
          {t("Voir les corrections dans l’onglet Pages")}
        </Button>
      )}
    </div>
  );
}
