import { Pencil, Plus, StickyNote } from "lucide-react";
import { useState, type FormEvent } from "react";
import type { WorkspaceApi } from "../../hooks/useWorkspace";
import { useLanguage } from "../../i18n";
import type { WorkspaceNote } from "../../types";
import { Button } from "../ui/button";
import { ConfirmButton, ItemPicker, LinkedItems, useRunner } from "./shared";

type Draft = {
  id: string | null;
  title: string;
  body: string;
  item_ids: string[];
};

function NoteForm({
  draft,
  setDraft,
  readOnly,
  workspace,
  onDone,
  onError,
}: {
  draft: Draft;
  setDraft: (draft: Draft) => void;
  readOnly: boolean;
  workspace: WorkspaceApi;
  onDone: () => void;
  onError: (message: string) => void;
}) {
  const { t } = useLanguage();
  const run = useRunner(onError);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!draft.title.trim()) return;
    const ok = await run(() =>
      workspace.saveNote(draft.id, {
        title: draft.title.trim(),
        body: draft.body,
        item_ids: draft.item_ids,
      }),
    );
    if (ok) onDone();
  }
  return (
    <form
      className="workspace-card workspace-form"
      onSubmit={(event) => void submit(event)}
    >
      <label>
        <span>{t("Titre")}</span>
        <input
          dir="auto"
          maxLength={200}
          value={draft.title}
          autoFocus
          placeholder={t("Par exemple : Hypothèse sur le dernier trajet")}
          onChange={(event) =>
            setDraft({ ...draft, title: event.currentTarget.value })
          }
        />
      </label>
      <label>
        <span>{t("Texte de la note")}</span>
        <textarea
          dir="auto"
          rows={7}
          maxLength={50000}
          value={draft.body}
          onChange={(event) =>
            setDraft({ ...draft, body: event.currentTarget.value })
          }
        />
      </label>
      <ItemPicker
        items={workspace.data?.items ?? []}
        selected={draft.item_ids}
        disabled={readOnly}
        onChange={(ids) => setDraft({ ...draft, item_ids: ids })}
      />
      <div className="workspace-actions">
        <Button type="submit" disabled={readOnly || !draft.title.trim()}>
          {t("Enregistrer la note")}
        </Button>
        <Button type="button" variant="ghost" onClick={onDone}>
          {t("Annuler")}
        </Button>
      </div>
    </form>
  );
}

export function NotesSection({
  workspace,
  readOnly,
  onError,
  onShowItem,
}: {
  workspace: WorkspaceApi;
  readOnly: boolean;
  onError: (message: string) => void;
  onShowItem: (id: string) => void;
}) {
  const { t, language } = useLanguage();
  const run = useRunner(onError);
  const notes = workspace.data?.notes ?? [];
  const items = workspace.data?.items ?? [];
  const [draft, setDraft] = useState<Draft | null>(null);
  const edit = (note: WorkspaceNote) =>
    setDraft({
      id: note.note_id,
      title: note.title,
      body: note.body,
      item_ids: note.item_ids,
    });
  const form = draft && (
    <NoteForm
      draft={draft}
      setDraft={setDraft}
      readOnly={readOnly}
      workspace={workspace}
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
          onClick={() =>
            setDraft({ id: null, title: "", body: "", item_ids: [] })
          }
        >
          <Plus size={15} aria-hidden="true" />
          {t("Nouvelle note")}
        </Button>
      </div>
      {draft?.id === null && form}
      {!notes.length && !draft && (
        <div className="empty-state">
          <StickyNote size={26} aria-hidden="true" />
          <h3>{t("Aucune note")}</h3>
          <p>
            {t(
              "Écrivez ici vos hypothèses, vos pistes et ce qu’il reste à faire. Une note peut s’appuyer sur des passages épinglés.",
            )}
          </p>
        </div>
      )}
      <div className="workspace-list">
        {notes.map((note) =>
          draft?.id === note.note_id ? (
            <div key={note.note_id}>{form}</div>
          ) : (
            <article
              key={note.note_id}
              className="workspace-card workspace-note"
            >
              <header className="workspace-card-head">
                <strong dir="auto">{note.title}</strong>
                <time dateTime={note.updated_at}>
                  {t("Modifiée le")}{" "}
                  {new Date(note.updated_at).toLocaleString(language, {
                    dateStyle: "medium",
                    timeStyle: "short",
                  })}
                </time>
              </header>
              {note.body && (
                <p className="workspace-body" dir="auto">
                  {note.body}
                </p>
              )}
              <LinkedItems
                ids={note.item_ids}
                items={items}
                onShow={onShowItem}
              />
              <div className="workspace-actions">
                <Button
                  type="button"
                  variant="outline"
                  disabled={readOnly}
                  onClick={() => edit(note)}
                >
                  <Pencil size={15} aria-hidden="true" />
                  {t("Modifier")}
                </Button>
                <ConfirmButton
                  disabled={readOnly}
                  question={t("Supprimer cette note ?")}
                  onConfirm={() =>
                    void run(() => workspace.removeNote(note.note_id))
                  }
                />
              </div>
            </article>
          ),
        )}
      </div>
    </>
  );
}
