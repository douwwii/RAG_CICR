import { FileText, LoaderCircle } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api/client";
import { useLanguage } from "../i18n";
import type {
  Chronology,
  ChronologyMention,
  DocumentLanguage,
  Selection,
} from "../types";
import { TranslatableExcerpt } from "./ExcerptTranslations";
import { Button } from "./ui/button";

export type ChronologyPanelProps = {
  dossier: string;
  documentLanguage?: DocumentLanguage | null;
  onOpen: (selection: Selection) => void;
};

const OPEN_LIMIT = 200;
const MODALITIES = {
  stated: "Affirmé dans la pièce",
  reported: "Rapporté",
  uncertain: "Incertain",
  negated: "Nié",
} as const;

function formatDate(value: string, language: string) {
  const [year, month, day] = value.split("-").map(Number);
  const options: Intl.DateTimeFormatOptions = {
    timeZone: "UTC",
    year: "numeric",
  };
  if (month) options.month = "long";
  if (day) options.day = "numeric";
  return new Intl.DateTimeFormat(language, options).format(
    new Date(Date.UTC(year, (month || 1) - 1, day || 1)),
  );
}

export function ChronologyPanel({
  dossier,
  documentLanguage,
  onOpen,
}: ChronologyPanelProps) {
  const { t, language } = useLanguage();
  const [data, setData] = useState<Chronology | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [documentName, setDocumentName] = useState("");
  const [person, setPerson] = useState("");
  const [withDocumentDates, setWithDocumentDates] = useState(false);
  const live = useRef(true);

  useEffect(() => {
    live.current = true;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const value = await api.chronology(dossier);
        if (active) setData(value);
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
    setBusy(true);
    setError("");
    try {
      const current = await api.chronology(dossier, true);
      if (live.current) setData(current);
    } catch (e) {
      if (live.current) setError((e as Error).message);
    } finally {
      if (live.current) setBusy(false);
    }
  }

  const mentions = data?.mentions ?? [];
  const names = useMemo(
    () => [...new Set(mentions.map((m) => m.name))].sort(),
    [mentions],
  );
  const eligible = useMemo(
    () =>
      mentions.filter(
        (m) =>
          (!documentName || m.name === documentName) &&
          (withDocumentDates || m.date_role !== "document"),
      ),
    [mentions, documentName, withDocumentDates],
  );
  const persons = useMemo(() => {
    const counts = new Map<string, number>();
    for (const m of eligible)
      for (const name of new Set(m.persons))
        counts.set(name, (counts.get(name) ?? 0) + 1);
    return [...counts].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  }, [eligible]);
  const shown = eligible.filter((m) => !person || m.persons.includes(person));
  const dated = shown.filter((m) => m.date_start);
  const undated = shown.filter((m) => !m.date_start);
  const years = useMemo(() => {
    const groups = new Map<string, ChronologyMention[]>();
    for (const m of dated) {
      const year = (m.date_start as string).slice(0, 4);
      groups.set(year, [...(groups.get(year) ?? []), m]);
    }
    return [...groups];
  }, [dated]);

  const preparing = data?.status === "preparing" || busy;
  const errors = data?.coverage?.errors ?? 0;

  function when(m: ChronologyMention) {
    const start = formatDate(m.date_start as string, language);
    if (!m.date_end) return start;
    return `${t("du")} ${start} ${t("au")} ${formatDate(m.date_end, language)}`;
  }

  function entry(m: ChronologyMention) {
    const label = [m.name, `p. ${m.page ?? 1}`].join(" · ");
    return (
      <li
        key={m.mention_id}
        className={`chronology-entry chronology-${m.modality}`}
      >
        <div className="chronology-when">
          {m.date_start && <strong>{when(m)}</strong>}
          <bdi className="chronology-written">« {m.date_text} »</bdi>
          <span className="chronology-badge">{t(MODALITIES[m.modality])}</span>
          {m.derivation === "inferred" && (
            <span
              className="chronology-badge chronology-inferred"
              title={m.inference_note}
            >
              {t("Date déduite")}
            </span>
          )}
        </div>
        {m.derivation === "inferred" && m.inference_note && (
          <p className="chronology-inference">{m.inference_note}</p>
        )}
        <p className="chronology-label">
          <span>{t("Résumé automatique")}</span> {m.label}
        </p>
        <blockquote className="chronology-quote">
          <TranslatableExcerpt
            dossier={dossier}
            documentLanguage={documentLanguage}
            text={m.quote}
          />
        </blockquote>
        {m.speaker && (
          <p className="chronology-speaker">
            {t("Selon :")} {m.speaker}
          </p>
        )}
        {(m.persons.length > 0 || m.places.length > 0) && (
          <p className="chronology-names">
            {[...m.persons, ...m.places].join(" · ")}
          </p>
        )}
        <button
          type="button"
          className="general-citation"
          title={label}
          onClick={() =>
            onOpen({
              document_id: m.document_id,
              name: m.name,
              page: m.page ?? 1,
              start: m.start,
              end: m.end,
              text: m.quote,
              content_kind: m.content_kind ?? undefined,
              has_original_pdf: m.has_original_pdf,
            })
          }
        >
          <FileText size={13} aria-hidden="true" /> {t("Voir dans le document")}{" "}
          · {label}
        </button>
      </li>
    );
  }

  function year([label, items]: [string, ChronologyMention[]]) {
    const months = new Map<string, ChronologyMention[]>();
    for (const m of items.filter((m) => m.precision !== "year"))
      months.set((m.date_start as string).slice(0, 7), [
        ...(months.get((m.date_start as string).slice(0, 7)) ?? []),
        m,
      ]);
    const yearly = items.filter((m) => m.precision === "year");
    return (
      <details
        className="chronology-year"
        key={label}
        open={shown.length <= OPEN_LIMIT}
      >
        <summary>
          <span>{label}</span>
          <span className="chronology-count">
            {items.length} {t("mentions")}
          </span>
        </summary>
        {yearly.length > 0 && (
          <ul className="chronology-list">{yearly.map(entry)}</ul>
        )}
        {[...months].map(([month, list]) => (
          <section key={month}>
            <h4 className="chronology-month">
              {new Intl.DateTimeFormat(language, { timeZone: "UTC", month: "long" }).format(
                new Date(Date.UTC(2000, Number(month.slice(5)) - 1, 1)),
              )}
            </h4>
            <ul className="chronology-list">{list.map(entry)}</ul>
          </section>
        ))}
      </details>
    );
  }

  return (
    <section className="chronology-panel" aria-label={t("Chronologie")}>
      {error && (
        <p className="general-error" role="alert">
          {error}
        </p>
      )}
      <p className="chronology-banner" role="note">
        {t(
          "Mentions datées relevées automatiquement dans les pièces. Chaque entrée cite un passage : ce n’est pas un fait établi. Une date absente de cette frise n’est pas absente du dossier.",
        )}
      </p>
      <div className="general-meta">
        {data && (
          <span>
            {t("Documents couverts")}{" "}
            <strong>{data.coverage ? data.included : 0}</strong>
          </span>
        )}
        {!!data?.excluded.length && (
          <span>
            {t("Documents exclus")} <strong>{data.excluded.length}</strong>
          </span>
        )}
        {data?.coverage && (
          <>
            <span>
              {t("Sections lues")} <strong>{data.coverage.units}</strong>
            </span>
            <span>
              {t("Sections en erreur")} <strong>{data.coverage.errors}</strong>
            </span>
            <span>
              {t("Citations rejetées")}{" "}
              <strong>{data.coverage.rejected}</strong>
            </span>
          </>
        )}
        {data?.generated_at && (
          <time dateTime={data.generated_at}>
            {new Date(data.generated_at).toLocaleString(language, {
              dateStyle: "medium",
              timeStyle: "short",
            })}
          </time>
        )}
        {data?.progress && (
          <span>
            {t("Progression")}{" "}
            <strong>
              {data.progress.done} / {data.progress.total}
            </strong>
          </span>
        )}
      </div>
      {data?.status === "error" && (
        <p className="general-error" role="alert">
          {t(
            data.error === "qwen_unreachable"
              ? "Qwen ne répond pas. Vérifiez le tunnel SSH, puis relancez la chronologie."
              : "La préparation de la chronologie a échoué. Vous pouvez la relancer.",
          )}
        </p>
      )}
      {preparing && (
        <p className="general-progress" role="status">
          <LoaderCircle size={16} aria-hidden="true" />
          {t("Chronologie en préparation…")}
        </p>
      )}
      {data &&
        !preparing &&
        data.included > 0 &&
        (data.status !== "ready" || errors > 0) && (
          <Button onClick={() => void prepare()}>
            {t(
              errors > 0
                ? "Compléter la chronologie"
                : "Préparer la chronologie",
            )}
          </Button>
        )}
      {data && !preparing && data.status === "missing" && !data.included && (
        <p>{t("Aucun document publié dans ce dossier.")}</p>
      )}
      {data?.coverage && (
        <>
          <div className="chronology-filters">
            <label>
              {t("Document")}
              <select
                value={documentName}
                onChange={(event) => setDocumentName(event.target.value)}
              >
                <option value="">{t("Tous les documents")}</option>
                {names.map((name) => (
                  <option key={name} value={name}>
                    {name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              {t("Personne citée")}
              <select
                value={person}
                onChange={(event) => setPerson(event.target.value)}
              >
                <option value="">{t("Toutes les personnes")}</option>
                {persons.map(([name, count]) => (
                  <option key={name} value={name}>
                    {name} ({count})
                  </option>
                ))}
              </select>
            </label>
            <label className="chronology-check">
              <input
                type="checkbox"
                checked={withDocumentDates}
                onChange={(event) => setWithDocumentDates(event.target.checked)}
              />
              {t("Inclure les dates de rédaction des pièces")}
            </label>
          </div>
          {!shown.length && <p>{t("Aucune mention à afficher.")}</p>}
          <div className="chronology-timeline">{years.map(year)}</div>
          {undated.length > 0 && (
            <details
              className="chronology-year"
              open={shown.length <= OPEN_LIMIT}
            >
              <summary>
                <span>{t("Mentions sans date exploitable")}</span>
                <span className="chronology-count">
                  {undated.length} {t("mentions")}
                </span>
              </summary>
              <ul className="chronology-list">{undated.map(entry)}</ul>
            </details>
          )}
        </>
      )}
    </section>
  );
}
