import { Document, Page, pdfjs } from "react-pdf";
import { useLanguage } from "../i18n";
import "react-pdf/dist/Page/TextLayer.css";
import "react-pdf/dist/Page/AnnotationLayer.css";

pdfjs.GlobalWorkerOptions.workerSrc = new URL(
  "pdfjs-dist/build/pdf.worker.min.mjs",
  import.meta.url,
).toString();

interface Props {
  file: string;
  page: number;
  width: number;
  onLoad: (count: number) => void;
  onText: (text: string) => void;
  onError: () => void;
}

export default function PdfPage({ file, page, width, onLoad, onText, onError }: Props) {
  const { t } = useLanguage();
  return (
    <Document
      file={file}
      onLoadSuccess={({ numPages }) => onLoad(numPages)}
      onLoadError={onError}
      error={null}
      loading={<div className="loading" role="status">{t("Chargement du PDF…")}</div>}
    >
      <Page
        pageNumber={page}
        width={width}
        onLoadError={onError}
        error={null}
        onGetTextSuccess={({ items }) => {
          onText(items.flatMap((item) =>
            "str" in item ? [item.str + (item.hasEOL ? "\n" : "")] : [],
          ).join(""));
        }}
        loading={<div className="loading" role="status">{t("Chargement de la page…")}</div>}
      />
    </Document>
  );
}
