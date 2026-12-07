import {
  FileSearch,
  History,
  MessageSquare,
  RotateCcw,
  Search,
} from "lucide-react";
import type { WorkspaceApi } from "../../hooks/useWorkspace";
import { useLanguage } from "../../i18n";
import type {
  HistoryEntry,
  HistoryPassage,
  Selection,
  WorkspaceOrigin,
} from "../../types";
import { PinButton } from "../PinButton";
import { Button } from "../ui/button";
import { ConfirmButton, useRunner } from "./shared";

const kindIcon = {
  search: Search,
  analysis: FileSearch,
  general: MessageSquare,
} as const;
const kindLabel = {
  search: "Recherche",
  analysis: "Analyse de pièces",
  general: "Question sur la vue d’ensemble",
} as const;
const kindOrigin: Record<HistoryEntry["kind"], WorkspaceOrigin> = {
  search: "search",
  analysis: "analysis",
  general: "summary",
};
const coverageLabel = {
  direct: "Des éléments répondent directement",
  partial: "Réponse partielle",
  context: "Contexte disponible",
  none: "Réponse non établie par ces extraits",
  contradictory: "Sources contradictoires",
} as const;

export function passageSelection(
  passage: HistoryPassage,
  dossier: string,
): Selection {
  return {
    dossier_id: dossier,
    document_id: passage.document_id,
    name: passage.name,
    page: passage.page ?? 1,
    start: passage.start,
    end: passage.end,
    text: passage.text,
    content_kind: passage.content_kind ?? undefined,
    has_original_pdf: passage.has_original_pdf,
  };
}

function Passage({
  passage,
  entry,
  dossier,
  workspace,
  readOnly,
  onOpen,
  onError,
}: {
  passage: HistoryPassage;
  entry: HistoryEntry;
  dossier: string;
  workspace: WorkspaceApi;
  readOnly: boolean;
  onOpen: (selection: Selection) => void;
  onError: (message: string) => void;
}) {
  const { t } = useLanguage();
  const run = useRunner(onError);
  const pinned = workspace.find(passage.document_id, passage.text);
  return (
    <li className="journal-passage">
      <div className="journal-passage-source">
        <strong dir="auto">{passage.name}</strong>
        {passage.page && (
          <small>
            {t("Page")} {passage.page}
          </small>
        )}
      </div>
      {passage.description && (
        <p dir="auto" className="journal-description">
          {passage.description}
        </p>
      )}
      <p dir="auto" className="journal-quote">
        {passage.text}
      </p>
      <div className="workspace-actions">
        <Button
          type="button"
          variant="outline"
          onClick={() => onOpen(passageSelection(passage, dossier))}
        >
          {t("Voir dans le document")}
        </Button>
        <PinButton
          pinned={pinned}
          disabled={readOnly}
          onPin={() =>
            void run(() =>
              workspace.pin({
                document_id: passage.document_id,
                document_name: passage.name,
                text: passage.text,
                origin: kindOrigin[entry.kind],
                page: passage.page,
                question: entry.question,
                content_kind: passage.content_kind ?? undefined,
                has_original_pdf: passage.has_original_pdf,
                ...(passage.start !== undefined &&
                passage.end !== undefined &&
                !passage.content_kind
                  ? { start: passage.start, end: passage.end }
                  : {}),
              }),
            )
          }
          onUnpin={() =>
            pinned && void run(() => workspace.removeItem(pinned.item_id))
          }
        />
      </div>
    </li>
  );
}

