import {
  Suspense,
  lazy,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import { Check, RefreshCw, RotateCcw, Upload } from "lucide-react";
import { api } from "../../api/client";
import { useLanguage } from "../../i18n";
import type { PiecePage, SourceDocument } from "../../types";
import { Button } from "../ui/button";
import { busy } from "./pieceModel";

const PdfPage = lazy(() => import("../PdfPage"));
const PageThumbs = lazy(() => import("./PageThumbs"));

const SAVE_DELAY = 800;
/** « page » : la page entière tient dans la hauteur visible ; sinon, multiple de la largeur de colonne. */
type Zoom = "page" | 1 | 1.5 | 2;
const ZOOMS: { value: Zoom; label: string }[] = [
  { value: "page", label: "Page entière" },
  { value: 1, label: "Largeur" },
  { value: 1.5, label: "150 %" },
  { value: 2, label: "200 %" },
];
/** Hauteur réservée hors de la page : barre haute, barre de pages et marges. */
const PAGE_MARGIN = 150;

/** Hauteur de fenêtre, suivie au redimensionnement. */
function useViewportHeight() {
  const [height, setHeight] = useState(() => window.innerHeight);
  useEffect(() => {
    const update = () => setHeight(window.innerHeight);
    window.addEventListener("resize", update);
    return () => window.removeEventListener("resize", update);
  }, []);
  return height;
}

type Fields = { transcription: string; image_description: string };

const publishedFields = (entry: PiecePage): Fields => ({
  transcription: entry.transcription ?? entry.text,
  image_description: entry.image_description ?? "",
});
const currentFields = (entry: PiecePage): Fields =>
  entry.draft ?? publishedFields(entry);

/**
 * Pages d’une pièce PDF et brouillons de correction, partagés par les onglets Pages et Images.
 * Un nouvel appel recharge la liste ; tant qu’une page est relue par Qwen, elle est interrogée toutes les 3 s.
 */
export function usePiecePages(dossier: string, doc: SourceDocument) {
  const [pages, setPages] = useState<PiecePage[] | null>(null);
  const [error, setError] = useState("");
  const id = doc.document_id;
  // Pièce affichée : une réponse ou un enregistrement tardif d’une autre pièce est ignoré.
  const current = useRef(id);
  current.current = id;
  const load = useCallback(
    () =>
      api.pages(dossier, id).then(
        (list) => {
          if (current.current !== id) return;
          setPages(list);
          setError("");
        },
        (e: Error) => current.current === id && setError(e.message),
      ),
    [dossier, id],
  );
  useEffect(() => {
    setPages(null);
    void load();
  }, [load, doc.status]);
  const retrying = pages?.some((p) => p.retrying) ?? false;
  useEffect(() => {
    if (!retrying) return;
    const timer = setInterval(() => void load(), 3000);
    return () => clearInterval(timer);
  }, [retrying, load]);
  const replace = useCallback(
    (entry: PiecePage) => {
      if (current.current !== id) return;
      setPages(
        (old) => old?.map((p) => (p.page === entry.page ? entry : p)) ?? old,
      );
    },
    [id],
  );
  return { pages, error, load, replace };
}

/** Brouillon d’une page : enregistré 800 ms après la dernière frappe et en quittant la page. */
export function usePageDraft(
  dossier: string,
  doc: SourceDocument,
  entry: PiecePage,
  onSaved: (entry: PiecePage) => void,
) {
  const [fields, setFields] = useState<Fields>(() => currentFields(entry));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef<Fields | null>(null);
  const timer = useRef<number | undefined>(undefined);
  const saved = useRef(onSaved);
  saved.current = onSaved;

  const flush = useCallback(() => {
    window.clearTimeout(timer.current);
    const body = pending.current;
    if (!body) return Promise.resolve();
    pending.current = null;
    setSaving(true);
    return api
      .editPage(dossier, doc.document_id, entry.page, body)
      .then(
        (next) => {
          saved.current(next);
          setError("");
        },
        (e: Error) => setError(e.message),
      )
      .finally(() => setSaving(false));
  }, [dossier, doc.document_id, entry.page]);

  useEffect(() => () => void flush(), [flush]);

  function change(patch: Partial<Fields>) {
    setFields((old) => {
      const next = { ...old, ...patch };
      pending.current = next;
      return next;
    });
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => void flush(), SAVE_DELAY);
  }
  function reset(next: Fields) {
    window.clearTimeout(timer.current);
    pending.current = null;
    setFields(next);
  }
  return { fields, change, reset, flush, saving, error, setError };
}

