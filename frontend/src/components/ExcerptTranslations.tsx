import { Languages } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { api } from "../api/client";
import { useLanguage } from "../i18n";
import type { DocumentLanguage } from "../types";
import { Button } from "./ui/button";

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

type TranslationProps = {
  dossier: string;
  documentLanguage?: DocumentLanguage | null;
  text: string;
  translateLabel?: string;
  children: (translation: string | undefined, controls: ReactNode) => ReactNode;
};

export function ExcerptTranslations(props: TranslationProps) {
  const { language } = useLanguage();
  if (props.documentLanguage === language) {
    return props.children(undefined, null);
  }
  return (
    <ExcerptTranslationState
      key={JSON.stringify([props.dossier, language])}
      {...props}
    />
  );
}

function ExcerptTranslationState({
  dossier,
  text,
  translateLabel,
  children,
}: TranslationProps) {
  const { language, t } = useLanguage();
  const [result, setResult] = useState<{ text: string; translation: string }>();
  const [showTranslation, setShowTranslation] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failedText, setFailedText] = useState<string>();
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);

  const translation = result?.text === text ? result.translation : undefined;
  const failed = failedText === text;

  async function translate() {
    if (request.current || !text.trim()) return;
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    setFailedText(undefined);
    try {
      const translated = await translateText(
        dossier,
        text,
        language,
        controller.signal,
      );
      if (controller.signal.aborted) return;
      setResult({ text, translation: translated });
      setShowTranslation(true);
    } catch {
      if (!controller.signal.aborted) setFailedText(text);
    } finally {
      request.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  const controls = text.trim() && (
    <div className="excerpt-translation-actions">
      {!busy && !translation && (
        <Button type="button" variant="outline" onClick={translate}>
          <Languages size={15} aria-hidden="true" />
          {failed
            ? t("Réessayer la traduction")
            : (translateLabel ?? t("Traduire l’extrait"))}
        </Button>
      )}
      {translation && (
        <Button
          type="button"
          variant="outline"
          onClick={() => setShowTranslation((show) => !show)}
        >
          {showTranslation
            ? t("Afficher l’original")
            : t("Afficher la traduction")}
        </Button>
      )}
      <span role="status">{busy && t("Traduction en cours…")}</span>
      {failed && <span role="alert">{t("La traduction a échoué.")}</span>}
    </div>
  );
  return children(showTranslation ? translation : undefined, controls);
}

/** Texte original, les plages données (relatives au texte, fin exclue) étant surlignées. */
function marked(text: string, highlights: [number, number][]) {
  const parts: ReactNode[] = [];
  let cursor = 0;
  for (const [from, to] of highlights) {
    if (from < cursor || to > text.length || to <= from) continue;
    parts.push(text.slice(cursor, from));
    parts.push(<mark key={from}>{text.slice(from, to)}</mark>);
    cursor = to;
  }
  parts.push(text.slice(cursor));
  return parts;
}

export function ExcerptText({
  original,
  translation,
  className,
  highlights,
  as: Text = "p",
}: {
  original: string;
  translation?: string;
  className?: string;
  /** Occurrences à surligner dans l’original ; une traduction n’est jamais surlignée. */
  highlights?: [number, number][];
  as?: "p" | "pre" | "h2" | "h3" | "h4";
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
        {translation ??
          (highlights?.length ? marked(original, highlights) : original)}
      </Text>
    </>
  );
}

export function TranslatableExcerpt({
  className,
  text,
  highlights,
  ...props
}: Pick<
  TranslationProps,
  "dossier" | "documentLanguage" | "translateLabel" | "text"
> & { className?: string; highlights?: [number, number][] }) {
  return (
    <ExcerptTranslations {...props} text={text}>
      {(translation, controls) => (
        <>
          <ExcerptText
            original={text}
            translation={translation}
            className={className}
            highlights={highlights}
          />
          {controls}
        </>
      )}
    </ExcerptTranslations>
  );
}