export function JournalSection({
  dossier,
  workspace,
  readOnly,
  onOpen,
  onReplay,
  onError,
}: {
  dossier: string;
  workspace: WorkspaceApi;
  readOnly: boolean;
  onOpen: (selection: Selection) => void;
  onReplay: (entry: HistoryEntry) => void;
  onError: (message: string) => void;
}) {
  const { t, language } = useLanguage();
  const run = useRunner(onError);
  const history = workspace.data?.history ?? [];
  if (!history.length)
    return (
      <div className="empty-state">
        <History size={26} aria-hidden="true" />
        <h3>{t("Le journal est vide")}</h3>
        <p>
          {t(
            "Chaque recherche, analyse de pièces ou question sur la vue d’ensemble est notée ici automatiquement, avec les passages proposés à ce moment-là. Vous pourrez ainsi retrouver et justifier votre démarche.",
          )}
        </p>
      </div>
    );
  const days = new Map<string, HistoryEntry[]>();
  for (const entry of history) {
    const day = new Date(entry.created_at).toLocaleDateString(language, {
      dateStyle: "full",
    });
    days.set(day, [...(days.get(day) ?? []), entry]);
  }
  return (
    <>
      <div className="workspace-section-actions">
        <p className="workspace-hint">
          {t(
            "Trace automatique : les passages restent tels qu’ils ont été proposés, même si les pièces changent ensuite.",
          )}
        </p>
        <ConfirmButton
          disabled={readOnly}
          label={t("Vider le journal")}
          question={t("Effacer tout le journal de ce dossier ?")}
          onConfirm={() => void run(() => workspace.clearHistory())}
        />
      </div>
      {[...days].map(([day, entries]) => (
        <section key={day} className="journal-day">
          <h3>{day}</h3>
          <ol className="journal-list">
            {entries.map((entry) => {
              const Icon = kindIcon[entry.kind];
              const passages = entry.details.passages ?? [];
              const claims = entry.details.claims ?? [];
              return (
                <li key={entry.entry_id} className="journal-entry">
                  <details>
                    <summary>
                      <Icon size={16} aria-hidden="true" />
                      <span className="journal-kind">
                        {t(kindLabel[entry.kind])}
                      </span>
                      <q dir="auto">{entry.question}</q>
                      <span className="journal-meta">
                        <time dateTime={entry.created_at}>
                          {new Date(entry.created_at).toLocaleTimeString(
                            language,
                            { timeStyle: "short" },
                          )}
                        </time>
                        {" · "}
                        {entry.result_count}{" "}
                        {t(
                          entry.kind === "general"
                            ? "affirmations"
                            : entry.kind === "analysis"
                              ? "constats"
                              : "passages",
                        )}
                        {entry.details.quick && <> · {t("recherche rapide")}</>}
                      </span>
                    </summary>
                    <div className="journal-body">
                      {entry.details.coverage && (
                        <p className="journal-coverage">
                          {t(coverageLabel[entry.details.coverage])}
                        </p>
                      )}
                      {!!entry.details.document_names?.length && (
                        <p className="workspace-hint">
                          {t("Pièces")} :{" "}
                          {entry.details.document_names.join(", ")}
                        </p>
                      )}
                      {passages.length > 0 && (
                        <ol className="journal-passages">
                          {passages.map((passage, index) => (
                            <Passage
                              key={index}
                              passage={passage}
                              entry={entry}
                              dossier={dossier}
                              workspace={workspace}
                              readOnly={readOnly}
                              onOpen={onOpen}
                              onError={onError}
                            />
                          ))}
                        </ol>
                      )}
                      {claims.length > 0 && (
                        <ul className="journal-claims">
                          {claims.map((claim, index) => (
                            <li key={index}>
                              <p dir="auto">{claim.text}</p>
                              {claim.sources.length > 0 && (
                                <ol className="journal-passages">
                                  {claim.sources.map((source, position) => (
                                    <Passage
                                      key={position}
                                      passage={source}
                                      entry={entry}
                                      dossier={dossier}
                                      workspace={workspace}
                                      readOnly={readOnly}
                                      onOpen={onOpen}
                                      onError={onError}
                                    />
                                  ))}
                                </ol>
                              )}
                            </li>
                          ))}
                        </ul>
                      )}
                      {entry.details.limits && (
                        <p className="journal-limits" dir="auto">
                          {entry.details.limits}
                        </p>
                      )}
                      <div className="workspace-actions">
                        <Button
                          type="button"
                          variant="outline"
                          disabled={readOnly}
                          onClick={() => onReplay(entry)}
                        >
                          <RotateCcw size={15} aria-hidden="true" />
                          {t("Reposer la question")}
                        </Button>
                        <ConfirmButton
                          disabled={readOnly}
                          label={t("Effacer")}
                          question={t("Effacer cette entrée du journal ?")}
                          onConfirm={() =>
                            void run(() =>
                              workspace.removeHistory(entry.entry_id),
                            )
                          }
                        />
                      </div>
                    </div>
                  </details>
                </li>
              );
            })}
          </ol>
        </section>
      ))}
    </>
  );
}
