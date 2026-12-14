import { useEffect, useId, useRef, useState } from "react";
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  ArrowUpRight,
  Check,
  CheckCircle2,
  Download,
  FileUp,
  LoaderCircle,
  RotateCcw,
  Square,
  Save,
  ScanText,
  Search,
} from "lucide-react";
import { api } from "../api/client";
import { useLanguage } from "../i18n";
import type { OCRState, SourceDocument, Selection, Dossier } from "../types";
import { ExcerptTranslations, TranslatableExcerpt } from "./ExcerptTranslations";
import { Button } from "./ui/button";

type Action = "upload" | "save" | "publish" | "retry";

export function OCRPanel({
  dossier,
  dossiers,
  documents,
  reload,
  onOpen,
  onPublished,
  uploadAllowed = true,
  initialDocument,
}: {
  uploadAllowed?: boolean;
  /** Pièce à ouvrir d’emblée (relecture demandée depuis la liste des pièces). */
  initialDocument?: string;
  dossiers: Dossier[];
  onPublished: (id: string) => void;
  dossier: string;
  documents: SourceDocument[];
  reload: () => Promise<void>;
  onOpen: (selection: Selection) => void;
}) {
  const { t, language } = useLanguage();
  const documentLanguage = dossiers.find((item) => item.dossier_id === dossier)?.document_language;
  const [id, setId] = useState(initialDocument ?? "");
  const [destination, setDestination] = useState("");
  const [state, setState] = useState<OCRState | null>(null);
  const [page, setPage] = useState(0);
  const [pending, setPending] = useState<Action | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [loading, setLoading] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const prefix = useId();
  const doc = documents.find(
    (d) => d.dossier_id === dossier && d.document_id === id,
  );
  const busy = pending !== null;
  const working = busy || doc?.status === "queued" || doc?.status === "running";
  const ocrDocuments = documents.filter(
    (d) => d.dossier_id === dossier && d.ocr,
  );

  // Retrouver le traitement actif lors d'un retour à l'onglet ou d'un rechargement.
  useEffect(() => {
    if (!id) {
      const current = documents.find(
        (d) =>
          d.dossier_id === dossier &&
          d.ocr &&
          ["queued", "running", "review", "error", "stopped"].includes(d.status),
      );
      if (current) setId(current.document_id);
    } else if (
      documents.length &&
      !documents.some(
        (d) => d.dossier_id === dossier && d.document_id === id,
      ) &&
      !busy
    ) {
      setId("");
      setState(null);
    }
  }, [documents, dossier, id, busy]);

  useEffect(() => {
    if (!id) return;
    let active = true;
    setLoading(true);
    api
      .ocr(dossier, id)
      .then((data) => {
        if (active) {
          setState(data);
          setPage((old) => Math.min(old, Math.max(0, data.pages.length - 1)));
        }
      })
      .catch(() => {
        if (active)
          setError(
            t(
              "Impossible de charger la transcription. Sélectionnez à nouveau le document pour réessayer.",
            ),
          );
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [dossier, id, doc?.status, doc?.job?.stage]);

  function mayDiscard() {
    return (
      !dirty ||
      window.confirm(t("Abandonner les corrections non enregistrées ?"))
    );
  }
  function select(value: string) {
    if (!mayDiscard()) return;
    setId(value);
    setState(null);
    setPage(0);
    setDirty(false);
    setError("");
    setNotice("");
  }
  function show(index: number) {
    setPage(index);
    if (doc) onOpen({ document_id: id, name: doc.name, page: index + 1 });
  }
  async function upload() {
    if (!file || !mayDiscard()) return;
    setPending("upload");
    setError("");
    setNotice("");
    try {
      const result = await api.uploadOCR(dossier, file);
      setId(result.job.document_id);
      setState(null);
      setPage(0);
      setDirty(false);
      setFile(null);
      if (fileInput.current) fileInput.current.value = "";
      setNotice(
        t(
          "Document reçu. Le traitement peut continuer pendant que vous utilisez l’application.",
        ),
      );
      await reload();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setPending(null);
    }
  }
  function editPage(field: "transcription" | "image_description", value: string) {
    setState((old) => old && {
      ...old,
      pages: old.pages.map((p, i) => i === page ? { ...p, [field]: value } : p),
    });
    setDirty(true);
    setNotice("");
  }

  async function action(kind: Exclude<Action, "upload">, retryPage?: number) {
    if (kind === "retry" && !mayDiscard()) return;
    setPending(kind);
    setError("");
    setNotice("");
    try {
      const result = await api.editOCR(
        dossier,
        id,
        kind === "retry"
          ? { retry: true, retry_page: retryPage }
          : {
              pages: state?.pages.map((p) => p.transcription),
              image_descriptions: state?.pages.map((p) => p.image_description ?? ""),
              publish: kind === "publish",
              destination: kind === "publish" ? destination : undefined,
            },
      );
      setDirty(false);
      setNotice(
        t(
          kind === "save"
            ? "Corrections enregistrées. Ajoutez le document à la recherche lorsque vous avez terminé la vérification."
            : kind === "publish"
              ? "Ajout à la recherche demandé. Le document sera disponible à la fin du traitement."
              : "Nouvelle lecture demandée. Les pages déjà terminées sont conservées.",
        ),
      );
      await reload();
      if (kind === "publish") {
        setId("");
        setState(null);
        setDestination("");
        onPublished(result.dossier_id);
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setPending(null);
    }
  }
  function download(format: "json" | "md") {
    if (!state) return;
    const text =
      format === "json"
        ? JSON.stringify(state, null, 2)
        : state.pages
            .map(
              (p) =>
                `# Page ${p.page}\n\n${p.transcription}\n\n## ${t("Observations")}\n\n${p.observations}`
                + (p.image_description ? `\n\n## ${t("Description d’image")}\n\n${p.image_description}` : ""),
            )
            .join("\n\n");
    const url = URL.createObjectURL(
      new Blob([text], { type: "text/plain;charset=utf-8" }),
    );
    const link = document.createElement("a");
    link.href = url;
    link.download = `transcription.${format}`;
    link.click();
    URL.revokeObjectURL(url);
  }

  const complete =
    !!state?.pages.length && state.pages.length === state.page_count;
  const running = doc?.status === "running";
  const queued = doc?.status === "queued";
  // Un OCR arrêté se reprend comme un OCR interrompu par une erreur.
  const stopped = doc?.status === "stopped";
  const failed = doc?.status === "error" || stopped;
  const published = doc?.status === "done" && !dirty;
  const reading = running && doc.job?.stage.startsWith("OCR :");
  const stagePage = /OCR : (\d+)\/(\d+)/.exec(doc?.job?.stage || "");
  const total = state?.page_count || Number(stagePage?.[2]) || 0;
  const completed = state?.pages.length || 0;
  const step = !doc ? 0 : working || !complete ? 1 : 2;
  const pageData = state?.pages[page];
  const statusTitle = queued
    ? t("En attente de traitement")
    : reading
      ? t("Transcription en cours")
      : running
        ? t("Préparation pour la recherche")
        : failed
          ? t("Le traitement s’est interrompu")
          : published
            ? t("Disponible dans la recherche")
            : t("Transcription à vérifier");
  const statusDescription = queued
    ? t(
        "Votre document est dans la file. Le traitement démarrera dès que le serveur sera disponible.",
      )
    : reading
      ? t(
          "La transcription avance page par page. Vous pouvez déjà consulter les pages terminées.",
        )
      : running
        ? t(
            "Le texte est en cours de préparation pour permettre la recherche dans ce dossier.",
          )
        : failed
          ? t(
              "Les pages terminées sont conservées. Vous pouvez reprendre le traitement sans renvoyer le PDF.",
            )
          : published
            ? t(
                "Vous pouvez maintenant retrouver les passages de ce document dans l’onglet Rechercher.",
              )
            : t(
                "Comparez le texte avec le PDF, corrigez si nécessaire, puis ajoutez le document à la recherche.",
              );

  function pageState(index: number) {
    if (index < completed) return "done";
    if (index === completed && failed) return "error";
    if (index === completed && (reading || running || queued)) return "running";
    return "pending";
  }
  const pageStateLabel = (state: string) =>
    state === "done"
      ? t("Pages transcrites")
      : state === "error"
        ? t("Le traitement s’est interrompu")
        : state === "running"
          ? t("Transcription en cours")
          : t("En attente de traitement");
  const railLength = Math.max(total, completed);
  const tone = failed ? "error" : published ? "done" : running || queued ? "busy" : "review";

  return (
    <section
      className="ocr-panel"
      aria-label={t("Transcription des documents")}
    >
      {uploadAllowed && (
        <p className="ocr-hint ocr-intro">
          {t(
            "Aucun dossier n’est choisi automatiquement. Sélectionnez une destination après vérification.",
          )}
        </p>
      )}
      <ol className="ocr-steps" aria-label={t("Étapes du traitement")}>
        {[t("Choisir un PDF"), t("Transcrire"), t("Vérifier et ajouter")].map(
          (label, index) => (
            <li
              key={index}
              className={
                index === step ? "current" : index < step ? "complete" : ""
              }
              aria-current={index === step ? "step" : undefined}
            >
              <span className="ocr-step-mark">
                {index < step ? <Check size={15} aria-hidden="true" /> : index + 1}
              </span>
              <span className="ocr-step-label">{label}</span>
            </li>
          ),
        )}
      </ol>
      {uploadAllowed && (
        <section
          className="ocr-import"
          aria-labelledby={`${prefix}-import`}
        >
          <h3 id={`${prefix}-import`}>{t("Nouveau document")}</h3>
          <div className="ocr-file-picker">
            <input
              ref={fileInput}
              type="file"
              accept=".pdf,application/pdf"
              hidden
              onChange={(e) => {
                const candidate = e.target.files?.[0];
                setError("");
                if (
                  candidate &&
                  !candidate.name.toLowerCase().endsWith(".pdf")
                ) {
                  setError(t("Choisissez un fichier PDF."));
                  setFile(null);
                  return;
                }
                setFile(candidate || null);
              }}
            />
            <Button
              variant="outline"
              disabled={busy}
              onClick={() => fileInput.current?.click()}
            >
              <FileUp size={17} aria-hidden="true" />
              {t("Choisir un PDF")}
            </Button>
            <span className="ocr-file-name" dir="auto" data-empty={!file}>
              {file
                ? `${file.name} · ${(file.size / 1024 / 1024).toFixed(1)} Mo`
                : t("Aucun fichier sélectionné")}
            </span>
            <Button disabled={!file || busy} onClick={() => void upload()}>
              {pending === "upload" ? (
                <LoaderCircle size={17} className="spin" aria-hidden="true" />
              ) : (
                <ScanText size={17} aria-hidden="true" />
              )}
              {t(
                pending === "upload"
                  ? "Envoi du document…"
                  : "Lancer la transcription",
              )}
            </Button>
          </div>
          <p className="ocr-hint">
            {t(
              "Le document sera envoyé au service de transcription, sur un serveur distant.",
            )}
          </p>
        </section>
      )}
      {ocrDocuments.length > 0 && (
        <div className="ocr-document-picker">
          <label htmlFor={`${prefix}-document`}>
            {t("Suivre ou vérifier un document")}
          </label>
          <select
            id={`${prefix}-document`}
            value={id}
            disabled={busy}
            onChange={(e) => select(e.target.value)}
          >
            <option value="">{t("Choisissez un document")}</option>
            {ocrDocuments.map((d) => (
              <option key={d.document_id} value={d.document_id}>
                {d.name}
              </option>
            ))}
          </select>
        </div>
      )}
      {error && (
        <div role="alert" className="error-message">
          <p>{error}</p>
        </div>
      )}
      {notice && (
        <div role="status" className="notice ocr-notice">
          <CheckCircle2 size={18} aria-hidden="true" />
          <p>{notice}</p>
        </div>
      )}
      {doc && (
        <section
          className="ocr-status"
          data-tone={tone}
          aria-labelledby={`${prefix}-status`}
        >
          <div className="ocr-status-heading">
            <span className="ocr-status-icon" aria-hidden="true">
              {running || queued ? (
                <LoaderCircle size={20} className="spin" />
              ) : failed ? (
                <AlertCircle size={20} />
              ) : (
                <CheckCircle2 size={20} />
              )}
            </span>
            <div>
              <h3 id={`${prefix}-status`} role="status">
                {statusTitle}
              </h3>
              <p>{statusDescription}</p>
            </div>
          </div>
          {total > 0 && !published && (
            <div className="ocr-progress">
              <div className="ocr-progress-legend">
                <strong>
                  {completed} / {total} {t("pages transcrites")}
                </strong>
                {reading && stagePage && (
                  <span>
                    {t("Lecture de la page")} {stagePage[1]}
                  </span>
                )}
              </div>
              <progress
                value={completed}
                max={total}
                aria-label={t("Pages transcrites")}
              />
            </div>
          )}
          {(running || queued) && doc?.job && (
            <Button
              variant="outline"
              disabled={doc.job.stage === "OCR : arrêt demandé"}
              onClick={() => {
                const job = doc.job;
                if (job) void api.stopOCR(job.job_id).then(reload, () => reload());
              }}
            >
              <Square size={15} aria-hidden="true" />
              {t("Arrêter l’OCR")}
            </Button>
          )}
          {failed && (
            <div className="ocr-failure">
              <p>
                {t(
                  stopped
                    ? "OCR arrêté. Les pages déjà transcrites sont conservées : reprenez quand vous le souhaitez."
                    : doc.job?.error ||
                        "Vérifiez la connexion au serveur distant, puis réessayez.",
                )}
              </p>
              <Button disabled={busy} onClick={() => void action("retry")}>
                <RotateCcw size={17} aria-hidden="true" />
                {t("Reprendre la transcription")}
              </Button>
            </div>
          )}
        </section>
      )}
      {loading && !state && (
        <div className="ocr-loading" role="status">
          <p className="processing-note">
            <LoaderCircle className="spin" size={18} aria-hidden="true" />
            {t("Chargement de la transcription…")}
          </p>
          <div className="ocr-compare" aria-hidden="true">
            <span className="skeleton ocr-skeleton" />
            <span className="skeleton ocr-skeleton" />
          </div>
        </div>
      )}
      {pageData && (
        <section className="ocr-review" aria-labelledby={`${prefix}-editor`}>
          <div className="ocr-review-heading">
            <h3 id={`${prefix}-editor`}>{t("Vérifier la transcription")}</h3>
            <span className="ocr-save-state" data-unsaved={dirty}>
              {dirty ? (
                <Save size={14} aria-hidden="true" />
              ) : (
                <Check size={14} aria-hidden="true" />
              )}
              {t(
                dirty
                  ? "Corrections non enregistrées"
                  : working
                    ? "Lecture seule pendant le traitement"
                    : "Modifications enregistrées",
              )}
            </span>
          </div>
          <div className="ocr-page-toolbar">
            <div className="ocr-page-navigation">
              <Button
                variant="outline"
                size="icon"
                disabled={page === 0}
                onClick={() => show(page - 1)}
                aria-label={t("Page précédente")}
              >
                <ArrowLeft size={17} className="flip-rtl" aria-hidden="true" />
              </Button>
              <span className="ocr-page-count">
                {t("Page")} {pageData.page} / {total || completed}
              </span>
              <Button
                variant="outline"
                size="icon"
                disabled={page + 1 >= completed}
                onClick={() => show(page + 1)}
                aria-label={t("Page suivante")}
              >
                <ArrowRight size={17} className="flip-rtl" aria-hidden="true" />
              </Button>
            </div>
            <div className="ocr-page-actions">
              {!published && (
                <Button
                  variant="outline"
                  disabled={working}
                  title={t(
                    "Si la page a été mal lue, demandez une nouvelle transcription. Les corrections non enregistrées seront perdues.",
                  )}
                  onClick={() => void action("retry", page + 1)}
                >
                  <RotateCcw size={16} aria-hidden="true" />
                  {t("Relire cette page")}
                </Button>
              )}
              {doc && (
                <Button variant="outline" asChild>
                  <a
                    href={api.file(dossier, doc.document_id, pageData.page)}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    {t("Voir le PDF original")}
                    <ArrowUpRight size={17} className="flip-rtl" aria-hidden="true" />
                  </a>
                </Button>
              )}
            </div>
          </div>
          {railLength > 1 && (
            <ol className="ocr-rail" aria-label={t("Pages transcrites")}>
              {Array.from({ length: railLength }, (_, index) => {
                const status = pageState(index);
                return (
                  <li key={index}>
                    <button
                      type="button"
                      className="ocr-rail-page"
                      data-state={status}
                      disabled={status !== "done"}
                      aria-current={index === page ? "page" : undefined}
                      aria-label={`${t("Page")} ${index + 1} · ${pageStateLabel(status)}`}
                      title={pageStateLabel(status)}
                      onClick={() => show(index)}
                    >
                      {status === "running" ? (
                        <LoaderCircle size={13} className="spin" aria-hidden="true" />
                      ) : status === "error" ? (
                        <AlertCircle size={13} aria-hidden="true" />
                      ) : (
                        index + 1
                      )}
                    </button>
                  </li>
                );
              })}
            </ol>
          )}
          <div className="ocr-compare">
            {doc?.has_pdf && (
              <figure className="ocr-scan">
                <iframe
                  key={`${id}-${pageData.page}`}
                  className="ocr-scan-frame"
                  src={api.file(dossier, doc.document_id, pageData.page)}
                  title={`${t("Voir le PDF original")} · ${t("Page")} ${pageData.page}`}
                  loading="lazy"
                />
              </figure>
            )}
            <div className="ocr-transcript">
              <ExcerptTranslations
                key={JSON.stringify([id, pageData.page, "translatedText"])}
                dossier={dossier}
                documentLanguage={documentLanguage}
                text={pageData.transcription}
                translateLabel={t("Traduire cette page")}
              >
                {(translatedText, controls) => {
                  return (
                    <div className="ocr-field">
                      <label className="ocr-text-label" htmlFor={`${prefix}-text`}>
                        {t("Texte de la page")}
                      </label>
                      {translatedText && (
                        <small className="excerpt-translation-label">
                          {t("Traduction automatique")}
                        </small>
                      )}
                      <textarea
                        id={`${prefix}-text`}
                        className="ocr-text"
                        dir="auto"
                        rows={13}
                        value={translatedText ?? pageData.transcription}
                        lang={translatedText ? language : undefined}
                        readOnly={working || translatedText !== undefined}
                        aria-describedby={`${prefix}-help`}
                        onChange={(e) => editPage("transcription", e.target.value)}
                      />
                      <p id={`${prefix}-help`} className="ocr-hint">
                        {t(
                          "Conservez les mentions d’incertitude et vérifiez les noms, dates et nombres dans le PDF.",
                        )}
                      </p>
                      {controls}
                    </div>
                  );
                }}
              </ExcerptTranslations>
              <ExcerptTranslations
                key={JSON.stringify([id, pageData.page, "translatedDescription"])}
                dossier={dossier}
                documentLanguage={documentLanguage}
                text={pageData.image_description ?? ""}
                translateLabel={t("Traduire la description")}
              >
                {(translatedDescription, controls) => {
                  return (
                    <div className="ocr-field">
                      <label htmlFor={`${prefix}-image`}>
                        {t("Description d’image")}
                      </label>
                      {translatedDescription && (
                        <small className="excerpt-translation-label">
                          {t("Traduction automatique")}
                        </small>
                      )}
                      <textarea
                        id={`${prefix}-image`}
                        className="ocr-text ocr-image-description"
                        dir="auto"
                        rows={4}
                        maxLength={2000}
                        value={translatedDescription ?? pageData.image_description ?? ""}
                        lang={translatedDescription ? language : undefined}
                        readOnly={working || translatedDescription !== undefined}
                        aria-describedby={`${prefix}-image-help`}
                        onChange={(e) => editPage("image_description", e.target.value)}
                      />
                      <p id={`${prefix}-image-help`} className="ocr-hint">
                        {t(
                          "Vérifiez la description dans le PDF et retirez les détails incertains avant de l’ajouter à la recherche.",
                        )}
                      </p>
                      {controls}
                    </div>
                  );
                }}
              </ExcerptTranslations>
              {pageData.observations && (
                <details className="ocr-observations">
                  <summary>{t("Observations de cette page")}</summary>
                  <p className="ocr-hint">
                    {t("Ces observations ne sont pas ajoutées à la recherche.")}
                  </p>
                  <TranslatableExcerpt
                    key={JSON.stringify([id, pageData.page])}
                    dossier={dossier}
                    documentLanguage={documentLanguage}
                    text={pageData.observations}
                  />
                </details>
              )}
            </div>
          </div>
          <div className="ocr-editor-footer">
            <Button
              variant="outline"
              disabled={working || !dirty}
              onClick={() => void action("save")}
            >
              {pending === "save" ? (
                <LoaderCircle size={17} className="spin" aria-hidden="true" />
              ) : (
                <Save size={17} aria-hidden="true" />
              )}
              {t(
                pending === "save"
                  ? "Enregistrement…"
                  : "Enregistrer les corrections",
              )}
            </Button>
            <details className="ocr-exports">
              <summary>{t("Télécharger la transcription")}</summary>
              <div className="ocr-actions">
                <Button variant="outline" onClick={() => download("md")}>
                  <Download size={16} aria-hidden="true" />
                  {t("Texte Markdown")}
                </Button>
                <Button variant="outline" onClick={() => download("json")}>
                  <Download size={16} aria-hidden="true" />
                  {t("Données JSON")}
                </Button>
              </div>
            </details>
          </div>
          {complete && !published && (
            <div className="ocr-publish">
              <label className="ocr-destination">
                <span>{t("Dossier de destination")}</span>
                <select
                  value={destination}
                  onChange={(e) => setDestination(e.target.value)}
                  disabled={working}
                >
                  <option value="">{t("Choisir un dossier")}</option>
                  {dossiers
                    .filter((d) => !d.archived)
                    .map((d) => (
                      <option key={d.dossier_id} value={d.dossier_id}>
                        {d.title}
                      </option>
                    ))}
                </select>
              </label>
              <Button
                disabled={working || !destination}
                onClick={() => void action("publish")}
              >
                {pending === "publish" ? (
                  <LoaderCircle size={17} className="spin" aria-hidden="true" />
                ) : (
                  <Search size={17} aria-hidden="true" />
                )}
                {t("Ajouter à la recherche")}
              </Button>
            </div>
          )}
        </section>
      )}
      {!doc && !loading && (
        <div className="empty-state ocr-empty">
          <ScanText size={28} aria-hidden="true" />
          <p>{t("Choisissez un PDF ci-dessus pour commencer.")}</p>
          <p className="ocr-hint">
            {t(
              "Votre document sera ajouté à la recherche uniquement après votre vérification.",
            )}
          </p>
        </div>
      )}
    </section>
  );
}
