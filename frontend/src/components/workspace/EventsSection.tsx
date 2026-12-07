import { CalendarDays, Pencil, Plus } from "lucide-react";
import { useState, type FormEvent } from "react";
import type { WorkspaceApi } from "../../hooks/useWorkspace";
import { useLanguage } from "../../i18n";
import type { WorkspaceEvent, WorkspaceEventValues } from "../../types";
import { Button } from "../ui/button";
import {
  ConfirmButton,
  ItemPicker,
  LinkedItems,
  StatusBadge,
  StatusChips,
  toggle,
  useRunner,
} from "./shared";

export type EventDraft = WorkspaceEventValues & { id: string | null };

const DATE = /^\d{4}(-\d{2}(-\d{2})?)?$/;

/** Date partielle (AAAA, AAAA-MM, AAAA-MM-JJ) écrite dans la langue de l’interface. */
export function formatPartialDate(value: string, language: string) {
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

export function eventDates(
  event: Pick<WorkspaceEvent, "date_start" | "date_end">,
  language: string,
  t: (s: string) => string,
) {
  if (!event.date_start) return t("Date inconnue");
  const start = formatPartialDate(event.date_start, language);
  return event.date_end
    ? `${t("du")} ${start} ${t("au")} ${formatPartialDate(event.date_end, language)}`
    : start;
}

function dateProblem(draft: EventDraft): string | null {
  for (const value of [draft.date_start, draft.date_end]) {
    if (value && !DATE.test(value))
      return "Écrivez la date sous la forme AAAA, AAAA-MM ou AAAA-MM-JJ.";
  }
  if (draft.date_end && !draft.date_start)
    return "Indiquez une date de début avant la date de fin.";
  if (draft.date_start && draft.date_end && draft.date_end < draft.date_start)
    return "La date de fin précède la date de début.";
  return null;
}

export function EventForm({
  draft,
  setDraft,
  workspace,
  readOnly,
  onDone,
  onError,
}: {
  draft: EventDraft;
  setDraft: (draft: EventDraft) => void;
  workspace: WorkspaceApi;
  readOnly: boolean;
  onDone: () => void;
  onError: (message: string) => void;
}) {
  const { t } = useLanguage();
  const run = useRunner(onError);
  const data = workspace.data!;
  const problem = dateProblem(draft);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!draft.title.trim() || problem) return;
    const { id, ...values } = draft;
    const ok = await run(() =>
      workspace.saveEvent(id, { ...values, title: values.title.trim() }),
    );
    if (ok) onDone();
  }
  return (
    <form
      className="workspace-card workspace-form"
      onSubmit={(event) => void submit(event)}
    >
      <label>
        <span>{t("Ce qui s’est passé")}</span>
        <input
          dir="auto"
          maxLength={200}
          value={draft.title}
          autoFocus
          placeholder={t("Par exemple : Dernier contact téléphonique")}
          onChange={(event) =>
            setDraft({ ...draft, title: event.currentTarget.value })
          }
        />
      </label>
      <div className="workspace-fields">
        <label>
          <span>{t("Date (ou début)")}</span>
          <input
            inputMode="numeric"
            placeholder="2023-06-26"
            value={draft.date_start ?? ""}
            onChange={(event) =>
              setDraft({
                ...draft,
                date_start: event.currentTarget.value.trim() || null,
              })
            }
          />
        </label>
        <label>
          <span>{t("Fin, si c’est une période")}</span>
          <input
            inputMode="numeric"
            placeholder="2023-07"
            value={draft.date_end ?? ""}
            onChange={(event) =>
              setDraft({
                ...draft,
                date_end: event.currentTarget.value.trim() || null,
              })
            }
          />
        </label>
      </div>
      <p
        className={problem ? "workspace-hint is-problem" : "workspace-hint"}
        role={problem ? "alert" : undefined}
      >
        {t(
          problem ??
            "Année seule (2023), mois (2023-06) ou jour (2023-06-26). Laissez vide si la date est inconnue.",
        )}
      </p>
      <StatusChips
        value={draft.status}
        onChange={(status) => setDraft({ ...draft, status })}
      />
      <label>
        <span>{t("Votre annotation")}</span>
        <textarea
          dir="auto"
          rows={2}
          maxLength={5000}
          value={draft.comment}
          onChange={(event) =>
            setDraft({ ...draft, comment: event.currentTarget.value })
          }
        />
      </label>
      {data.entities.length > 0 && (
        <fieldset className="workspace-picker">
          <legend>{t("Protagonistes concernés")}</legend>
          <div className="workspace-picker-list is-inline">
            {data.entities.map((entity) => (
              <label key={entity.entity_id}>
                <input
                  type="checkbox"
                  checked={draft.entity_ids.includes(entity.entity_id)}
                  onChange={(event) =>
                    setDraft({
                      ...draft,
                      entity_ids: toggle(
                        draft.entity_ids,
                        entity.entity_id,
                        event.currentTarget.checked,
                      ),
                    })
                  }
                />
                <span dir="auto">{entity.name}</span>
              </label>
            ))}
          </div>
        </fieldset>
      )}
      <ItemPicker
        items={data.items}
        selected={draft.item_ids}
        disabled={readOnly}
        onChange={(ids) => setDraft({ ...draft, item_ids: ids })}
      />
      <div className="workspace-actions">
        <Button
          type="submit"
          disabled={readOnly || !draft.title.trim() || !!problem}
        >
          {t("Enregistrer l’événement")}
        </Button>
        <Button type="button" variant="ghost" onClick={onDone}>
          {t("Annuler")}
        </Button>
      </div>
    </form>
  );
}

