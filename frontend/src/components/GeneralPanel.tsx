import { BookOpen, ChevronDown, FileText, Layers3, LoaderCircle, MessageSquare } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import { useLanguage } from "../i18n";
import type { Overview, Selection, SummaryClaim, SummaryNode } from "../types";
import { ExcerptText, ExcerptTranslations } from "./ExcerptTranslations";
import { Button } from "./ui/button";

export function GeneralPanel({ dossier, onOpen, onSearch }: {
  dossier: string;
  onOpen: (selection: Selection) => void;
  onSearch: (question: string) => void;
}) {
  const { t, language } = useLanguage();
  const [overview, setOverview] = useState<Overview | null>(null);
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState<(Pick<SummaryNode, "claims" | "limits"> & { revision: string }) | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<"prepare" | "question" | null>(null);
  const live = useRef(true);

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
    return () => { active = false; live.current = false; clearTimeout(timer); };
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
    try {
      const result = await api.generalQuestion(dossier, question.trim(), language);
      const current = await api.overview(dossier);
      if (live.current) {
        setOverview(current);
        if (current.revision === result.revision) setAnswer(result);
      }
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

  function content(items: SummaryClaim[], limits: string, translations: ReadonlyMap<string, string>) {
    return <>
      {items.length > 0 && <ul className="general-claims">{items.map(claim => (
        <li key={JSON.stringify(claim)}>
          <ExcerptText original={claim.text} translation={translations.get(claim.text)} />
          <div className="general-citations">{claim.source_ids.map((ref, index) => {
            const source = overview?.sources[ref];
            if (!source) return null;
            const label = [source.name, source.page && `p. ${source.page}`,
              source.content_kind === "image_description" && t("Description d’image")].filter(Boolean).join(" · ");
            return <button type="button" className="general-citation" key={ref}
              title={label} aria-label={`${t("Source")} ${index + 1} · ${label}`}
              onClick={() => void openSource(ref)}>
              <FileText size={13} aria-hidden="true" /> {t("Source")} {index + 1}{source.page && ` · p. ${source.page}`}
            </button>;
          })}</div>
        </li>
      ))}</ul>}
      {limits && <aside className="general-limits">
        <strong>{t("Réserves et limites")}</strong>
        <ExcerptText original={limits} translation={translations.get(limits)} />
      </aside>}
    </>;
  }

  function translatableContent(items: SummaryClaim[], limits: string, key: string, label: string) {
    return <ExcerptTranslations key={JSON.stringify([language, overview?.revision, key])}
      dossier={dossier} excerpts={[...items.map((item) => item.text), limits]} translateLabel={label}>
      {(translations, controls) => <>{controls}{content(items, limits, translations)}</>}
    </ExcerptTranslations>;
  }

  function disclosure(node: SummaryNode, fallbackTitle?: string) {
    const title = fallbackTitle ?? node.title;
    const translateTitle = !fallbackTitle && !node.document_id;
    return <ExcerptTranslations key={JSON.stringify([language, overview?.revision, node.key])}
      dossier={dossier} translateLabel={t("Traduire cette section")}
      excerpts={[translateTitle ? title : "", ...node.claims.map((claim) => claim.text), node.limits]}>
      {(translations, controls) => {
        const translatedTitle = translateTitle ? translations.get(title) : undefined;
        return <details className="general-disclosure">
          <summary>
            <span dir="auto" lang={translatedTitle ? language : undefined}>{translatedTitle ?? title}</span>
            <ChevronDown size={16} aria-hidden="true" />
          </summary>
          <div className="general-disclosure-body">
            {controls}
            {content(node.claims, node.limits, translations)}
            {node.children.map((child, i) => disclosure(child, child.title === "Extrait du document"
              ? `${t("Section")} ${i + 1}` : undefined))}
          </div>
        </details>;
      }}
    </ExcerptTranslations>;
  }

  const tree = overview?.tree;
  const preparing = overview?.status === "preparing" || busy === "prepare";

  return <section className="general-panel" aria-label={t("Général")}>
    {error && <p className="general-error" role="alert">{error}</p>}
    <div className="general-layout">
      <div className="general-overview">
        <article className="general-card general-intro">
          <div className="general-card-heading">
            <BookOpen size={20} aria-hidden="true" />
            <h2>{t("Synthèse du dossier")}</h2>
          </div>
          <div className="general-meta">
            {overview && <span>{t("Documents couverts")} <strong>{tree ? overview.included : 0}</strong></span>}
            {!!overview?.excluded.length && <span>{t("Documents exclus")} <strong>{overview.excluded.length}</strong></span>}
            {overview?.generated_at && <time dateTime={overview.generated_at}>
              {new Date(overview.generated_at).toLocaleString(language, { dateStyle: "medium", timeStyle: "short" })}
            </time>}
          </div>
          {tree ? translatableContent(tree.claims, tree.limits, tree.key, t("Traduire la synthèse"))
            : !preparing && <p>{t(overview ? "Synthèse indisponible" : "Chargement…")}</p>}
          {preparing && <p className="general-progress" role="status"><LoaderCircle size={16} aria-hidden="true" />{t("Synthèse en préparation…")}</p>}
          {overview && overview.status !== "ready" && !preparing && <Button
            disabled={busy !== null || !overview.included} onClick={() => void prepare()}>
            {t(tree ? "Actualiser la synthèse" : "Préparer la synthèse")}
          </Button>}
          {tree && <p className="general-note">{t("Synthèse générée : vérifiez les sources. Une omission ne prouve pas une absence dans le dossier.")}</p>}
        </article>
        {!!tree?.themes?.length && <section className="general-card">
          <div className="general-card-heading"><Layers3 size={19} aria-hidden="true" /><h2>{t("Thèmes du dossier")}</h2></div>
          {tree.themes.map(theme => disclosure({
            ...theme,
            children: tree.children.filter(doc => doc.document_id && theme.document_ids?.includes(doc.document_id)),
          }))}
        </section>}
        {!!tree?.children.length && <section className="general-card">
          <div className="general-card-heading"><FileText size={19} aria-hidden="true" /><h2>{t("Résumés des documents")}</h2></div>
          {tree.children.map(doc => disclosure(doc))}
        </section>}
      </div>
      <div className="general-questions">
        <form className="general-card" onSubmit={ask}>
          <div className="general-card-heading"><MessageSquare size={19} aria-hidden="true" />
            <h2><label htmlFor="general-question">{t("Question générale")}</label></h2>
          </div>
          <textarea id="general-question" value={question} maxLength={2000}
            placeholder={t("Quels sont les principaux enjeux de ce dossier ?")} onChange={event => setQuestion(event.target.value)} />
          <div className="general-actions">
            <Button type="submit" disabled={busy !== null || !question.trim() || !tree}>
              {busy === "question" && <LoaderCircle className="general-spinner" size={16} aria-hidden="true" />}
              {t(busy === "question" ? "Réponse en cours…" : "Poser la question")}
            </Button>
            <Button type="button" variant="outline" disabled={!question.trim()}
              onClick={() => onSearch(question.trim())}>{t("Approfondir en recherche")}</Button>
          </div>
        </form>
        {answer && answer.revision === overview?.revision && <article className="general-card" aria-live="polite">
          <div className="general-card-heading"><h2>{t("Réponse sourcée")}</h2></div>
          {translatableContent(answer.claims, answer.limits, "answer", t("Traduire la réponse"))}
        </article>}
      </div>
    </div>
  </section>;
}
