import {
  Ban,
  CalendarClock,
  CalendarPlus,
  CircleCheck,
  CircleHelp,
  FileText,
  Info,
  Link2,
  LoaderCircle,
  MessageSquareQuote,
  UserCheck,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api/client";
import type { WorkspaceApi } from "../hooks/useWorkspace";
import { useLanguage } from "../i18n";
import type {
  Chronology,
  ChronologyMention,
  DocumentLanguage,
  Selection,
  WorkspaceEntity,
  WorkspaceEvent,
  WorkspaceItem,
} from "../types";
import { TranslatableExcerpt } from "./ExcerptTranslations";
import { PinButton } from "./PinButton";
import { useToast } from "./Toast";
import { Button } from "./ui/button";
import { StatusBadge } from "./workspace/shared";

export type ChronologyPanelProps = {
  dossier: string;
  documentLanguage?: DocumentLanguage | null;
  onOpen: (selection: Selection) => void;
  /** Carnet du dossier ; sans lui, la frise ne montre que les mentions automatiques. */
  workspace?: WorkspaceApi;
  onShowNotebook?: () => void;
};

const OPEN_LIMIT = 200;
const MODALITIES = {
  stated: "Affirmé dans la pièce",
  reported: "Rapporté",
  uncertain: "Incertain",
  negated: "Nié",
} as const;
const MODALITY_ICONS = {
  stated: CircleCheck,
  reported: MessageSquareQuote,
  uncertain: CircleHelp,
  negated: Ban,
} as const;

type Row =
  | {
      kind: "mention";
      date: string | null;
      precision: string;
      mention: ChronologyMention;
    }
  | {
      kind: "event";
      date: string | null;
      precision: string;
      event: WorkspaceEvent;
    };

const normalize = (value: string) =>
  value.trim().replace(/\s+/g, " ").toLocaleLowerCase();
const precisionOf = (date: string | null) =>
  !date
    ? "unknown"
    : date.length === 4
      ? "year"
      : date.length === 7
        ? "month"
        : "day";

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

/** Rattache un nom écrit dans une pièce à un protagoniste, comme variante ou comme nouvelle fiche. */
function AttachName({
  name,
  people,
  workspace,
  onDone,
}: {
  name: string;
  people: WorkspaceEntity[];
  workspace: WorkspaceApi;
  onDone: (message: string) => void;
}) {
  const { t } = useLanguage();
  const [open, setOpen] = useState(false);
  const [target, setTarget] = useState(people[0]?.entity_id ?? "");
  const [error, setError] = useState("");
  async function run(action: () => Promise<unknown>, message: string) {
    setError("");
    try {
      await action();
      setOpen(false);
      onDone(message);
    } catch (e) {
      setError((e as Error).message);
    }
  }
  if (!open)
    return (
      <button
        type="button"
        className="name-chip"
        title={t("Rattacher ce nom à un protagoniste")}
        onClick={() => setOpen(true)}
      >
        <bdi>{name}</bdi>
        <Link2 size={12} aria-hidden="true" />
      </button>
    );
  const chosen = people.find((p) => p.entity_id === target);
  return (
    <span
      className="attach-name"
      role="group"
      aria-label={`${t("Rattacher")} ${name}`}
    >
      <bdi>{name}</bdi>
      {people.length > 0 && (
        <>
          <select
            value={target}
            aria-label={t("Protagoniste")}
            onChange={(event) => setTarget(event.currentTarget.value)}
          >
            {people.map((p) => (
              <option key={p.entity_id} value={p.entity_id}>
                {p.name}
              </option>
            ))}
          </select>
          <Button
            type="button"
            variant="outline"
            disabled={!chosen}
            onClick={() =>
              chosen &&
              void run(
                () =>
                  workspace.saveEntity(chosen.entity_id, {
                    kind: chosen.kind,
                    name: chosen.name,
                    description: chosen.description,
                    aliases: [...chosen.aliases, name],
                  }),
                "Nom ajouté comme variante du protagoniste",
              )
            }
          >
            {t("Ajouter comme variante")}
          </Button>
        </>
      )}
      <Button
        type="button"
        variant="outline"
        onClick={() =>
          void run(
            () =>
              workspace.saveEntity(null, {
                kind: "person",
                name,
                description: "",
                aliases: [],
              }),
            "Protagoniste créé dans le carnet",
          )
        }
      >
        {t("Créer un protagoniste")}
      </Button>
      <Button type="button" variant="ghost" onClick={() => setOpen(false)}>
        {t("Annuler")}
      </Button>
      {error && (
        <span role="alert" className="danger-text">
          {t(error)}
        </span>
      )}
    </span>
  );
}

export function ChronologyPanel({
  dossier,
  documentLanguage,
  onOpen,
  workspace,
  onShowNotebook,
}: ChronologyPanelProps) {
  const { t, language } = useLanguage();
  const notify = useToast();
  const [data, setData] = useState<Chronology | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [documentName, setDocumentName] = useState("");
  const [person, setPerson] = useState("");
  const [withDocumentDates, setWithDocumentDates] = useState(false);
  const [showMentions, setShowMentions] = useState(true);
  const [showEvents, setShowEvents] = useState(true);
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

  const notebook = workspace?.data;
  const people = useMemo(
    () => (notebook?.entities ?? []).filter((e) => e.kind === "person"),
    [notebook?.entities],
  );
  /** Nom écrit (normalisé) → protagoniste qui le porte comme nom ou variante. */
  const owners = useMemo(() => {
    const map = new Map<string, WorkspaceEntity>();
    for (const entity of people)
      for (const value of [entity.name, ...entity.aliases])
        map.set(normalize(value), entity);
    return map;
  }, [people]);
  const events = showEvents ? (notebook?.events ?? []) : [];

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
  const unattached = useMemo(() => {
    const counts = new Map<string, number>();
    for (const m of eligible)
      for (const name of new Set(m.persons))
        if (!owners.has(normalize(name)))
          counts.set(name, (counts.get(name) ?? 0) + 1);
    return [...counts].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  }, [eligible, owners]);

  function mentionMatches(m: ChronologyMention) {
    if (!person) return true;
    if (person.startsWith("entity:")) {
      const id = person.slice(7);
      return m.persons.some(
        (name) => owners.get(normalize(name))?.entity_id === id,
      );
    }
    return m.persons.includes(person.slice(5));
  }
  function eventMatches(e: WorkspaceEvent) {
    if (!person) return true;
    return (
      person.startsWith("entity:") && e.entity_ids.includes(person.slice(7))
    );
  }

  const rows: Row[] = [
    ...(showMentions ? eligible.filter(mentionMatches) : []).map(
      (m): Row => ({
        kind: "mention",
        date: m.date_start,
        precision: m.date_start ? m.precision : "unknown",
        mention: m,
      }),
    ),
    ...events.filter(eventMatches).map(
      (e): Row => ({
        kind: "event",
        date: e.date_start,
        precision: precisionOf(e.date_start),
        event: e,
      }),
    ),
  ].sort(
    (a, b) =>
      (a.date ?? "").localeCompare(b.date ?? "") ||
      Number(b.kind === "event") - Number(a.kind === "event"),
  );
  const dated = rows.filter((r) => r.date);
  const undated = rows.filter((r) => !r.date);
  const years = new Map<string, Row[]>();
  for (const r of dated) {
    const year = (r.date as string).slice(0, 4);
    years.set(year, [...(years.get(year) ?? []), r]);
  }

  const preparing = data?.status === "preparing" || busy;
  const errors = data?.coverage?.errors ?? 0;
  const pinnedItem = (m: ChronologyMention): WorkspaceItem | undefined =>
    notebook?.items.find((item) => item.mention_id === m.mention_id);

  function when(start: string, end: string | null) {
    const first = formatDate(start, language);
    return end
      ? `${t("du")} ${first} ${t("au")} ${formatDate(end, language)}`
      : first;
  }

  async function pinMention(m: ChronologyMention) {
    if (!workspace) return undefined;
    return workspace.pin({
      document_id: m.document_id,
      document_name: m.name,
      text: m.quote,
      origin: "chronology",
      page: m.page,
      content_kind: m.content_kind ?? undefined,
      has_original_pdf: m.has_original_pdf,
      mention_id: m.mention_id,
      mention: m,
      ...(m.content_kind ? {} : { start: m.start, end: m.end }),
    });
  }

  async function makeEvent(m: ChronologyMention) {
    if (!workspace) return;
    setError("");
    try {
      const item = pinnedItem(m) ?? (await pinMention(m));
      if (!item) return;
      const entityIds = [
        ...new Set(
          m.persons
            .map((name) => owners.get(normalize(name))?.entity_id)
            .filter(Boolean) as string[],
        ),
      ];
      await workspace.saveEvent(null, {
        title: (m.label || m.date_text).slice(0, 200),
        date_start: m.date_start,
        date_end: m.date_end,
        comment: "",
        status: "to_check",
        entity_ids: entityIds,
        item_ids: [item.item_id],
      });
      notify(
        "Événement ajouté au carnet : relisez-le et corrigez-le si besoin",
        onShowNotebook
          ? {
              action: { label: "Ouvrir le carnet", run: onShowNotebook },
            }
          : undefined,
      );
    } catch (e) {
      if (live.current) setError((e as Error).message);
    }
  }

  function mentionEntry(m: ChronologyMention) {
    const label = [m.name, `p. ${m.page ?? 1}`].join(" · ");
    const item = pinnedItem(m);
    const reused =
      item && notebook?.events.some((e) => e.item_ids.includes(item.item_id));
    const ModalityIcon = MODALITY_ICONS[m.modality];
    return (
      <li
        key={m.mention_id}
        className={`chronology-entry chronology-${m.modality}`}
      >
        <span className="chronology-node" aria-hidden="true" />
        <div className="chronology-when">
          {m.date_start && <strong>{when(m.date_start, m.date_end)}</strong>}
          <bdi className="chronology-written">« {m.date_text} »</bdi>
          <span className="chronology-badge chronology-modality">
            <ModalityIcon size={13} aria-hidden="true" />
            {t(MODALITIES[m.modality])}
          </span>
          {m.derivation === "inferred" && (
            <span
              className="chronology-badge chronology-inferred"
              title={m.inference_note}
            >
              <CalendarClock size={13} aria-hidden="true" />
              {t("Date déduite")}
            </span>
          )}
        </div>
        {m.derivation === "inferred" && m.inference_note && (
          <p className="chronology-inference">{m.inference_note}</p>
        )}
        <p className="chronology-label">
          <span className="provenance">{t("Résumé automatique")}</span>{" "}
          <span dir="auto">{m.label}</span>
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
            {m.persons.map((name) => {
              const owner = owners.get(normalize(name));
              if (owner)
                return (
                  <span
                    key={name}
                    className="name-chip is-attached"
                    title={`${t("Rattaché à")} ${owner.name}`}
                  >
                    <UserCheck size={12} aria-hidden="true" />
                    <bdi>{name}</bdi>
                  </span>
                );
              return workspace && notebook ? (
                <AttachName
                  key={name}
                  name={name}
                  people={people}
                  workspace={workspace}
                  onDone={(message) => notify(message)}
                />
              ) : (
                <span key={name} className="name-chip">
                  <bdi>{name}</bdi>
                </span>
              );
            })}
            {m.places.map((place) => (
              <span key={place} className="name-chip is-place">
                <bdi>{place}</bdi>
              </span>
            ))}
          </p>
        )}
        <div className="chronology-actions">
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
            <FileText size={13} aria-hidden="true" />{" "}
            {t("Voir dans le document")} · {label}
          </button>
          {workspace && (
            <>
              <PinButton
                pinned={item}
                onPin={() =>
                  void pinMention(m).catch((e) =>
                    setError((e as Error).message),
                  )
                }
                onUnpin={() =>
                  item &&
                  void workspace
                    .removeItem(item.item_id)
                    .catch((e) => setError((e as Error).message))
                }
              />
              {item && <StatusBadge status={item.status} />}
              {reused ? (
                <span className="chronology-reused">
                  {t("Reprise dans un événement du carnet")}
                </span>
              ) : (
                <Button
                  type="button"
                  variant="ghost"
                  onClick={() => void makeEvent(m)}
                >
                  <CalendarPlus size={15} aria-hidden="true" />
                  {t("En faire un événement")}
                </Button>
              )}
            </>
          )}
        </div>
      </li>
    );
  }

  function eventEntry(e: WorkspaceEvent) {
    const entityNames = e.entity_ids
      .map((id) => notebook?.entities.find((x) => x.entity_id === id)?.name)
      .filter(Boolean);
    return (
      <li
        key={e.event_id}
        className="chronology-entry chronology-own-event"
        data-status={e.status}
      >
        <span className="chronology-node" aria-hidden="true" />
        <div className="chronology-when">
          {e.date_start && <strong>{when(e.date_start, e.date_end)}</strong>}
          <span className="provenance provenance-mine">
            {t("Événement établi par l’enquêteur")}
          </span>
          <StatusBadge status={e.status} />
        </div>
        <p className="chronology-event-title" dir="auto">
          {e.title}
        </p>
        {entityNames.length > 0 && (
          <p className="chronology-names">{entityNames.join(", ")}</p>
        )}
        {e.comment && (
          <p className="chronology-event-comment" dir="auto">
            {e.comment}
          </p>
        )}
        {onShowNotebook && (
          <Button type="button" variant="ghost" onClick={onShowNotebook}>
            {t("Modifier dans le carnet")}
          </Button>
        )}
      </li>
    );
  }

  const entry = (row: Row) =>
    row.kind === "mention" ? mentionEntry(row.mention) : eventEntry(row.event);

  function year([label, items]: [string, Row[]]) {
    const months = new Map<string, Row[]>();
    for (const r of items.filter((r) => r.precision !== "year"))
      months.set((r.date as string).slice(0, 7), [
        ...(months.get((r.date as string).slice(0, 7)) ?? []),
        r,
      ]);
    const yearly = items.filter((r) => r.precision === "year");
    const mentionCount = items.filter((r) => r.kind === "mention").length;
    const eventCount = items.length - mentionCount;
    return (
      <details
        className="chronology-year"
        key={label}
        open={rows.length <= OPEN_LIMIT}
      >
        <summary>
          <span>{label}</span>
          <span className="chronology-count">
            {mentionCount > 0 && (
              <>
                {mentionCount} {t("mentions")}
              </>
            )}
            {mentionCount > 0 && eventCount > 0 && " · "}
            {eventCount > 0 && (
              <>
                {eventCount} {t("événement(s) établi(s)")}
              </>
            )}
          </span>
        </summary>
        {yearly.length > 0 && (
          <ul className="chronology-list">{yearly.map(entry)}</ul>
        )}
        {[...months].map(([month, list]) => (
          <section key={month}>
            <h3 className="chronology-month">
              {new Intl.DateTimeFormat(language, {
                timeZone: "UTC",
                month: "long",
              }).format(
                new Date(Date.UTC(2000, Number(month.slice(5)) - 1, 1)),
              )}
            </h3>
            <ul className="chronology-list">{list.map(entry)}</ul>
          </section>
        ))}
      </details>
    );
  }

  return (
    <section className="chronology-panel" aria-label={t("Chronologie")}>
      {error && (
        <p className="error-message" role="alert">
          {t(error)}
        </p>
      )}
      <p className="notice chronology-banner" role="note">
        <Info size={16} aria-hidden="true" />
        <span>
          {t(
            "Mentions datées relevées automatiquement dans les pièces. Chaque entrée cite un passage : ce n’est pas un fait établi. Une date absente de cette frise n’est pas absente du dossier.",
          )}
        </span>
      </p>
      <div className="general-meta">
        {data && (
          <span className="general-meta-item">
            {t("Documents couverts")}{" "}
            <strong>{data.coverage ? data.included : 0}</strong>
          </span>
        )}
        {!!data?.excluded.length && (
          <span className="general-meta-item">
            {t("Documents exclus")} <strong>{data.excluded.length}</strong>
          </span>
        )}
        {data?.coverage && (
          <>
            <span className="general-meta-item">
              {t("Sections lues")} <strong>{data.coverage.units}</strong>
            </span>
            {data.coverage.errors > 0 && (
              <span className="general-meta-item is-alert">
                {t("Sections en erreur")}{" "}
                <strong>{data.coverage.errors}</strong>
              </span>
            )}
            {data.coverage.rejected > 0 && (
              <span className="general-meta-item">
                {t("Citations rejetées")}{" "}
                <strong>{data.coverage.rejected}</strong>
              </span>
            )}
            {(data.ignored ?? 0) > 0 && (
              <span
                className="general-meta-item"
                title={t(
                  "Une durée ou une heure relevée sans date ne situe rien dans le temps : elle n’est pas affichée.",
                )}
              >
                {t("Durées et heures sans date écartées")}{" "}
                <strong>{data.ignored}</strong>
              </span>
            )}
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
      </div>
      {!data && !error && (
        <div className="chronology-loading" role="status">
          <span className="sr-only">{t("Chargement…")}</span>
          {[0, 1, 2].map((i) => (
            <span
              key={i}
              className="skeleton"
              style={{ height: 76 }}
              aria-hidden="true"
            />
          ))}
        </div>
      )}
      {data?.status === "error" && (
        <div className="error-message" role="alert">
          <span>
            {t(
              data.error === "qwen_unreachable"
                ? "L’analyse automatique ne répond pas. Réessayez plus tard, ou vérifiez la connexion au serveur distant, puis relancez la chronologie."
                : "La préparation de la chronologie a échoué. Vous pouvez la relancer.",
            )}
          </span>
          {!preparing && data.included > 0 && (
            <Button variant="outline" onClick={() => void prepare()}>
              {t("Relancer la préparation")}
            </Button>
          )}
        </div>
      )}
      {preparing && (
        <div className="processing-note chronology-progress" role="status">
          <LoaderCircle className="spin" size={16} aria-hidden="true" />
          <span>{t("Chronologie en préparation…")}</span>
          {data?.progress && (
            <>
              <progress
                value={data.progress.done}
                max={Math.max(data.progress.total, 1)}
                aria-label={t("Progression")}
              />
              <strong>
                {data.progress.done} / {data.progress.total}
              </strong>
            </>
          )}
        </div>
      )}
      {data &&
        !preparing &&
        data.status === "missing" &&
        data.included > 0 &&
        !data.coverage && (
          <div className="empty-state">
            <CalendarClock size={22} aria-hidden="true" />
            <h3>{t("Chronologie")}</h3>
            <Button onClick={() => void prepare()}>
              {t("Préparer la chronologie")}
            </Button>
          </div>
        )}
      {data &&
        !preparing &&
        data.included > 0 &&
        data.status !== "error" &&
        (data.coverage || data.status !== "missing") &&
        (data.status !== "ready" || errors > 0) && (
          <Button className="chronology-prepare" onClick={() => void prepare()}>
            {t(
              errors > 0
                ? "Compléter la chronologie"
                : "Préparer la chronologie",
            )}
          </Button>
        )}
      {data && !preparing && data.status === "missing" && !data.included && (
        <p className="empty-state">
          {t("Aucun document publié dans ce dossier.")}
        </p>
      )}
      {(data?.coverage || (notebook?.events.length ?? 0) > 0) && (
        <>
          <div className="chronology-filters">
            <label className="chronology-select">
              <FileText size={14} aria-hidden="true" />
              <span>{t("Document")}</span>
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
            <label className="chronology-select">
              <UserCheck size={14} aria-hidden="true" />
              <span>{t("Personne citée")}</span>
              <select
                value={person}
                onChange={(event) => setPerson(event.target.value)}
              >
                <option value="">{t("Toutes les personnes")}</option>
                {people.length > 0 && (
                  <optgroup label={t("Protagonistes du carnet")}>
                    {people.map((p) => (
                      <option key={p.entity_id} value={`entity:${p.entity_id}`}>
                        {p.name}
                      </option>
                    ))}
                  </optgroup>
                )}
                {unattached.length > 0 && (
                  <optgroup label={t("Noms non rattachés")}>
                    {unattached.map(([name, count]) => (
                      <option key={name} value={`name:${name}`}>
                        {name} ({count})
                      </option>
                    ))}
                  </optgroup>
                )}
              </select>
            </label>
            <fieldset className="chronology-show">
              <legend className="sr-only">{t("Afficher")}</legend>
              <label className="ask-toggle">
                <input
                  type="checkbox"
                  checked={showMentions}
                  onChange={(event) => setShowMentions(event.target.checked)}
                />
                {t("Mentions automatiques")}
              </label>
              {workspace && (
                <label className="ask-toggle">
                  <input
                    type="checkbox"
                    checked={showEvents}
                    onChange={(event) => setShowEvents(event.target.checked)}
                  />
                  {t("Mes événements")}
                </label>
              )}
              <label className="ask-toggle">
                <input
                  type="checkbox"
                  checked={withDocumentDates}
                  onChange={(event) =>
                    setWithDocumentDates(event.target.checked)
                  }
                />
                {t("Dates de rédaction des pièces")}
              </label>
            </fieldset>
          </div>
          {!rows.length && (
            <p className="empty-state">{t("Aucune mention à afficher.")}</p>
          )}
          <div className="chronology-timeline">{[...years].map(year)}</div>
          {undated.length > 0 && (
            <details
              className="chronology-year"
              open={rows.length <= OPEN_LIMIT}
            >
              <summary>
                <span>{t("Sans date exploitable")}</span>
                <span className="chronology-count">{undated.length}</span>
              </summary>
              <ul className="chronology-list">{undated.map(entry)}</ul>
            </details>
          )}
        </>
      )}
    </section>
  );
}