function OcrEditor({
  dossier,
  doc,
  entry,
  locked,
  onSaved,
  onChanged,
  onRetry,
}: {
  dossier: string;
  doc: SourceDocument;
  entry: PiecePage;
  locked: boolean;
  onSaved: (entry: PiecePage) => void;
  onChanged: () => void;
  onRetry: () => void;
}) {
  const { t } = useLanguage();
  const draft = usePageDraft(dossier, doc, entry, onSaved);
  const dirty = !!entry.draft || draft.saving;

  async function toggleReviewed() {
    await draft.flush();
    try {
      onSaved(
        await api.editPage(dossier, doc.document_id, entry.page, {
          reviewed: !entry.reviewed,
        }),
      );
      onChanged();
    } catch (e) {
      draft.setError((e as Error).message);
    }
  }
  async function retry() {
    await draft.flush();
    try {
      await api.retryPage(dossier, doc.document_id, entry.page);
      onRetry();
    } catch (e) {
      draft.setError((e as Error).message);
    }
  }
  async function cancel() {
    const original = publishedFields(entry);
    draft.reset(original);
    try {
      onSaved(
        await api.editPage(dossier, doc.document_id, entry.page, original),
      );
    } catch (e) {
      draft.setError((e as Error).message);
    }
  }

  const disabled = locked || !!entry.retrying;
  return (
    <div className="page-editor">
      <div className="page-editor-head">
        <span
          className={
            entry.reviewed
              ? "page-status page-reviewed"
              : "page-status piece-unreviewed"
          }
        >
          {entry.reviewed ? t("OCR relu") : t("OCR non relu")}
        </span>
        {entry.retrying && (
          <span className="muted">{t("Qwen relit cette page…")}</span>
        )}
        {draft.saving ? (
          <span className="muted">{t("Enregistrement…")}</span>
        ) : entry.draft ? (
          <span className="muted">
            {t("Correction enregistrée, pas encore publiée")}
          </span>
        ) : null}
      </div>
      <label className="field">
        <span>{t("Transcription")}</span>
        <textarea
          dir="auto"
          rows={14}
          value={draft.fields.transcription}
          disabled={disabled}
          onChange={(e) => draft.change({ transcription: e.target.value })}
        />
      </label>
      <label className="field">
        <span>{t("Description des images")}</span>
        <textarea
          dir="auto"
          rows={3}
          maxLength={2000}
          value={draft.fields.image_description}
          disabled={disabled}
          placeholder={t("Aucune image décrite sur cette page.")}
          onChange={(e) => draft.change({ image_description: e.target.value })}
        />
      </label>
      {entry.observations ? (
        <details className="page-observations">
          <summary>{t("Observations du modèle")}</summary>
          <p dir="auto">{entry.observations}</p>
        </details>
      ) : null}
      {entry.error && <p className="error-message">{t(entry.error)}</p>}
      {draft.error && <p className="error-message">{t(draft.error)}</p>}
      <div className="page-editor-actions">
        <Button
          type="button"
          variant={entry.reviewed ? "ghost" : "default"}
          disabled={disabled}
          onClick={() => void toggleReviewed()}
          aria-pressed={!!entry.reviewed}
        >
          <Check size={15} aria-hidden="true" />
          {t("Page relue")}
        </Button>
        <Button
          type="button"
          variant="ghost"
          disabled={disabled}
          onClick={() => void retry()}
        >
          <RefreshCw size={15} aria-hidden="true" />
          {t("Relire cette page")}
        </Button>
        <Button
          type="button"
          variant="ghost"
          disabled={disabled || !dirty}
          onClick={() => void cancel()}
        >
          <RotateCcw size={15} aria-hidden="true" />
          {t("Annuler mes modifications")}
        </Button>
      </div>
    </div>
  );
}

/** Mesure la largeur disponible d’un élément pour y ajuster la page PDF. */
function useWidth() {
  const [width, setWidth] = useState(480);
  const observer = useRef<ResizeObserver | null>(null);
  const ref = useCallback((node: HTMLDivElement | null) => {
    observer.current?.disconnect();
    observer.current = null;
    if (!node) return;
    observer.current = new ResizeObserver(([item]) =>
      setWidth(Math.max(240, Math.floor(item.contentRect.width))),
    );
    observer.current.observe(node);
  }, []);
  return { ref, width };
}

function TextPiece({ dossier, doc }: { dossier: string; doc: SourceDocument }) {
  const { t } = useLanguage();
  const [text, setText] = useState<string | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    setText(null);
    api.source(dossier, doc.document_id, controller.signal).then(
      (source) => setText(source.text ?? ""),
      (e: Error) => !controller.signal.aborted && setError(e.message),
    );
    return () => controller.abort();
  }, [dossier, doc.document_id]);
  if (error) return <p className="error-message">{t(error)}</p>;
  if (text === null) return <p className="muted">{t("Chargement…")}</p>;
  return (
    <div className="page-text page-text-only" dir="auto">
      {text || t("Cette pièce ne contient pas de texte.")}
    </div>
  );
}

