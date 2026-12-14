import { useEffect, useRef } from "react";
import { api } from "../api/client";
import { useLanguage } from "../i18n";

export function audioTime(ms: number) {
  const seconds = Math.floor(ms / 1000);
  const minutes = Math.floor(seconds / 60);
  return `${minutes}:${String(seconds % 60).padStart(2, "0")}`;
}

export function AudioPlayer({
  dossier,
  document,
  at,
}: {
  dossier: string;
  document: string;
  at?: number;
}) {
  const { t } = useLanguage();
  const player = useRef<HTMLAudioElement>(null);
  const url = api.audio(dossier, document);
  useEffect(() => {
    const element = player.current;
    if (element && element.readyState >= 1 && at !== undefined) {
      element.currentTime = at / 1000;
    }
  }, [at, url]);
  return (
    <audio
      className="piece-audio-player"
      ref={player}
      src={url}
      controls
      preload="metadata"
      aria-label={t("Enregistrement audio")}
      onLoadedMetadata={(event) => {
        if (at !== undefined) event.currentTarget.currentTime = at / 1000;
      }}
    />
  );
}
