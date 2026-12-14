import { useLanguage } from "../i18n";
import { lazy, Suspense, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import {
  ArrowUpRight,
  ChevronLeft,
  ChevronRight,
  LoaderCircle,
  Maximize2,
  Minimize2,
  Minus,
  PanelRight,
  Plus,
  Pin,
  X,
} from "lucide-react";
import { api } from "../api/client";
import type { DocumentLanguage, Selection, Source, WorkspacePin } from "../types";
import { Button } from "./ui/button";
import { ExcerptText, ExcerptTranslations } from "./ExcerptTranslations";
import { AudioPlayer } from "./AudioPlayer";
const PdfPage = lazy(() => import("./PdfPage"));

// L’API compte les points de code Unicode, String.slice utilise des unités UTF-16.
function locateExcerpt(text: string, selection: Selection | null) {
  if (!selection?.text || selection.content_kind === "image_description") return null;
  const { start, end } = selection;
  if (start === undefined || end === undefined || start < 0 ||
      end - start !== Array.from(selection.text).length) return null;
  let index = 0;
  let offset = 0;
  for (const point of text) {
    if (index === start) break;
    offset += point.length;
    index++;
  }
  if (index !== start || !text.startsWith(selection.text, offset)) return null;
  return { before: text.slice(0, offset), quote: selection.text, after: text.slice(offset + selection.text.length) };
}

function revealExcerpt(mark: HTMLElement | null) {
  const panel = mark?.closest(".source-content");
  if (mark && panel) {
    panel.scrollTop += mark.getBoundingClientRect().top - panel.getBoundingClientRect().top - panel.clientHeight / 3;
  }
}

export function SourceViewer({
  dossier,
  documentLanguage,
  selection,
  marks,
  onClose,
  pinning,
  onOpenPiece,
}: {
  dossier: string;
  documentLanguage?: DocumentLanguage | null;
  selection: Selection | null;
  /** Pages de la pièce qui portent un passage de la recherche en cours. */
  marks?: number[];
  onClose: () => void;
  /** Épinglage depuis le lecteur, seulement pour une pièce du dossier actif non archivé. */
  pinning?: {
    isPinned: (text: string) => boolean;
    pin: (values: Omit<WorkspacePin, "origin">) => Promise<void>;
  };
  /** Ouvre la fiche de la pièce dans l’onglet Pièces, à la page lue ; absent pour une pièce d’un autre dossier. */
  onOpenPiece?: (documentId: string, page: number, audio: boolean) => void;
}) {
  const { t } = useLanguage();
  const excerpt = selection?.text;
  const [expanded, setExpanded] = useState(false);
  const [compact, setCompact] = useState(() => window.matchMedia("(max-width: 1100px)").matches);
  const dialog = useRef<HTMLDialogElement>(null);
  const expandButton = useRef<HTMLButtonElement>(null);
  const modal = Boolean(selection && (expanded || compact));
  useEffect(() => {
    const media = window.matchMedia("(max-width: 1100px)");
    const update = () => setCompact(media.matches);
    media.addEventListener("change", update);
    update();
    return () => media.removeEventListener("change", update);
  }, []);
  useLayoutEffect(() => {
    if (!modal || !dialog.current) return;
    const element = dialog.current;
    element.showModal();
    return () => {
      element.close();
      // Le bouton du panneau intégré est recréé en quittant le plein écran.
      if (expanded) requestAnimationFrame(() => expandButton.current?.focus());
    };
  }, [modal, expanded]);
  const [localPdf, setLocalPdf] = useState<{ file: File; url: string } | null>(null);
  const pdfFile = selection?.local?.pdf;
  const pdfUrl = pdfFile && localPdf?.file === pdfFile ? localPdf.url : undefined;
  useEffect(() => {
    if (!pdfFile) {
      setLocalPdf(null);
      return;
    }
    const url = URL.createObjectURL(pdfFile);
    setLocalPdf({ file: pdfFile, url });
    return () => URL.revokeObjectURL(url);
  }, [pdfFile]);
  const [source, setSource] = useState<Source | null>(null);
  const highlight = useMemo(() => source?.kind === "text" ? locateExcerpt(source.text ?? "", selection) : null,
    [source, selection]);
  const audioStart = useMemo(() => {
    if (!source?.audio || !selection) return undefined;
    if (selection.audio_ms !== undefined) return selection.audio_ms;
    const text = source.text ?? "";
    let position = highlight ? selection.start : undefined;
    if (position === undefined && selection.text) {
      const found = text.indexOf(selection.text);
      if (found >= 0 && text.indexOf(selection.text, found + 1) < 0) {
        position = Array.from(text.slice(0, found)).length;
      }
    }
    if (position === undefined) return undefined;
    const offset = position;
    return source.audio.cues.find((cue) => cue.end > offset)?.start_ms;
  }, [source, selection, highlight]);
  const [error, setError] = useState("");
  const [page, setPage] = useState(1);
  const [pages, setPages] = useState(0);
  const [pdfText, setPdfText] = useState<{ source: Source; page: number; text: string } | null>(null);
  const [width, setWidth] = useState(400);
  const [zoom, setZoom] = useState(1);
  const container = useRef<HTMLDivElement>(null);
  const [picked, setPicked] = useState("");
  const [pinError, setPinError] = useState("");
  // Texte sélectionné à la souris dans la pièce affichée.
  useEffect(() => {
    setPicked("");
    if (!pinning) return;
    const update = () => {
      const current = window.getSelection();
      const node = current?.anchorNode;
      const text = current?.toString().trim() ?? "";
      setPicked(node && container.current?.contains(node) && text.length >= 3 ? text.slice(0, 20000) : "");
    };
    document.addEventListener("selectionchange", update);
    return () => document.removeEventListener("selectionchange", update);
  }, [pinning ? 1 : 0, selection]);
  async function pinText(text: string, exact: boolean) {
    if (!pinning || !selection) return;
    setPinError("");
    try {
      await pinning.pin({
        document_id: selection.document_id,
        document_name: selection.name,
        text,
        page: source?.kind === "pdf" ? page : exact ? selection.page : null,
        has_original_pdf: selection.has_original_pdf,
        content_kind: exact ? selection.content_kind : undefined,
        ...(exact && selection.start !== undefined && selection.end !== undefined && !selection.content_kind
          ? { start: selection.start, end: selection.end } : {}),
      });
      if (!exact) {
        window.getSelection()?.removeAllRanges();
        setPicked("");
      }
    } catch (e) {
      setPinError((e as Error).message);
    }
  }
  const pageText = pdfText?.source === source && pdfText?.page === page ? pdfText.text : "";
  useEffect(() => {
    setExpanded(false);
    setSource(null);
    setError("");
    setPages(0);
    setPdfText(null);
    setPage(selection?.page || 1);
    setZoom(1);
    if (!selection) return;
    if (selection.local) {
      setSource(selection.local.source);
      return;
    }
    const controller = new AbortController();
    void api
      .source(dossier, selection.document_id, controller.signal, selection.has_original_pdf)
      .then((result) => {
        if (!controller.signal.aborted) setSource(result);
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(e.message);
      });
    return () => controller.abort();
  }, [dossier, selection]);
  useEffect(() => {
    if (!container.current) return;
    const observer = new ResizeObserver((entries) =>
      setWidth(Math.max(180, entries[0].contentRect.width)),
    );
    observer.observe(container.current);
    return () => observer.disconnect();
  }, [selection?.document_id, modal]);
  const className = `source-panel ${selection ? "source-open" : ""} ${expanded ? "source-expanded" : ""}`;
  const content = (
    <>
      {selection ? (
        <>
          <div className="source-heading">
            <div className="source-title">
              <h2 dir="auto">{source?.kind === "pdf" ? source.name : selection.name}</h2>
              <p>
                {source?.kind === "pdf"
                  ? t("Document original · PDF")
                  : t("Consultation de la source")}
              </p>
            </div>
            {onOpenPiece && (
              <Button
                variant="ghost"
                size="icon"
                onClick={() =>
                  onOpenPiece(
                    selection.document_id,
                    source?.kind === "pdf" ? page : selection.page,
                    !!source?.audio,
                  )
                }
                aria-label={t("Fiche de la pièce")}
                title={t("Fiche de la pièce")}
              >
                <PanelRight size={16} aria-hidden="true" />
              </Button>
            )}
            {!compact && (
              <Button
                ref={expandButton}
                variant="ghost"
                size="icon"
                onClick={() => setExpanded((v) => !v)}
                aria-label={t(expanded ? "Réduire le lecteur" : "Agrandir le lecteur")}
                title={t(expanded ? "Réduire le lecteur" : "Agrandir le lecteur")}
              >
                {expanded ? <Minimize2 size={16} aria-hidden="true" /> : <Maximize2 size={16} aria-hidden="true" />}
              </Button>
            )}
            <Button
              variant="ghost"
              size="icon"
              onClick={onClose}
              aria-label={t("Fermer la source")}
              title={t("Fermer la source")}
            >
              <X size={17} aria-hidden="true" />
            </Button>
          </div>
          {source?.audio && (
            <div className="source-audio">
              <AudioPlayer dossier={dossier} document={selection.document_id} at={audioStart} />
              {!source.audio.reviewed && (
                <span className="piece-unreviewed">{t("Transcription non relue")}</span>
              )}
            </div>
          )}
          {source?.kind === "pdf" && (
            <div className="pdf-toolbar">
              <Button
                variant="ghost"
                size="icon"
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                disabled={page <= 1}
                aria-label={t("Page précédente")}
              >
                <ChevronLeft size={17} />
              </Button>
              <span>
                {t("Page")} <strong>{page}</strong> / {pages || "…"}
              </span>
              <Button
                variant="ghost"
                size="icon"
                onClick={() => setPage((p) => Math.min(pages, p + 1))}
                disabled={!pages || page >= pages}
                aria-label={t("Page suivante")}
              >
                <ChevronRight size={17} />
              </Button>
              <Button
                variant="ghost"
                size="icon"
                onClick={() => setZoom((z) => Math.max(1, z - 0.25))}
                disabled={zoom <= 1}
                aria-label={t("Réduire le zoom")}
              >
                <Minus size={14} />
              </Button>
              <Button
                variant="ghost"
                size="icon"
                onClick={() => setZoom((z) => Math.min(2.5, z + 0.25))}
                disabled={zoom >= 2.5}
                aria-label={t("Agrandir la page")}
              >
                <Plus size={14} />
              </Button>
              <Button variant="ghost" size="icon" asChild>
                <a
                  href={selection.local ? (pdfUrl ? `${pdfUrl}#page=${page}` : undefined) : api.file(dossier, selection.document_id, page)}
                  target="_blank"
                  rel="noreferrer"
                  aria-label={t("Ouvrir le PDF dans un nouvel onglet")}
                >
                  <ArrowUpRight size={17} />
                </a>
              </Button>
            </div>
          )}
          {source?.kind === "pdf" && pages > 1 && pages <= 120 && (
            <div className="page-strip" role="group" aria-label={t("Pages du document")}>
              {Array.from({ length: pages }, (_, index) => {
                const number = index + 1;
                const marked = marks?.includes(number);
                return (
                  <button
                    key={number}
                    type="button"
                    className="page-strip-page"
                    data-marked={marked || undefined}
                    aria-current={number === page ? "page" : undefined}
                    aria-label={`${t("Page")} ${number}${marked ? `, ${t("passage retenu")}` : ""}`}
                    title={`${t("Page")} ${number}`}
                    onClick={() => setPage(number)}
                  />
                );
              })}
            </div>
          )}
          <div className="source-content" ref={container}>
            {error && (
              <div className="error-message" role="alert">
                {t(error)}
              </div>
            )}
            {!source && !error && (
              <div className="source-loading" role="status">
                <LoaderCircle className="spin" size={18} aria-hidden="true" />
                {t("Ouverture de la source…")}
              </div>
            )}
            {source?.kind === "pdf" && (!selection.local || pdfUrl) && (
              <>
                {pageText.trim() && (
                  <ExcerptTranslations
                    key={JSON.stringify([selection.document_id, page])}
                    dossier={dossier}
                    documentLanguage={documentLanguage}
                    text={pageText}
                    translateLabel={t("Traduire cette page")}
                  >
                    {(translation, controls) => controls && <div className="source-page-translation">{controls}{translation && (
                      <ExcerptText original={pageText} translation={translation} />
                    )}</div>}
                  </ExcerptTranslations>
                )}
                <Suspense fallback={<div className="source-loading" role="status">{t("Chargement du PDF…")}</div>}>
                  <PdfPage
                    file={selection.local ? pdfUrl! : api.file(dossier, selection.document_id)}
                    page={page}
                    width={width * zoom}
                    onLoad={(count) => {
                      setPages(count);
                      setPage((p) => Math.min(p, count));
                    }}
                    onText={(text) => setPdfText({ source, page, text })}
                    onError={() => setError(t("Impossible de lire ce PDF. Vous pouvez essayer de l’ouvrir dans un nouvel onglet."))}
                  />
                </Suspense>
              </>
            )}
            {source?.kind === "text" && (
              <div className="text-source">
                <span className="eyebrow">{t(source.audio ? "Transcription" : "Texte du document")}</span>
                <ExcerptTranslations
                  key={selection.document_id}
                  dossier={dossier}
                  documentLanguage={documentLanguage}
                  text={source.text ?? ""}
                  translateLabel={t("Traduire le document")}
                >
                  {(translation, controls) => <>{controls}{highlight && !translation ? (
                    <pre dir="auto">{highlight.before}<mark key={selection.start} ref={revealExcerpt}>{highlight.quote}</mark>{highlight.after}</pre>
                  ) : <ExcerptText as="pre" original={source.text ?? ""} translation={translation} />}</>}
                </ExcerptTranslations>
                {!source.audio && <p className="muted">
                  {t("Cette source ne possède pas de PDF associé.")}
                </p>}
              </div>
            )}
          </div>
          {excerpt && (
            <div className="source-excerpt">
              <span className="eyebrow">
                {selection.content_kind === "image_description" ? t("Description d’image") : t("Passage repéré")}
              </span>
              <ExcerptTranslations
                key={JSON.stringify([selection.document_id, excerpt])}
                dossier={dossier}
                documentLanguage={documentLanguage}
                text={excerpt}
              >
                {(translation, controls) => <>{controls}<ExcerptText original={excerpt} translation={translation} /></>}
              </ExcerptTranslations>
              {pinning && (
                <Button type="button" variant="outline" className="workspace-pin" aria-pressed={pinning.isPinned(excerpt)}
                  disabled={pinning.isPinned(excerpt)} onClick={() => void pinText(excerpt, true)}>
                  <Pin size={15} aria-hidden="true" />
                  {t(pinning.isPinned(excerpt) ? "Dans le carnet" : "Épingler ce passage")}
                </Button>
              )}
            </div>
          )}
          {pinning && picked && (
            <div className="source-selection-bar" role="region" aria-label={t("Texte sélectionné")}>
              <q dir="auto">{picked.length > 140 ? picked.slice(0, 139) + "…" : picked}</q>
              <Button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void pinText(picked, false)}>
                <Pin size={15} aria-hidden="true" />{t("Épingler la sélection")}
              </Button>
            </div>
          )}
          {pinError && <p className="source-pin-error" role="alert">{t(pinError)}</p>}
        </>
      ) : null}
    </>
  );
  if (modal) {
    return (
      <dialog ref={dialog} className={className} aria-label={t("Document source")}
        onCancel={(event) => {
          event.preventDefault();
          if (expanded && !compact) setExpanded(false);
          else onClose();
        }}
        onClick={(event) => {
          if (event.target !== event.currentTarget) return;
          const rect = event.currentTarget.getBoundingClientRect();
          if (event.clientX < rect.left || event.clientX > rect.right ||
              event.clientY < rect.top || event.clientY > rect.bottom) onClose();
        }}>
        {content}
      </dialog>
    );
  }
  return (
    <aside className={className} aria-label={t("Document source")}
      onKeyDown={(event) => { if (selection && event.key === "Escape") onClose(); }}>
      {content}
    </aside>
  );
}
