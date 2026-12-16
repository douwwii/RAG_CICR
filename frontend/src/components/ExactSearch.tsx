import { useLanguage } from "../i18n";
import type { ExactSummary, FusionSummary, Hit, SearchKind } from "../types";
import { Button } from "./ui/button";

/** Type d’outil du formulaire : les trois recherches de passages, ou le relevé complet. */
export type SearchTool = SearchKind | "survey";

export const searchKinds: { kind: SearchTool; label: string; hint: string }[] =
  [
    {
      kind: "semantic",
      label: "Sens",
      hint: "Trouve les passages qui traitent du sujet, même écrits avec d’autres mots.",
    },
    {
      kind: "exact",
      label: "Mot exact",
      hint: "Toutes les occurrences d’un mot, d’un nom ou d’un numéro, sans analyse automatique. Casse, accents et retours à la ligne sont ignorés.",
    },
    {
      kind: "semantic_exact",
      label: "Sens + mot exact",
      hint: "Le sens, plus les passages qui contiennent les noms, numéros et sigles rares de la question. Un terme entre guillemets devient obligatoire.",
    },
    {
      kind: "survey",
      label: "Relevé complet",
      hint: "Lit en entier chaque pièce choisie et relève tout ce qui répond, avec la citation exacte. Compter plusieurs minutes par longue pièce.",
    },
  ];

export function isSearchTool(value: unknown): value is SearchTool {
  return (
    value === "semantic" ||
    value === "exact" ||
    value === "semantic_exact" ||
    value === "survey"
  );
}

export function isExactSummary(
  value: ExactSummary | FusionSummary | undefined,
): value is ExactSummary {
  return !!value && "total" in value;
}

/** Occurrences d’un résultat, relatives à son texte, pour le surlignage. */
export function relativeMatches(hit: Hit): [number, number][] | undefined {
  if (hit.start === undefined || !hit.matches?.length) return undefined;
  const start = hit.start;
  return hit.matches.map(([from, to]) => [from - start, to - start]);
}

/** Sélecteur des types de recherche et du relevé complet. */
export function SearchKindPicker({
  value,
  onChange,
  disabled,
}: {
  value: SearchTool;
  onChange: (kind: SearchTool) => void;
  disabled: boolean;
}) {
  const { t } = useLanguage();
  return (
    <fieldset className="search-kind" disabled={disabled}>
      <legend className="sr-only">{t("Type de recherche")}</legend>
      <div className="search-kind-options">
        {searchKinds.map((item) => (
          <label key={item.kind} data-active={item.kind === value}>
            <input
              type="radio"
              name="search-kind"
              value={item.kind}
              checked={item.kind === value}
              onChange={() => onChange(item.kind)}
            />
            {t(item.label)}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

/** Totaux du mode exact : complets, quelle que soit la page affichée. */
export function ExactTotals({ summary }: { summary: ExactSummary }) {
  const { t } = useLanguage();
  return (
    <div className="exact-totals" role="status">
      {summary.prefix && (
        <p>
          <small>{t("Début de mot")}</small>
        </p>
      )}
      <dl>
        <div>
          <dt>{t("Occurrences")}</dt>
          <dd>{summary.total}</dd>
        </div>
        <div>
          <dt>{t("Pièces")}</dt>
          <dd>{summary.documents.length}</dd>
        </div>
        <div>
          <dt>{t("Passages")}</dt>
          <dd>{summary.passage_total}</dd>
        </div>
      </dl>
      {summary.documents.length > 0 && (
        <ul>
          {summary.documents.map((document) => (
            <li key={document.document_id}>
              <span dir="auto">{document.name}</span>
              <strong>{document.count}</strong>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Pages de passages du mode exact. */
export function ExactPager({
  summary,
  shown,
  disabled,
  onPage,
}: {
  summary: ExactSummary;
  shown: number;
  disabled: boolean;
  onPage: (offset: number) => void;
}) {
  const { t } = useLanguage();
  if (summary.passage_total <= summary.limit) return null;
  return (
    <nav className="exact-pager" aria-label={t("Pages de passages")}>
      <Button
        type="button"
        variant="outline"
        disabled={disabled || summary.offset === 0}
        onClick={() => onPage(Math.max(0, summary.offset - summary.limit))}
      >
        {t("Précédents")}
      </Button>
      <span>
        {t("Passages")}{" "}
        <bdi>
          {shown ? summary.offset + 1 : 0}–{summary.offset + shown} /{" "}
          {summary.passage_total}
        </bdi>
      </span>
      <Button
        type="button"
        variant="outline"
        disabled={disabled || summary.next_offset === null}
        onClick={() =>
          summary.next_offset !== null && onPage(summary.next_offset)
        }
      >
        {t("Suivants")}
      </Button>
    </nav>
  );
}

/** Mots de la question comptés par le classement lexical (BM25), du plus rare au plus courant. */
export function FusionNote({ summary }: { summary: FusionSummary }) {
  const { t } = useLanguage();
  if (!summary.required.length && !summary.terms.length) {
    return (
      <p className="notice">
        {t(
          "Aucun mot de la question n’a été retrouvé : classement par le sens seul.",
        )}
      </p>
    );
  }
  return (
    <p className="notice">
      {summary.required.length > 0 && (
        <span>
          {t("Terme obligatoire")} :{" "}
          {summary.required.map((term) => (
            <q key={term} dir="auto">
              {term}
            </q>
          ))}
        </span>
      )}
      {summary.terms.length > 0 && (
        <span>
          {t("Mots de la question retrouvés, du plus rare au plus courant")} :{" "}
          {summary.terms.map((term) => (
            <bdi key={term.term} className="fusion-term">
              {term.term} ({term.passages})
            </bdi>
          ))}
        </span>
      )}
    </p>
  );
}