export const emptyEvent: EventDraft = {
  id: null,
  title: "",
  date_start: null,
  date_end: null,
  comment: "",
  status: "to_check",
  entity_ids: [],
  item_ids: [],
};

export function EventsSection({
  workspace,
  readOnly,
  onError,
  onShowItem,
  onChronology,
}: {
  workspace: WorkspaceApi;
  readOnly: boolean;
  onError: (message: string) => void;
  onShowItem: (id: string) => void;
  onChronology: () => void;
}) {
  const { t, language } = useLanguage();
  const run = useRunner(onError);
  const data = workspace.data!;
  const [draft, setDraft] = useState<EventDraft | null>(null);
  const names = new Map(data.entities.map((e) => [e.entity_id, e.name]));
  const form = draft && (
    <EventForm
      draft={draft}
      setDraft={setDraft}
      workspace={workspace}
      readOnly={readOnly}
      onDone={() => setDraft(null)}
      onError={onError}
    />
  );
  return (
    <>
      <div className="workspace-section-actions">
        <Button
          type="button"
          disabled={readOnly || draft?.id === null}
          onClick={() => setDraft(emptyEvent)}
        >
          <Plus size={15} aria-hidden="true" />
          {t("Ajouter un événement")}
        </Button>
        <Button type="button" variant="outline" onClick={onChronology}>
          <CalendarDays size={15} aria-hidden="true" />
          {t("Voir la chronologie du dossier")}
        </Button>
      </div>
      {draft?.id === null && form}
      {!data.events.length && !draft && (
        <div className="empty-state">
          <CalendarDays size={26} aria-hidden="true" />
          <h3>{t("Aucun événement établi")}</h3>
          <p>
            {t(
              "Notez ici les faits que vous tenez pour établis, avec leur date. Depuis la chronologie, « En faire un événement » reprend une date relevée dans une pièce.",
            )}
          </p>
        </div>
      )}
      <ol className="workspace-events">
        {data.events.map((event) =>
          draft?.id === event.event_id ? (
            <li key={event.event_id}>{form}</li>
          ) : (
            <li
              key={event.event_id}
              className="workspace-event"
              data-status={event.status}
            >
              <div className="workspace-event-date">
                {eventDates(event, language, t)}
              </div>
              <article className="workspace-card">
                <header className="workspace-card-head">
                  <strong dir="auto">{event.title}</strong>
                  <StatusBadge status={event.status} />
                </header>
                {event.entity_ids.length > 0 && (
                  <p className="workspace-event-people" dir="auto">
                    {event.entity_ids
                      .map((id) => names.get(id))
                      .filter(Boolean)
                      .join(", ")}
                  </p>
                )}
                {event.comment && (
                  <p className="workspace-body" dir="auto">
                    {event.comment}
                  </p>
                )}
                <LinkedItems
                  ids={event.item_ids}
                  items={data.items}
                  onShow={onShowItem}
                />
                <div className="workspace-actions">
                  <Button
                    type="button"
                    variant="outline"
                    disabled={readOnly}
                    onClick={() =>
                      setDraft({
                        id: event.event_id,
                        title: event.title,
                        date_start: event.date_start,
                        date_end: event.date_end,
                        comment: event.comment,
                        status: event.status,
                        entity_ids: event.entity_ids,
                        item_ids: event.item_ids,
                      })
                    }
                  >
                    <Pencil size={15} aria-hidden="true" />
                    {t("Modifier")}
                  </Button>
                  <ConfirmButton
                    disabled={readOnly}
                    question={t("Supprimer cet événement ?")}
                    onConfirm={() =>
                      void run(() => workspace.removeEvent(event.event_id))
                    }
                  />
                </div>
              </article>
            </li>
          ),
        )}
      </ol>
    </>
  );
}