/** Onglet « Pages » : original et texte côte à côte, correction de l’OCR page par page. */
export function PagesTab({
  dossier,
  document: doc,
  page,
  readOnly,
  onPage,
  onChanged,
}: {
  dossier: string;
  document: SourceDocument;
  page: number | null;
  readOnly: boolean;
  onPage: (page: number) => void;
  onChanged: () => Promise<void> | void;
}) {
  const { t } = useLanguage();
  const { pages, error, load, replace } = usePiecePages(dossier, doc);
  const [zoom, setZoom] = useState<Zoom>("page");
  // Proportions de la page affichée (largeur / hauteur), A4 tant qu’elle n’est pas chargée.
  const [ratio, setRatio] = useState(1 / Math.SQRT2);
  const viewport = useViewportHeight();
  // À l’ouverture d’une pièce, la barre de pages vient sous la barre haute : la page entière est visible.
  const placed = useRef<string | null>(null);
  const toolbar = useCallback(
    (node: HTMLDivElement | null) => {
      if (!node || placed.current === doc.document_id) return;
      placed.current = doc.document_id;
      node.scrollIntoView({ block: "start" });
    },
    [doc.document_id],
  );
  const [pdfError, setPdfError] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [notice, setNotice] = useState("");
  const [publishError, setPublishError] = useState("");
  const { ref, width } = useWidth();

  if (!doc.has_pdf) return <TextPiece dossier={dossier} doc={doc} />;
  if (error) return <p className="error-message">{t(error)}</p>;
  if (!pages) return <p className="muted">{t("Chargement…")}</p>;
  if (!pages.length)
    return (
      <p className="muted">
        {t("Les pages de cette pièce ne sont pas encore disponibles.")}
      </p>
    );

  const entry = pages.find((p) => p.page === page) ?? pages[0];
  const index = pages.indexOf(entry);
  const drafts = pages.filter((p) => p.draft).length;
  const locked = readOnly || busy(doc);

  async function publish() {
    setPublishing(true);
    setPublishError("");
    try {
      await api.publishDrafts(dossier, doc.document_id);
      setNotice(t("La pièce sort de la recherche le temps de la mise à jour."));
      await onChanged();
    } catch (e) {
      setPublishError((e as Error).message);
    } finally {
      setPublishing(false);
    }
  }

  return (
    <div className="pages-tab">
      {drafts > 0 && !readOnly && (
        <div className="pages-publish notice">
          <span>
            {drafts} {t("page(s) corrigée(s) non publiée(s)")}
          </span>
          <Button
            type="button"
            onClick={() => void publish()}
            disabled={publishing || busy(doc)}
          >
            <Upload size={15} aria-hidden="true" />
            {t("Mettre à jour la recherche")}
          </Button>
        </div>
      )}
      {notice && (
        <p className="notice" role="status">
          {notice}
        </p>
      )}
      {publishError && <p className="error-message">{t(publishError)}</p>}
      {busy(doc) && (
        <p className="muted">
          {t(
            "La pièce est en cours de traitement : la correction reprendra ensuite.",
          )}
        </p>
      )}
      <Suspense fallback={null}>
        <PageThumbs
          file={api.file(dossier, doc.document_id)}
          pages={pages}
          current={entry.page}
          onSelect={onPage}
        />
      </Suspense>
      <div className="pages-toolbar" ref={toolbar}>
        <Button
          type="button"
          variant="ghost"
          disabled={index <= 0}
          onClick={() => onPage(pages[index - 1].page)}
        >
          {t("Page précédente")}
        </Button>
        <span className="muted">
          {t("Page")} {entry.page}/{pages[pages.length - 1].page}
        </span>
        <Button
          type="button"
          variant="ghost"
          disabled={index >= pages.length - 1}
          onClick={() => onPage(pages[index + 1].page)}
        >
          {t("Page suivante")}
        </Button>
        <span className="pages-zoom" role="group" aria-label={t("Zoom")}>
          {ZOOMS.map((z) => (
            <button
              key={z.label}
              type="button"
              aria-pressed={zoom === z.value}
              onClick={() => setZoom(z.value)}
            >
              {t(z.label)}
            </button>
          ))}
        </span>
      </div>
      <div className="pages-columns">
        <div className="pages-original" ref={ref}>
          {pdfError ? (
            <p className="error-message">
              {t(
                "Impossible de lire ce PDF. Vous pouvez essayer de l’ouvrir dans un nouvel onglet.",
              )}
            </p>
          ) : (
            <Suspense
              fallback={<p className="muted">{t("Chargement du PDF…")}</p>}
            >
              <PdfPage
                file={api.file(dossier, doc.document_id)}
                page={entry.page}
                width={
                  zoom === "page"
                    ? Math.min(width, Math.max(240, viewport - PAGE_MARGIN) * ratio)
                    : width * zoom
                }
                onLoad={() => undefined}
                onText={() => undefined}
                onError={() => setPdfError(true)}
                onSize={(w, h) => h > 0 && setRatio(w / h)}
              />
            </Suspense>
          )}
        </div>
        <div className="pages-text">
          {entry.origin === "ocr" ? (
            <OcrEditor
              key={`${doc.document_id}:${entry.page}:${entry.retrying ? "r" : ""}`}
              dossier={dossier}
              doc={doc}
              entry={entry}
              locked={locked}
              onSaved={replace}
              onChanged={() => void onChanged()}
              onRetry={() => void load()}
            />
          ) : (
            <>
              <p className="page-status muted">
                {t("Texte numérique, tel qu’extrait du PDF")}
              </p>
              <div className="page-text" dir="auto">
                {entry.text || t("Aucun texte sur cette page.")}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
