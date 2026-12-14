import { useEffect, useState, type ReactNode } from "react";
import { Download, FileSearch, Search, Sparkles } from "lucide-react";
import { api } from "../../api/client";
import { useLanguage } from "../../i18n";
import type {
  ChronologyMention,
  NameSummary,
  Selection,
  SourceDocument,
  SummaryNode,
  Overview,
  WorkspaceItem,
} from "../../types";
import { Button } from "../ui/button";

type Load<T> =
  | { state: "loading" }
  | { state: "error"; error: string }
  | { state: "ready"; value: T };

/** Charge une donnée du dossier ; chaque bloc de la fiche a son propre état. */
function useLoad<T>(load: () => Promise<T>, deps: unknown[]): Load<T> {
  const [value, setValue] = useState<Load<T>>({ state: "loading" });
  useEffect(() => {
    let alive = true;
    setValue({ state: "loading" });
    load().then(
      (v) => alive && setValue({ state: "ready", value: v }),
      (e: Error) => alive && setValue({ state: "error", error: e.message }),
    );
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return value;
}

function Block<T>({
  title,
  load,
  empty,
  children,
}: {
  title: string;
  load: Load<T>;
  empty: (value: T) => string | null;
  children: (value: T) => ReactNode;
}) {
  const { t } = useLanguage();
  let body: ReactNode;
  if (load.state === "loading")
    body = <p className="muted">{t("Chargement…")}</p>;
  else if (load.state === "error")
    body = <p className="error-message">{t(load.error)}</p>;
  else {
    const message = empty(load.value);
    body = message ? (
      <p className="muted">{t(message)}</p>
    ) : (
      children(load.value)
    );
  }
  return (
    <section className="sheet-block">
      <h3>{t(title)}</h3>
      {body}
    </section>
  );
}

function extension(name: string) {
  const dot = name.lastIndexOf(".");
  return dot > 0 ? name.slice(dot + 1).toUpperCase() : "";
}

function findDocumentNode(
  node: SummaryNode | null,
  id: string,
): SummaryNode | null {
  if (!node) return null;
  if (node.level === "document" && node.document_id === id) return node;
  for (const child of node.children) {
    const found = findDocumentNode(child, id);
    if (found) return found;
  }
  return null;
}

/** Onglet « Résumé » : provenance, résumé, noms, dates et passages du carnet propres à la pièce. */
export function SummaryTab({
  dossier,
  document: doc,
  notebook,
  notebookError,
  readOnly,
  onSearchIn,
  onAnalyse,
  onOpenName,
  onOpenSelection,
  onPublished,
}: {
  dossier: string;
  document: SourceDocument;
  notebook: WorkspaceItem[] | undefined;
  notebookError: string;
  readOnly: boolean;
  onSearchIn: (doc: SourceDocument) => void;
  onAnalyse: (doc: SourceDocument) => void;
  onOpenName: (nameId: string) => void;
  onOpenSelection: (selection: Selection) => void;
  onPublished: () => Promise<void> | void;
}) {
  const { t, language } = useLanguage();
  const id = doc.document_id;
  const overview = useLoad<Overview>(() => api.overview(dossier), [dossier]);
  const names = useLoad<NameSummary[]>(
    () => api.names(dossier).then((n) => n.names),
    [dossier],
  );
  const mentions = useLoad<ChronologyMention[]>(
    () => api.chronology(dossier).then((c) => c.mentions),
    [dossier],
  );
  const [publishing, setPublishing] = useState(false);
  const [publishError, setPublishError] = useState("");

  const job = doc.job;
  const original = job?.filename ?? doc.name;
  const ready = doc.status === "done";
  const date = doc.created_at
    ? new Date(doc.created_at).toLocaleString(language, {
        dateStyle: "medium",
        timeStyle: "short",
      })
    : null;

  async function publish() {
    setPublishing(true);
    setPublishError("");
    try {
      await api.editOCR(dossier, id, { publish: true, destination: dossier });
      await onPublished();
    } catch (e) {
      setPublishError((e as Error).message);
    } finally {
      setPublishing(false);
    }
  }

  const notebookLoad: Load<WorkspaceItem[]> = notebookError
    ? { state: "error", error: notebookError }
    : notebook
      ? {
          state: "ready",
          value: notebook.filter((item) => item.document_id === id),
        }
      : { state: "loading" };

  return (
    <div className="sheet-summary">
      {doc.status === "review" && (
        <div className="notice notice-warning" role="status">
          <p>
            {t(
              "Transcription à relire : cette pièce vient d’une version antérieure et n’est pas encore dans la recherche.",
            )}
          </p>
          {!readOnly && (
            <Button
              type="button"
              onClick={() => void publish()}
              disabled={publishing}
            >
              {t("Ajouter à la recherche")}
            </Button>
          )}
          {publishError && <p className="error-message">{t(publishError)}</p>}
        </div>
      )}

      <div className="sheet-actions">
        <Button
          type="button"
          variant="ghost"
          disabled={!ready}
          onClick={() => onSearchIn(doc)}
        >
          <Search size={15} aria-hidden="true" />
          {t("Rechercher dans cette pièce")}
        </Button>
        <Button
          type="button"
          variant="ghost"
          disabled={!ready}
          onClick={() => onAnalyse(doc)}
        >
          <FileSearch size={15} aria-hidden="true" />
          {t("Analyser cette pièce")}
        </Button>
        {doc.has_source_file && (
          <Button asChild variant="ghost">
            <a href={api.sourceFile(dossier, id)} download>
              <Download size={15} aria-hidden="true" />
              {t("Télécharger l’original")}
            </a>
          </Button>
        )}
        {doc.has_pdf && (
          <Button asChild variant="ghost">
            <a href={api.file(dossier, id)} target="_blank" rel="noreferrer">
              <Download size={15} aria-hidden="true" />
              {t("Ouvrir le PDF")}
            </a>
          </Button>
        )}
      </div>

      <section className="sheet-block">
        <h3>{t("Provenance")}</h3>
        <dl className="sheet-facts">
          <dt>{t("Fichier d’origine")}</dt>
          <dd dir="auto">
            <bdi>{original}</bdi>
            {extension(original) && (
              <span className="muted"> · {extension(original)}</span>
            )}
          </dd>
          {doc.folder && (
            <>
              <dt>{t("Sous-dossier")}</dt>
              <dd dir="auto">{doc.folder}</dd>
            </>
          )}
          <dt>{t("Traitement")}</dt>
          <dd>
            {[
              doc.has_source_file && !doc.audio ? t("converti en PDF") : null,
              doc.audio
                ? t("transcrit par Cohere Transcribe 2")
                : doc.ocr
                ? t("texte obtenu par OCR (Qwen)")
                : doc.has_pdf
                  ? t("texte numérique")
                  : t("texte"),
            ]
              .filter(Boolean)
              .join(" · ")}
            {doc.unreviewed_pages ? (
              <span className="piece-unreviewed">
                {" "}
                · {doc.unreviewed_pages} {t("page(s) OCR non relue(s)")}
              </span>
            ) : null}
          </dd>
          {(job?.page_count || job?.passage_count) && (
            <>
              <dt>{t("Contenu")}</dt>
              <dd>
                {[
                  job?.page_count ? `${job.page_count} ${t("page(s)")}` : null,
                  job?.passage_count
                    ? `${job.passage_count} ${t("passage(s) indexé(s)")}`
                    : null,
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </dd>
            </>
          )}
          {date && (
            <>
              <dt>{t("Importée le")}</dt>
              <dd>{date}</dd>
            </>
          )}
          {job?.warning && (
            <>
              <dt>{t("Avertissement")}</dt>
              <dd>{t(job.warning)}</dd>
            </>
          )}
        </dl>
      </section>

      <Block
        title="Résumé de la pièce"
        load={overview}
        empty={(o) =>
          findDocumentNode(o.tree, id)?.claims.length
            ? null
            : o.tree
              ? "Cette pièce n’a pas encore de résumé : préparez à nouveau la synthèse du dossier."
              : "La synthèse du dossier n’est pas encore préparée."
        }
      >
        {(o) => (
          <ul className="sheet-claims">
            {findDocumentNode(o.tree, id)!.claims.map((claim, i) => {
              const source = claim.source_ids
                .map((ref) => o.sources[ref])
                .find(Boolean);
              return (
                <li key={i} dir="auto">
                  {claim.text}
                  {source && (
                    <button
                      type="button"
                      className="link-button"
                      onClick={() =>
                        onOpenSelection({ ...source, page: source.page ?? 1 })
                      }
                    >
                      {source.page ? `${t("p.")} ${source.page}` : t("Voir")}
                    </button>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </Block>

      <Block
        title="Noms relevés"
        load={names}
        empty={(list) =>
          list.some((n) => !n.ignored && n.document_ids.includes(id))
            ? null
            : list.length
              ? "Aucun nom relevé dans cette pièce."
              : "Le relevé des noms du dossier n’est pas encore préparé."
        }
      >
        {(list) => (
          <ul className="sheet-names">
            {list
              .filter((n) => !n.ignored && n.document_ids.includes(id))
              .map((n) => (
                <li key={n.name_id}>
                  <button
                    type="button"
                    className="chip"
                    onClick={() => onOpenName(n.name_id)}
                  >
                    <bdi>{n.name}</bdi>
                  </button>
                </li>
              ))}
          </ul>
        )}
      </Block>

      <Block
        title="Dates relevées"
        load={mentions}
        empty={(list) =>
          list.some((m) => m.document_id === id)
            ? null
            : list.length
              ? "Aucune date relevée dans cette pièce."
              : "La chronologie du dossier n’est pas encore préparée."
        }
      >
        {(list) => (
          <ul className="sheet-dates">
            {list
              .filter((m) => m.document_id === id)
              .map((m) => (
                <li key={m.mention_id}>
                  <button
                    type="button"
                    className="link-button"
                    onClick={() =>
                      onOpenSelection({
                        dossier_id: dossier,
                        document_id: id,
                        name: m.name,
                        page: m.page ?? 1,
                        has_original_pdf: m.has_original_pdf,
                        text: m.quote,
                        start: m.start,
                        end: m.end,
                        content_kind: m.content_kind ?? undefined,
                      })
                    }
                  >
                    <strong dir="auto">{m.date_text}</strong>
                  </button>{" "}
                  <span dir="auto">{m.label}</span>
                </li>
              ))}
          </ul>
        )}
      </Block>

      <Block
        title="Passages au carnet"
        load={notebookLoad}
        empty={(items) =>
          items.length ? null : "Aucun passage de cette pièce au carnet."
        }
      >
        {(items) => (
          <ul className="sheet-notebook">
            {items.map((item) => (
              <li key={item.item_id}>
                <button
                  type="button"
                  className="link-button"
                  onClick={() =>
                    onOpenSelection({
                      dossier_id: dossier,
                      document_id: id,
                      name: doc.name,
                      page: item.page ?? 1,
                      has_original_pdf: item.has_original_pdf,
                      text: item.text,
                      start: item.start ?? undefined,
                      end: item.end ?? undefined,
                      content_kind: item.content_kind ?? undefined,
                    })
                  }
                >
                  {item.page ? `${t("p.")} ${item.page}` : t("Voir")}
                </button>{" "}
                <q dir="auto">
                  {item.text.length > 240
                    ? item.text.slice(0, 240) + "…"
                    : item.text}
                </q>
              </li>
            ))}
          </ul>
        )}
      </Block>
      <p className="sheet-hint muted">
        <Sparkles size={13} aria-hidden="true" />{" "}
        {t(
          "Résumé, noms et dates viennent des préparations du dossier (onglet Vue d’ensemble).",
        )}
      </p>
    </div>
  );
}
