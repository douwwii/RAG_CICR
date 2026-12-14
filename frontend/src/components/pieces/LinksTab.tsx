import { useEffect, useState } from "react";
import { Copy, Mail, Paperclip } from "lucide-react";
import { api } from "../../api/client";
import { useLanguage } from "../../i18n";
import type { ImportReport, SourceDocument } from "../../types";

/** Rapports d’import du dossier, rechargés quand le nombre de pièces change. */
export function useImportReports(dossier: string, count: number) {
  const [reports, setReports] = useState<ImportReport[]>([]);
  useEffect(() => {
    if (!dossier) return;
    let alive = true;
    api.importReports(dossier).then(
      (list) => alive && setReports(list),
      () => alive && setReports([]),
    );
    return () => {
      alive = false;
    };
  }, [dossier, count]);
  return reports;
}

export interface PieceLinks {
  parent: SourceDocument | null;
  children: SourceDocument[];
  duplicates: { path: string; created_at: string }[];
}

export function pieceLinks(
  doc: SourceDocument,
  documents: SourceDocument[],
  reports: ImportReport[],
): PieceLinks {
  return {
    parent:
      documents.find((d) => d.document_id === doc.parent_document_id) ?? null,
    children: documents.filter((d) => d.parent_document_id === doc.document_id),
    duplicates: reports.flatMap((report) =>
      report.duplicates
        .filter((item) => item.document_id === doc.document_id)
        .map((item) => ({ path: item.path, created_at: report.created_at })),
    ),
  };
}

export const hasLinks = (links: PieceLinks) =>
  !!links.parent || links.children.length > 0 || links.duplicates.length > 0;

/** Onglet « Liens » : courriel et pièces jointes, fichiers identiques écartés à l’import. */
export function LinksTab({
  links,
  onOpen,
}: {
  links: PieceLinks;
  onOpen: (doc: SourceDocument) => void;
}) {
  const { t, language } = useLanguage();
  const open = (doc: SourceDocument) => (
    <button type="button" className="link-button" onClick={() => onOpen(doc)}>
      <bdi>{doc.name}</bdi>
    </button>
  );
  return (
    <div className="sheet-summary">
      {links.parent && (
        <section className="sheet-block">
          <h3>{t("Courriel d’origine")}</h3>
          <p className="links-line">
            <Mail size={15} aria-hidden="true" /> {open(links.parent)}
          </p>
        </section>
      )}
      {links.children.length > 0 && (
        <section className="sheet-block">
          <h3>{t("Pièces jointes")}</h3>
          <ul className="links-list">
            {links.children.map((child) => (
              <li key={child.document_id} className="links-line">
                <Paperclip size={15} aria-hidden="true" /> {open(child)}
              </li>
            ))}
          </ul>
        </section>
      )}
      {links.duplicates.length > 0 && (
        <section className="sheet-block">
          <h3>{t("Copies identiques non réimportées")}</h3>
          <ul className="links-list">
            {links.duplicates.map((item, i) => (
              <li key={i} className="links-line">
                <Copy size={15} aria-hidden="true" />{" "}
                <bdi dir="auto">{item.path}</bdi>
                <span className="muted">
                  {" "}
                  ·{" "}
                  {new Date(item.created_at).toLocaleDateString(language, {
                    dateStyle: "medium",
                  })}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
