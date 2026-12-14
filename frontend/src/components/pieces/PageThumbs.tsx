import { useEffect, useRef, useState } from "react";
import { Document, Page, pdfjs } from "react-pdf";
import { useLanguage } from "../../i18n";
import type { PiecePage } from "../../types";

pdfjs.GlobalWorkerOptions.workerSrc = new URL(
  "pdfjs-dist/build/pdf.worker.min.mjs",
  import.meta.url,
).toString();

const WIDTH = 64;

/** Vignette rendue seulement quand elle devient visible : une pièce de 800 pages reste légère. */
function Thumb({
  entry,
  current,
  onSelect,
}: {
  entry: PiecePage;
  current: boolean;
  onSelect: (page: number) => void;
}) {
  const { t } = useLanguage();
  const ref = useRef<HTMLButtonElement>(null);
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    const node = ref.current;
    if (!node || visible) return;
    const observer = new IntersectionObserver(
      (items) => {
        if (items.some((item) => item.isIntersecting)) setVisible(true);
      },
      { rootMargin: "200px" },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [visible]);
  useEffect(() => {
    // Défilement horizontal du bandeau seulement : la page ne bouge pas verticalement.
    const node = ref.current;
    const strip = node?.closest<HTMLElement>(".page-thumbs");
    if (!current || !node || !strip) return;
    strip.scrollTo({
      left: node.offsetLeft - (strip.clientWidth - node.clientWidth) / 2,
    });
  }, [current]);
  const unreviewed = entry.origin === "ocr" && !entry.reviewed;
  return (
    <button
      ref={ref}
      type="button"
      className="page-thumb"
      aria-current={current ? "page" : undefined}
      aria-label={`${t("Page")} ${entry.page}${unreviewed ? ` · ${t("OCR non relu")}` : ""}`}
      onClick={() => onSelect(entry.page)}
    >
      <span className="page-thumb-image">
        {visible ? (
          <Page
            pageNumber={entry.page}
            width={WIDTH}
            renderTextLayer={false}
            renderAnnotationLayer={false}
          />
        ) : null}
      </span>
      <span className="page-thumb-label">
        {entry.page}
        {entry.draft ? (
          <span
            className="page-thumb-draft"
            title={t("Correction non publiée")}
          >
            ●
          </span>
        ) : null}
        {unreviewed ? (
          <span className="piece-unreviewed"> · {t("OCR")}</span>
        ) : null}
      </span>
    </button>
  );
}

/** Bandeau de vignettes d’une pièce PDF, chargée une seule fois. */
export default function PageThumbs({
  file,
  pages,
  current,
  onSelect,
}: {
  file: string;
  pages: PiecePage[];
  current: number;
  onSelect: (page: number) => void;
}) {
  return (
    <Document file={file} loading={null} error={null}>
      <div className="page-thumbs">
        {pages.map((entry) => (
          <Thumb
            key={entry.page}
            entry={entry}
            current={entry.page === current}
            onSelect={onSelect}
          />
        ))}
      </div>
    </Document>
  );
}
