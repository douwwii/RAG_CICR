import { Languages } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { api } from "../api/client";
import { useLanguage } from "../i18n";
import { Button } from "./ui/button";

const noTranslations: ReadonlyMap<string, string> = new Map();
const translationLength = 4000;

async function translateText(
  dossier: string,
  text: string,
  language: ReturnType<typeof useLanguage>["language"],
  signal: AbortSignal,
) {
  if (text.length <= translationLength) {
    return (await api.translateExcerpt(dossier, text, language, signal))
      .translation;
  }
  // Prefer a line or word boundary and keep its whitespace between translated blocks.
  const parts = text.matchAll(/(.{1,4000})(\s+|$)|(.{1,4000})/gsu);
  const translated: string[] = [];
  for (const [, block, separator, unbroken] of parts) {
    const piece = block ?? unbroken;
    if (piece.trim()) {
      translated.push(
        (
          await api.translateExcerpt(dossier, piece, language, signal)
        ).translation.trim(),
      );
    } else {
      translated.push(piece);
    }
    translated.push(separator ?? "");
  }
  return translated.join("");
}

export function ExcerptTranslations({
  dossier,
  excerpts,
  single = false,
  translateLabel,
  children,
}: {
  dossier: string;
  excerpts: string[];
  single?: boolean;
  translateLabel?: string;
  children: (
    translations: ReadonlyMap<string, string>,
    controls: ReactNode,
  ) => ReactNode;
}) {
  const { language, t } = useLanguage();
  const [translations, setTranslations] = useState(noTranslations);
  const [showTranslations, setShowTranslations] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);

  const texts = [...new Set(excerpts)].filter((text) => text.trim());
  const remaining = texts.filter((text) => !translations.has(text));
  const hasTranslation = remaining.length < texts.length;

  async function translate() {
    if (request.current || !remaining.length) return;
    const controller = new AbortController();
    request.current = controller;
    setShowTranslations(true);
    setBusy(true);
    setFailed(false);
    let hadError = false;
    try {
      for (const text of remaining) {
        try {
          const result = await translateText(
            dossier,
            text,
            language,
            controller.signal,
          );
          if (controller.signal.aborted) return;
          setTranslations((previous) => new Map(previous).set(text, result));
        } catch {
          if (controller.signal.aborted) return;
          hadError = true;
        }
      }
      setFailed(hadError);
    } finally {
      request.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  const controls = texts.length > 0 && (
    <div className="excerpt-translation-actions">
      {!busy && remaining.length > 0 && (
        <Button type="button" variant="outline" onClick={translate}>
          <Languages size={15} aria-hidden="true" />
          {failed
            ? t("Réessayer la traduction")
            : (translateLabel ??
              (single
                ? t("Traduire l’extrait")
                : t("Traduire les extraits affichés")))}
        </Button>
      )}
      {hasTranslation && (
        <Button
          type="button"
          variant="outline"
          onClick={() => setShowTranslations((show) => !show)}
        >
          {showTranslations
            ? single
              ? t("Afficher l’original")
              : t("Afficher les originaux")
            : single
              ? t("Afficher la traduction")
              : t("Afficher les traductions")}
        </Button>
      )}
      <span role="status">{busy && t("Traduction en cours…")}</span>
      {failed && (
        <span role="alert">
          {t("La traduction a échoué pour un ou plusieurs extraits.")}
        </span>
      )}
    </div>
  );
  return children(showTranslations ? translations : noTranslations, controls);
}

export function ExcerptText({
  original,
  translation,
  className,
  as: Text = "p",
}: {
  original: string;
  translation?: string;
  className?: string;
  as?: "p" | "pre" | "h2";
}) {
  const { language, t } = useLanguage();
  return (
    <>
      {translation && (
        <small className="excerpt-translation-label">
          {t("Traduction automatique")}
        </small>
      )}
      <Text
        className={className}
        dir="auto"
        lang={translation ? language : undefined}
      >
        {translation ?? original}
      </Text>
    </>
  );
}
