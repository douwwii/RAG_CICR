import { useEffect, useId, useState } from "react";
import { Download } from "lucide-react";
import { api } from "../../api/client";
import { useLanguage } from "../../i18n";
import type { AudioTranscript, SourceDocument } from "../../types";
import { AudioPlayer, audioTime } from "../AudioPlayer";
import { Button } from "../ui/button";

export function AudioTab({
  dossier,
  document,
  readOnly,
  onPublished,
}: {
  dossier: string;
  document: SourceDocument;
  readOnly: boolean;
  onPublished: () => Promise<void>;
}) {
  const { t } = useLanguage();
  const id = document.document_id;
  const status = document.status;
  const selectId = useId();
  const textId = useId();
  const [transcript, setTranscript] = useState<AudioTranscript | null>(null);
  const [index, setIndex] = useState(0);
  const [edits, setEdits] = useState<Record<number, string>>({});
  const [reviewed, setReviewed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    setTranscript(null);
    if (status !== "done") return;
    const controller = new AbortController();
    api.source(dossier, id, controller.signal).then(
      (source) => {
        if (controller.signal.aborted || !source.audio) return;
        setTranscript(source.audio);
        setEdits({});
        setReviewed(source.audio.reviewed);
        setError("");
      },
      (e: Error) => {
        if (!controller.signal.aborted) setError(e.message);
      },
    );
    return () => controller.abort();
  }, [dossier, id, status, document.audio_revision]);

  if (status !== "done") {
    return (
      <p className={status === "error" ? "error-message" : "muted"}>
        {t(document.job?.error ?? document.job?.stage ?? "En attente")}
      </p>
    );
  }
  if (!transcript) {
    return <p className={error ? "error-message" : "muted"}>{t(error || "Chargement…")}</p>;
  }
  const cue = transcript.cues[index];

  async function publish(revision: string) {
    setSaving(true);
    setError("");
    try {
      await api.publishAudio(dossier, id, { revision, edits, reviewed });
      await onPublished();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="sheet-block audio-transcript">
      <p className="muted">
        {transcript.model}
        {!transcript.reviewed && (
          <span className="piece-unreviewed"> · {t("Transcription non relue")}</span>
        )}
      </p>
      <AudioPlayer dossier={dossier} document={id} at={cue.start_ms} />
      <div className="audio-cue-nav">
        <label htmlFor={selectId}>{t("Passage audio")}</label>
        <select id={selectId} value={index} onChange={(event) => setIndex(Number(event.target.value))}>
          {transcript.cues.map((part, i) => (
            <option key={part.index} value={i}>
              {audioTime(part.start_ms)} – {audioTime(part.end_ms)}
            </option>
          ))}
        </select>
      </div>
      <label htmlFor={textId}>{t("Transcription")}</label>
      <textarea
        id={textId}
        dir="auto"
        rows={5}
        value={edits[cue.index] ?? cue.text}
        readOnly={readOnly || saving}
        onChange={(event) => {
          const value = event.target.value;
          setEdits((old) => {
            const next = { ...old };
            if (value === cue.text) delete next[cue.index];
            else next[cue.index] = value;
            return next;
          });
        }}
      />
      <div className="audio-review-actions">
        {!readOnly && (
          <>
            <label>
              <input type="checkbox" checked={reviewed} disabled={saving}
                onChange={(event) => setReviewed(event.target.checked)} />
              {t("J’ai relu toute la transcription.")}
            </label>
            <Button type="button" disabled={saving || (!Object.keys(edits).length && reviewed === transcript.reviewed)}
              onClick={() => void publish(transcript.revision)}>
              {t("Publier dans la recherche")}
            </Button>
          </>
        )}
        <Button asChild variant="ghost">
          <a href={api.audioText(dossier, id)} download={document.name.replace(/\.[^.]+$/, "") + ".txt"}>
            <Download size={15} aria-hidden="true" />
            {t("Télécharger la transcription horodatée")}
          </a>
        </Button>
      </div>
      {error && <p className="error-message" role="alert">{t(error)}</p>}
    </section>
  );
}
