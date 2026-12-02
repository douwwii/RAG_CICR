import { useLanguage } from "../i18n";
import { useEffect, useRef, useState } from "react";
import { Document, Page, pdfjs } from "react-pdf";
import {
  ArrowUpRight,
  ChevronLeft,
  ChevronRight,
  FileSearch,
  LoaderCircle,
  Minus,
  Plus,
  X,
} from "lucide-react";
import { api } from "../api/client";
import type { Selection, Source } from "../types";
import { Button } from "./ui/button";
import { ExcerptText, ExcerptTranslations } from "./ExcerptTranslations";
import "react-pdf/dist/Page/TextLayer.css";
import "react-pdf/dist/Page/AnnotationLayer.css";

pdfjs.GlobalWorkerOptions.workerSrc = new URL(
  "pdfjs-dist/build/pdf.worker.min.mjs",
  import.meta.url,
).toString();

export function SourceViewer({
  dossier,
  selection,
  onClose,
}: {
  dossier: string;
  selection: Selection | null;
  onClose: () => void;
}) {
  const { t, language } = useLanguage();
  const excerpt = selection?.text;
  const [expanded, setExpanded] = useState(false);
  const [source, setSource] = useState<Source | null>(null);
  const [error, setError] = useState("");
  const [page, setPage] = useState(1);
  const [pages, setPages] = useState(0);
  const [pdfText, setPdfText] = useState<{ source: Source; page: number; text: string } | null>(null);
  const [width, setWidth] = useState(400);
  const [zoom, setZoom] = useState(1);
  const container = useRef<HTMLDivElement>(null);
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
      setWidth(Math.max(180, entries[0].contentRect.width - 32)),
    );
    observer.observe(container.current);
    return () => observer.disconnect();
  }, [selection?.document_id]);
  return (
    <aside
      className={`source-panel ${selection ? "source-open" : ""} ${expanded ? "source-expanded" : ""}`}
      aria-label={t("Document source")}
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          if (expanded) setExpanded(false);
          else onClose();
        }
      }}
    >
      <div className="panel-heading">
        <div className="eyebrow">{t("DOCUMENT SOURCE")}</div>
        {selection && (
          <>
            <Button variant="ghost" onClick={() => setExpanded((v) => !v)}>
              {t(expanded ? "Réduire le lecteur" : "Agrandir le lecteur")}
            </Button>
            <Button
              variant="ghost"
              size="icon"
              onClick={onClose}
              aria-label={t("Fermer la source")}
            >
              <X size={17} />
            </Button>
          </>
        )}
      </div>
      {selection ? (
        <>
          <div className="source-title">
            <span className="file-square">
              <FileSearch size={20} />
            </span>
            <div>
              <h2>{source?.kind === "pdf" ? source.name : selection.name}</h2>
              <p>
                {source?.kind === "pdf"
                  ? t("Document original · PDF")
                  : t("Consultation de la source")}
              </p>
            </div>
          </div>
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
                  href={api.file(dossier, selection.document_id, page)}
                  target="_blank"
                  rel="noreferrer"
                  aria-label={t("Ouvrir le PDF dans un nouvel onglet")}
                >
                  <ArrowUpRight size={17} />
                </a>
              </Button>
            </div>
          )}
          <div className="source-content" ref={container}>
            {error && (
              <div className="error-message" role="alert">
                {t(error)}
              </div>
            )}
            {!source && !error && (
              <div className="loading">
                <LoaderCircle className="spin" size={20} />
                {t("Ouverture de la source…")}
              </div>
            )}
            {source?.kind === "pdf" && (
              <>
                {pageText.trim() && <div className="source-page-translation">
                  <ExcerptTranslations
                    key={JSON.stringify([dossier, selection.document_id, page, language])}
                    dossier={dossier}
                    excerpts={[pageText]}
                    translateLabel={t("Traduire cette page")}
                    single
                  >
                    {(translations, controls) => <>{controls}{translations.has(pageText) && (
                      <ExcerptText original={pageText} translation={translations.get(pageText)} />
                    )}</>}
                  </ExcerptTranslations>
                </div>}
                <Document
                  file={api.file(dossier, selection.document_id)}
                  onLoadSuccess={({ numPages }) => {
                    setPages(numPages);
                    setPage((p) => Math.min(p, numPages));
                  }}
                  onLoadError={() =>
                    setError(
                      t(
                        "Impossible de lire ce PDF. Vous pouvez essayer de l’ouvrir dans un nouvel onglet.",
                      ),
                    )
                  }
                  loading={
                    <div className="loading">
                      <LoaderCircle className="spin" size={20} />
                      {t("Chargement du PDF…")}
                    </div>
                  }
                >
                  <Page
                    pageNumber={page}
                    width={width * zoom}
                    onGetTextSuccess={({ items }) => setPdfText({
                      source,
                      page,
                      text: items.flatMap((item) => "str" in item ? [item.str + (item.hasEOL ? "\n" : "")] : []).join(""),
                    })}
                    loading={
                      <div className="loading">{t("Chargement de la page…")}</div>
                    }
                  />
                </Document>
              </>
            )}
            {source?.kind === "text" && (
              <div className="text-source">
                <span className="eyebrow">{t("Texte du document")}</span>
                <ExcerptTranslations
                  key={JSON.stringify([dossier, selection.document_id, language])}
                  dossier={dossier}
                  excerpts={[source.text ?? ""]}
                  translateLabel={t("Traduire le document")}
                  single
                >
                  {(translations, controls) => <>{controls}<ExcerptText
                    as="pre" original={source.text ?? ""} translation={translations.get(source.text ?? "")}
                  /></>}
                </ExcerptTranslations>
                <p className="muted">
                  {t("Cette source ne possède pas de PDF associé.")}
                </p>
              </div>
            )}
          </div>
          {excerpt && (
            <div className="source-excerpt">
              <span className="eyebrow">
                {selection.content_kind === "image_description" ? t("Description d’image") : t("PASSAGE SÉLECTIONNÉ")}
              </span>
              <ExcerptTranslations
                key={JSON.stringify([dossier, selection.document_id, language, excerpt])}
                dossier={dossier}
                excerpts={[excerpt]}
                single
              >
                {(translations, controls) => <>{controls}<ExcerptText original={excerpt} translation={translations.get(excerpt)} /></>}
              </ExcerptTranslations>
            </div>
          )}
        </>
      ) : (
        <div className="source-placeholder">
          <p>{t("Sélectionnez un document ou un passage pour le lire.")}</p>
        </div>
      )}
    </aside>
  );
}
