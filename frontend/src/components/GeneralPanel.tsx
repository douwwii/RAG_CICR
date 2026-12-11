import {
  BookOpen,
  FileText,
  Layers3,
  LoaderCircle,
  MessageSquare,
  Pin,
  Sparkles,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import { useLanguage } from "../i18n";
import type { Replay } from "../App";
import type { WorkspaceApi } from "../hooks/useWorkspace";
import type {
  DocumentLanguage,
  GeneralAnswer,
  HistoryPassage,
  Overview,
  Selection,
  SummaryClaim,
  SummaryNode,
} from "../types";
import { ChronologyPanel } from "./ChronologyPanel";
import { NamesCard } from "./NamesCard";
import type { ProfileTarget } from "./workspace/ProfileView";
import {
  ExcerptTranslations,
  TranslatableExcerpt,
} from "./ExcerptTranslations";
import { Button } from "./ui/button";

export function GeneralPanel({
  dossier,
  documentLanguage,
  onOpen,
  onSearch,
  workspace,
  replay,
  onShowNotebook,
  onProfile,
}: {
  dossier: string;
  documentLanguage?: DocumentLanguage | null;
  onOpen: (selection: Selection) => void;
  onSearch: (question: string) => void;
  /** Absent pour un dossier archivé : rien n’est alors épinglable. */
  workspace?: WorkspaceApi;
  replay?: Replay;
  onShowNotebook?: () => void;
  /** Ouvre un profil (ou, sans cible, la liste des noms) dans le carnet. */
  onProfile?: (target: ProfileTarget | null) => void;
}) {
  const { t, language } = useLanguage();
  const [overview, setOverview] = useState<Overview | null>(null);
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState<GeneralAnswer | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<"prepare" | "question" | null>(null);
  const live = useRef(true);
  const [view, setView] = useState<"summary" | "chronology">("summary");
  const [asked, setAsked] = useState("");

  useEffect(() => {
    if (!replay) return;
    setView("summary");
    setQuestion(replay.question);
  }, [replay?.nonce]);

  useEffect(() => {
    live.current = true;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const value = await api.overview(dossier);
        if (active) setOverview(value);
      } catch (e) {
        if (active) setError((e as Error).message);
      } finally {
        if (active) timer = setTimeout(() => void poll(), 3000);
      }
    }
    void poll();
    return () => {
      active = false;
      live.current = false;
      clearTimeout(timer);
    };
  }, [dossier]);

  async function prepare() {
    setBusy("prepare");
    setError("");
    try {
      const current = await api.overview(dossier, true);
      if (live.current) setOverview(current);
    } catch (e) {
      if (live.current) setError((e as Error).message);
    } finally {
      if (live.current) setBusy(null);
    }
  }

  async function ask(event: React.FormEvent) {
    event.preventDefault();
    setBusy("question");
    setError("");
    setAnswer(null);
    const query = question.trim();
    try {
      const result = await api.generalQuestion(dossier, query, language);
      const current = await api.overview(dossier);
      if (live.current) {
        setOverview(current);
        if (current.revision === result.revision) {
          setAnswer(result);
          setAsked(query);
        }
      }
      const passage = (ref: string): HistoryPassage | null => {
        // Les sources citées arrivent avec la réponse, texte compris ; la synthèse n'en donne que la description.
        const source = result.sources[ref] ?? current.sources[ref];
        return source?.text
          ? {
              document_id: source.document_id,
              name: source.name,
              text: source.text,
              page: source.page,
              start: source.start,
              end: source.end,
              content_kind: source.content_kind ?? null,
              has_original_pdf: source.has_original_pdf,
            }
          : null;
      };
      void workspace?.record(
        "general",
        query,
        {
          claims: result.claims.map((claim) => ({
            text: claim.text,
            sources: claim.source_ids
              .map(passage)
              .filter(Boolean) as HistoryPassage[],
          })),
          limits: result.limits,
        },
        result.claims.length,
      );
    } catch (e) {
      if (live.current) setError((e as Error).message);
    } finally {
      if (live.current) setBusy(null);
    }
  }

  async function openSource(ref: string) {
    setError("");
    try {
      const exact = await api.generalSource(dossier, ref);
      if (live.current) onOpen({ ...exact, page: exact.page || 1 });
    } catch (e) {
      if (live.current) setError((e as Error).message);
    }
  }

  async function pinSource(ref: string, origin: string) {
    if (!workspace) return;
    setError("");
    try {
      const exact = await api.generalSource(dossier, ref);
      if (!exact.text)
        throw new Error("Cette source ne peut pas être épinglée.");
      await workspace.pin({
        document_id: exact.document_id,
        document_name: exact.name,
        text: exact.text,
        origin: "summary",
        page: exact.page,
        content_kind: exact.content_kind,
        has_original_pdf: exact.has_original_pdf,
        question: origin || undefined,
        ...(exact.start !== undefined &&
        exact.end !== undefined &&
        !exact.content_kind
          ? { start: exact.start, end: exact.end }
          : {}),
      });
    } catch (e) {
      if (live.current) setError((e as Error).message);
    }
  }

  function content(
    items: SummaryClaim[],
    limits: string,
    origin = "",
    sources = overview?.sources,
  ) {
    return (
      <>
        {items.length > 0 && (
          <ul className="general-claims">
            {items.map((claim) => (
              <li key={JSON.stringify(claim)}>
                <TranslatableExcerpt
                  dossier={dossier}
                  documentLanguage={documentLanguage}
                  text={claim.text}
                />
                <div className="general-citations">
                  {claim.source_ids.map((ref, index) => {
                    const source = sources?.[ref];
                    if (!source) return null;
                    const label = [
                      source.name,
                      source.page && `p. ${source.page}`,
                      source.content_kind === "image_description" &&
                        t("Description d’image"),
                    ]
                      .filter(Boolean)
                      .join(" · ");
                    const pinned = source.text
                      ? workspace?.find(source.document_id, source.text)
                      : undefined;
                    return (
                      <span className="general-citation-group" key={ref}>
                        <button
                          type="button"
                          className="general-citation"
                          title={label}
                          aria-label={`${t("Source")} ${index + 1} · ${label}`}
                          onClick={() => void openSource(ref)}
                        >
                          <FileText size={13} aria-hidden="true" />{" "}
                          {t("Source")} {index + 1}
                          {source.page && ` · p. ${source.page}`}
                        </button>
                        {workspace && (
                          <button
                            type="button"
                            className="general-citation-pin"
                            aria-pressed={!!pinned}
                            title={t(
                              pinned
                                ? "Dans le carnet"
                                : "Épingler cette source",
                            )}
                            aria-label={`${t(pinned ? "Dans le carnet" : "Épingler cette source")} · ${t("Source")} ${index + 1}`}
                            disabled={!!pinned}
                            onClick={() => void pinSource(ref, origin)}
                          >
                            <Pin size={13} aria-hidden="true" />
                          </button>
                        )}
                      </span>
                    );
                  })}
                </div>
              </li>
            ))}
          </ul>
        )}
        {limits && (
          <aside className="general-limits">
            <strong>{t("Réserves et limites")}</strong>
            <TranslatableExcerpt
              key={limits}
              dossier={dossier}
              documentLanguage={documentLanguage}
              text={limits}
            />
          </aside>
        )}
      </>
    );
  }

  function disclosure(node: SummaryNode, fallbackTitle?: string) {
    const title = fallbackTitle ?? node.title;
    const translateTitle = !fallbackTitle && !node.document_id;
    return (
      <ExcerptTranslations
        key={node.key}
        dossier={dossier}
        documentLanguage={documentLanguage}
        translateLabel={t("Traduire le titre")}
        text={translateTitle ? title : ""}
      >
        {(translatedTitle, controls) => {
          return (
            <details className="general-disclosure">
              <summary>
                <span dir="auto" lang={translatedTitle ? language : undefined}>
                  {translatedTitle ?? title}
                </span>
              </summary>
              <div className="general-disclosure-body">
                {controls}
                {content(node.claims, node.limits)}
                {node.children.map((child, i) =>
                  disclosure(
                    child,
                    child.title === "Extrait du document"
                      ? `${t("Section")} ${i + 1}`
                      : undefined,
                  ),
                )}
              </div>
            </details>
          );
        }}
      </ExcerptTranslations>
    );
  }

  const tree = overview?.tree;
  const preparing = overview?.status === "preparing" || busy === "prepare";
  const failed = overview?.status === "error";
  const meta = (value: string, count: number) => (
    <span className="general-meta-item">
      {value} <strong>{count}</strong>
    </span>
  );

  return (
    <section className="general-panel" aria-label={t("Vue d’ensemble")}>
      <nav
        className="search-modes"
        aria-label={t("Affichage de la vue d’ensemble")}
      >
        <button
          type="button"
          aria-pressed={view === "summary"}
          onClick={() => setView("summary")}
        >
          {t("Synthèse")}
        </button>
        <button
          type="button"
          aria-pressed={view === "chronology"}
          onClick={() => setView("chronology")}
        >
          {t("Chronologie")}
        </button>
      </nav>
      {error && (
        <p className="error-message general-error" role="alert">
          {t(error)}
        </p>
      )}
      {view === "chronology" ? (
        <ChronologyPanel
          dossier={dossier}
          documentLanguage={documentLanguage}
          onOpen={onOpen}
          workspace={workspace}
          onShowNotebook={onShowNotebook}
        />
      ) : (
        <div className="general-layout">
          <div className="general-overview">
            <article className="general-intro">
              <div className="general-card-heading">
                <BookOpen size={20} aria-hidden="true" />
                <h2>{t("Synthèse du dossier")}</h2>
              </div>
              {overview && (
                <div className="general-meta">
                  {meta(t("Documents couverts"), tree ? overview.included : 0)}
                  {!!overview.excluded.length &&
                    meta(t("Documents exclus"), overview.excluded.length)}
                  {overview.generated_at && (
                    <time dateTime={overview.generated_at}>
                      {new Date(overview.generated_at).toLocaleString(
                        language,
                        { dateStyle: "medium", timeStyle: "short" },
                      )}
                    </time>
                  )}
                </div>
              )}
              {!overview && !error && (
                <div className="general-loading" role="status">
                  <span className="sr-only">{t("Chargement…")}</span>
                  <span
                    className="skeleton"
                    style={{ height: 18, width: "92%" }}
                    aria-hidden="true"
                  />
                  <span
                    className="skeleton"
                    style={{ height: 18, width: "78%" }}
                    aria-hidden="true"
                  />
                  <span
                    className="skeleton"
                    style={{ height: 18, width: "85%" }}
                    aria-hidden="true"
                  />
                </div>
              )}
              {tree && (
                <div className="general-summary">
                  {content(tree.claims, tree.limits)}
                </div>
              )}
              {failed && (
                <div className="error-message general-error" role="alert">
                  <span>
                    {t(
                      overview.error === "qwen_unreachable"
                        ? "L’analyse automatique ne répond pas. Réessayez plus tard, ou vérifiez la connexion au serveur distant, puis relancez la synthèse."
                        : "La préparation de la synthèse a échoué. Vous pouvez la relancer.",
                    )}
                  </span>
                  {!preparing && (
                    <Button
                      variant="outline"
                      disabled={busy !== null || !overview.included}
                      onClick={() => void prepare()}
                    >
                      {t("Relancer la préparation")}
                    </Button>
                  )}
                </div>
              )}
              {preparing && (
                <p className="processing-note general-progress" role="status">
                  <LoaderCircle className="spin" size={16} aria-hidden="true" />
                  {t("Synthèse en préparation…")}
                </p>
              )}
              {overview && !tree && !preparing && !failed && (
                <div className="empty-state">
                  <h3>{t("Synthèse indisponible")}</h3>
                  <Button
                    disabled={busy !== null || !overview.included}
                    onClick={() => void prepare()}
                  >
                    {t("Préparer la synthèse")}
                  </Button>
                </div>
              )}
              {tree && (
                <div className="general-note-row">
                  <span className="provenance">
                    <Sparkles size={12} aria-hidden="true" />
                    {t("Résumé automatique")}
                  </span>
                  <p className="general-note">
                    {t(
                      "Synthèse générée : vérifiez les sources. Une omission ne prouve pas une absence dans le dossier.",
                    )}
                  </p>
                  {overview && overview.status !== "ready" && !preparing && (
                    <Button
                      variant="outline"
                      disabled={busy !== null || !overview.included}
                      onClick={() => void prepare()}
                    >
                      {t("Actualiser la synthèse")}
                    </Button>
                  )}
                </div>
              )}
            </article>
            {workspace && onProfile && (
              <NamesCard
                dossier={dossier}
                entities={workspace.data?.entities ?? []}
                onProfile={onProfile}
              />
            )}
            {!!tree?.themes?.length && (
              <section className="general-card">
                <div className="general-card-heading">
                  <Layers3 size={19} aria-hidden="true" />
                  <h2>{t("Thèmes du dossier")}</h2>
                </div>
                {tree.themes.map((theme) =>
                  disclosure({
                    ...theme,
                    children: tree.children.filter(
                      (doc) =>
                        doc.document_id &&
                        theme.document_ids?.includes(doc.document_id),
                    ),
                  }),
                )}
              </section>
            )}
            {!!tree?.children.length && (
              <section className="general-card">
                <div className="general-card-heading">
                  <FileText size={19} aria-hidden="true" />
                  <h2>{t("Résumés des documents")}</h2>
                </div>
                {tree.children.map((doc) => disclosure(doc))}
              </section>
            )}
          </div>
          <div className="general-questions">
            <form className="general-ask" onSubmit={ask}>
              <div className="general-card-heading">
                <MessageSquare size={19} aria-hidden="true" />
                <h2>
                  <label htmlFor="general-question">
                    {t("Question générale")}
                  </label>
                </h2>
              </div>
              <textarea
                id="general-question"
                value={question}
                maxLength={2000}
                placeholder={t(
                  "Quels sont les principaux enjeux de ce dossier ?",
                )}
                onChange={(event) => setQuestion(event.target.value)}
              />
              <div className="general-actions">
                <Button
                  type="submit"
                  disabled={busy !== null || !question.trim() || !tree}
                >
                  {busy === "question" && (
                    <LoaderCircle
                      className="spin"
                      size={16}
                      aria-hidden="true"
                    />
                  )}
                  {t(
                    busy === "question"
                      ? "Réponse en cours…"
                      : "Poser la question",
                  )}
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  disabled={!question.trim()}
                  onClick={() => onSearch(question.trim())}
                >
                  {t("Chercher les passages précis")}
                </Button>
              </div>
            </form>
            {answer && answer.revision === overview?.revision && (
              <article className="general-answer" aria-live="polite">
                <div className="general-card-heading">
                  <h2>{t("Réponse sourcée")}</h2>
                  <span className="provenance">
                    <Sparkles size={12} aria-hidden="true" />
                    {t("Résumé automatique")}
                  </span>
                </div>
                {/* Portée comptée par le serveur : elle ne dépend pas du texte du modèle. */}
                <div className="general-meta">
                  {meta(t("Extraits consultés"), answer.scope.passages)}
                  <span className="general-meta-item">
                    {t("Pièces représentées")}{" "}
                    <strong>
                      {answer.scope.documents} /{" "}
                      {answer.scope.dossier_documents}
                    </strong>
                  </span>
                  {answer.scope.rejected > 0 &&
                    meta(t("Propositions écartées"), answer.scope.rejected)}
                </div>
                {content(answer.claims, answer.limits, asked, answer.sources)}
                <p className="general-note">
                  {t(
                    answer.scope.synthesis
                      ? "Réponse fondée sur ces extraits et sur la synthèse du dossier. Une information qu’elle ne mentionne pas peut figurer dans d’autres passages."
                      : "Réponse fondée sur ces extraits seulement. Une information qu’elle ne mentionne pas peut figurer dans d’autres passages.",
                  )}
                </p>
                {workspace && (
                  <p className="general-note">
                    {t("Question et réponse notées dans le journal du carnet.")}
                  </p>
                )}
              </article>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
