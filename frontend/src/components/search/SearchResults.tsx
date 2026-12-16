import { useMemo } from "react";
import { ArrowRight, BookOpenCheck, Eye, LoaderCircle } from "lucide-react";
import { useLanguage } from "../../i18n";
import { usePersistentState } from "../../hooks/usePersistentState";
import { Button } from "../ui/button";
import { PinButton } from "../PinButton";
import { SearchAssessment } from "../SearchAssessment";
import { audioTime } from "../AudioPlayer";
import {
  ExcerptText,
  ExcerptTranslations,
  TranslatableExcerpt,
} from "../ExcerptTranslations";
import {
  ExactPager,
  ExactTotals,
  FusionNote,
  isExactSummary,
  relativeMatches,
} from "../ExactSearch";
import type { WorkspaceApi } from "../../hooks/useWorkspace";
import type {
  DocumentLanguage,
  Hit,
  SearchResponse,
  Selection,
  SourceDocument,
} from "../../types";

export const relevanceLabel = {
  direct: "Répond directement",
  partial: "Répond en partie",
  context: "Apporte du contexte",
  unrelated: "Sujet voisin seulement",
} as const;

type Order = "piece" | "rank";
type Ranked = { hit: Hit; rank: number };
/** Au-delà, les pages d’une pièce sont regroupées en tranches sur la carte. */
const MAX_SEGMENTS = 72;

function pageLabel(hit: Hit) {
  if (!hit.page_start) return "";
  return hit.page_end && hit.page_end !== hit.page_start
    ? `${hit.page_start}–${hit.page_end}`
    : `${hit.page_start}`;
}

/** Forme du repère : plein, moitié, contour. La couleur ne porte jamais seule le sens. */
function RelevanceNode({ relevance }: { relevance?: Hit["relevance"] }) {
  return (
    <span
      className="wake-node"
      data-relevance={relevance ?? "none"}
      aria-hidden="true"
    />
  );
}

/**
 * Carte du sillage : une bande par pièce, un trait par page ; les pages qui
 * portent un passage retenu s’allument. Un repère ouvre le passage.
 */
function WakeMap({
  groups,
  documents,
  others,
  onOpen,
}: {
  groups: { document_id: string; name: string; hits: Ranked[] }[];
  documents: SourceDocument[];
  others: number;
  onOpen: (hit: Hit) => void;
}) {
  const { t } = useLanguage();
  return (
    <section className="wake-map" aria-labelledby="wake-map-title">
      <div className="wake-map-heading">
        <h2 id="wake-map-title">{t("Où se trouvent les passages")}</h2>
        <span>{t("Chaque trait est une page")}</span>
      </div>
      <ul className="wake-tracks">
        {groups.map((group) => {
          const count =
            documents.find((d) => d.document_id === group.document_id)?.job
              ?.page_count ??
            Math.max(0, ...group.hits.map(({ hit }) => hit.page_end ?? 0));
          const segments = Math.min(count, MAX_SEGMENTS);
          const per = segments ? count / segments : 1;
          const slots = Array.from({ length: segments }, (_, index) => {
            const first = Math.floor(index * per) + 1;
            const last = Math.floor((index + 1) * per);
            const hits = group.hits.filter(
              ({ hit }) =>
                hit.page_start != null &&
                hit.page_start <= last &&
                (hit.page_end ?? hit.page_start) >= first,
            );
            return { first, last, hits };
          });
          const unplaced = group.hits.filter(({ hit }) => !hit.page_start);
          return (
            <li key={group.document_id} className="wake-track">
              <span className="wake-track-name" dir="auto" title={group.name}>
                {group.name}
              </span>
              <span className="wake-pages">
                {segments ? (
                  slots.map((slot) => {
                    if (!slot.hits.length)
                      return (
                        <span
                          key={slot.first}
                          className="wake-page"
                          aria-hidden="true"
                        />
                      );
                    const best = slot.hits[0];
                    const pages =
                      slot.first === slot.last
                        ? `${slot.first}`
                        : `${slot.first}–${slot.last}`;
                    return (
                      <button
                        key={slot.first}
                        type="button"
                        className="wake-page"
                        data-relevance={best.hit.relevance ?? "none"}
                        aria-label={`${t("Ouvrir le passage")} ${best.rank} : ${t("page")} ${pages}`}
                        title={`${t("Page")} ${pages}`}
                        onClick={() => onOpen(best.hit)}
                      />
                    );
                  })
                ) : (
                  <span className="wake-unpaged">
                    {t("Pièce sans pagination")}
                  </span>
                )}
              </span>
              <span className="wake-track-count">
                {group.hits.length}
                {!!unplaced.length && segments > 0 && "*"}
              </span>
            </li>
          );
        })}
      </ul>
      {others > 0 && (
        <p className="wake-others">
          {others}{" "}
          {t(
            others > 1
              ? "autres pièces examinées sans passage retenu."
              : "autre pièce examinée sans passage retenu.",
          )}
        </p>
      )}
    </section>
  );
}

/** Attente : la forme des résultats apparaît avant les résultats eux-mêmes. */
export function SearchProgress({ quick }: { quick: boolean }) {
  const { t } = useLanguage();
  return (
    <section className="search-progress" aria-busy="true">
      <p role="status" className="search-progress-status">
        <LoaderCircle size={16} className="spin" aria-hidden="true" />
        {t(
          quick
            ? "Classement des passages par proximité de sens…"
            : "Lecture des passages par l’analyse automatique…",
        )}
      </p>
      <div className="search-progress-shape" aria-hidden="true">
        <span className="skeleton" style={{ height: 108 }} />
        {[0, 1, 2].map((i) => (
          <span key={i} className="search-progress-passage">
            <span className="skeleton" style={{ width: "38%", height: 14 }} />
            <span className="skeleton" style={{ width: "92%", height: 14 }} />
            <span className="skeleton" style={{ width: "84%", height: 14 }} />
          </span>
        ))}
      </div>
    </section>
  );
}

export function SearchResults({
  analysis,
  submitted,
  recorded,
  searching,
  documents,
  selection,
  dossier,
  documentLanguage,
  workspace,
  archived,
  requiredMissing,
  onOpen,
  onPin,
  onUnpin,
  onExactPage,
  onRetryWithoutQuotes,
  onSurvey,
}: {
  analysis: SearchResponse;
  submitted: string;
  recorded: boolean;
  searching: boolean;
  documents: SourceDocument[];
  selection: Selection | null;
  dossier: string;
  documentLanguage?: DocumentLanguage | null;
  workspace: WorkspaceApi;
  archived: boolean;
  requiredMissing: boolean;
  onOpen: (hit: Hit) => void;
  onPin: (hit: Hit) => void;
  onUnpin: (hit: Hit) => void;
  onExactPage: (offset: number) => void;
  onRetryWithoutQuotes: () => void;
  /** Prépare un relevé complet sur les pièces trouvées, sans le lancer. */
  onSurvey: (documentIds: string[]) => void;
}) {
  const { t } = useLanguage();
  const [order, setOrder] = usePersistentState<Order>(
    "sillage-result-order",
    "piece",
    (v) => v === "piece" || v === "rank",
  );
  const exact = analysis.retrieval.mode === "exact";
  const ranked = useMemo<Ranked[]>(
    () => analysis.results.map((hit, index) => ({ hit, rank: index + 1 })),
    [analysis],
  );
  const groups = useMemo(() => {
    const byDocument = new Map<
      string,
      { document_id: string; name: string; hits: Ranked[] }
    >();
    for (const item of ranked) {
      const group = byDocument.get(item.hit.document_id) ?? {
        document_id: item.hit.document_id,
        name: item.hit.name,
        hits: [],
      };
      group.hits.push(item);
      byDocument.set(item.hit.document_id, group);
    }
    return [...byDocument.values()];
  }, [ranked]);
  const scope = analysis.retrieval.document_ids?.length
    ? analysis.retrieval.document_ids.length
    : documents.filter((d) => d.status === "done").length;
  const others = Math.max(0, scope - groups.length);
  const showMap = !exact && ranked.length > 0;

  function passage({ hit, rank }: Ranked, showName: boolean) {
    const current = selection?.text === hit.text;
    const pinned = workspace.find(hit.document_id, hit.text);
    return (
      <ExcerptTranslations
        key={hit.passage_id}
        dossier={dossier}
        documentLanguage={documentLanguage}
        text={hit.content_kind === "image_description" ? "" : hit.title}
        translateLabel={t("Traduire le titre")}
      >
        {(translatedTitle, titleControls) => (
          <li
            className="passage"
            data-current={current || undefined}
            data-pinned={!!pinned || undefined}
            data-relevance={hit.relevance ?? "none"}
          >
            <RelevanceNode relevance={hit.relevance} />
            <div className="passage-meta">
              <span className="passage-rank">
                {t("n°")} {rank}
              </span>
              {showName && (
                <bdi className="passage-piece" dir="auto">
                  {hit.name}
                </bdi>
              )}
              {hit.page_start && (
                <span className="passage-page">
                  {t("Page")} {pageLabel(hit)}
                </span>
              )}
              {hit.relevance && (
                <span className={`relevance relevance-${hit.relevance}`}>
                  {t(relevanceLabel[hit.relevance])}
                </span>
              )}
              {hit.ocr_unreviewed && (
                <span
                  className="ocr-unreviewed"
                  title={t(
                    "Texte lu par OCR et pas encore relu : comparez-le au scan avant de le citer.",
                  )}
                >
                  {t("OCR non relu")}
                </span>
              )}
              {hit.audio_ms !== undefined && (
                <span
                  className="passage-page"
                  title={t("Passage audio")}
                  dir="ltr"
                >
                  {audioTime(hit.audio_ms)}
                </span>
              )}
              {hit.audio_unreviewed && (
                <span className="ocr-unreviewed">
                  {t("Transcription non relue")}
                </span>
              )}
            </div>
            {hit.content_kind === "image_description" ? (
              <h4 className="passage-title">{t("Description d’image")}</h4>
            ) : (
              <ExcerptText
                as="h4"
                className="passage-title"
                original={hit.title}
                translation={translatedTitle}
              />
            )}
            <TranslatableExcerpt
              className="passage-text"
              dossier={dossier}
              documentLanguage={documentLanguage}
              text={hit.text}
              highlights={relativeMatches(hit)}
            />
            <div className="passage-actions">
              <Button
                variant="outline"
                aria-pressed={current}
                className="passage-open"
                onClick={() => onOpen(hit)}
              >
                {current ? (
                  <>
                    <Eye size={15} aria-hidden="true" />
                    {t("Ouvert dans le lecteur")}
                  </>
                ) : (
                  <>
                    {t("Voir dans le document")}
                    <ArrowRight
                      size={15}
                      aria-hidden="true"
                      className="flip-rtl"
                    />
                  </>
                )}
              </Button>
              <PinButton
                pinned={pinned}
                disabled={archived}
                onPin={() => onPin(hit)}
                onUnpin={() => onUnpin(hit)}
              />
            </div>
            {(hit.relevance_reason || titleControls || hit.score != null) && (
              <details className="passage-why">
                <summary>{t("Pourquoi ce passage ?")}</summary>
                <div className="passage-why-body">
                  {titleControls}
                  {hit.relevance_reason && (
                    <>
                      <span className="provenance">
                        {t("Avis de l’analyse automatique")}
                      </span>
                      <TranslatableExcerpt
                        dossier={dossier}
                        documentLanguage={documentLanguage}
                        text={hit.relevance_reason}
                        translateLabel={t("Traduire la justification")}
                      />
                    </>
                  )}
                  {hit.score != null && (
                    <p className="muted">
                      {t("Proximité de sens (indicateur technique)")} :{" "}
                      {hit.score.toFixed(2)}
                    </p>
                  )}
                </div>
              </details>
            )}
          </li>
        )}
      </ExcerptTranslations>
    );
  }

  return (
    <section
      aria-label={t("Résultats de recherche")}
      className="results"
      aria-busy={searching || undefined}
    >
      <header className="results-heading">
        <p className="results-question" dir="auto">
          <q>{submitted}</q>
        </p>
        {recorded && (
          <small className="results-recorded">
            {t("Notée dans le journal du carnet")}
          </small>
        )}
      </header>
      {analysis.reranking.status === "skipped" && !exact && (
        <p className="notice">
          {t(
            "Recherche rapide : les passages sont classés par proximité de sens, sans avis de l’analyse automatique. Lisez-les avec attention.",
          )}
        </p>
      )}
      {isExactSummary(analysis.exact) && (
        <ExactTotals summary={analysis.exact} />
      )}
      {analysis.exact && !isExactSummary(analysis.exact) && (
        <FusionNote summary={analysis.exact} />
      )}
      <SearchAssessment analysis={analysis} onOpen={onOpen} />
      {showMap && (
        <WakeMap
          groups={groups}
          documents={documents}
          others={others}
          onOpen={onOpen}
        />
      )}
      {ranked.length > 1 && !exact && (
        <div
          className="results-order"
          role="group"
          aria-label={t("Présentation des passages")}
        >
          <button
            type="button"
            aria-pressed={order === "piece"}
            onClick={() => setOrder("piece")}
          >
            {t("Par pièce")}
          </button>
          <button
            type="button"
            aria-pressed={order === "rank"}
            onClick={() => setOrder("rank")}
          >
            {t("Par pertinence")}
          </button>
        </div>
      )}
      {order === "piece" && !exact ? (
        groups.map((group) => (
          <section
            key={group.document_id}
            className="piece-group"
            aria-label={group.name}
          >
            <header className="piece-group-heading">
              <h3 dir="auto">{group.name}</h3>
              <span>
                {group.hits.length}{" "}
                {t(group.hits.length > 1 ? "passages" : "passage")}
              </span>
            </header>
            <ol className="wake">
              {[...group.hits]
                .sort(
                  (a, b) =>
                    (a.hit.page_start ?? Infinity) -
                      (b.hit.page_start ?? Infinity) || a.rank - b.rank,
                )
                .map((item) => passage(item, false))}
            </ol>
          </section>
        ))
      ) : (
        <ol className="wake wake-flat">
          {ranked.map((item) => passage(item, true))}
        </ol>
      )}
      {groups.length > 0 && !archived && (
        <div className="results-survey">
          <Button
            type="button"
            variant="outline"
            disabled={searching}
            onClick={() => onSurvey(groups.map((group) => group.document_id))}
          >
            <BookOpenCheck size={15} aria-hidden="true" />
            {t("Lire ces pièces en entier")} ({groups.length})
          </Button>
          <small>
            {t(
              "Prépare un relevé complet sur ces pièces, avec la même question. Rien n’est lancé avant votre accord.",
            )}
          </small>
        </div>
      )}
      {isExactSummary(analysis.exact) && (
        <ExactPager
          summary={analysis.exact}
          shown={analysis.results.length}
          disabled={searching}
          onPage={onExactPage}
        />
      )}
      {!analysis.results.length && (
        <div className="empty-state">
          <h3>{t("Aucun passage retrouvé")}</h3>
          <p>
            {exact
              ? t(
                  "Ce terme n’apparaît dans aucune pièce prête. Vérifiez son orthographe, ou essayez la recherche par le sens pour ses variantes.",
                )
              : requiredMissing
                ? t(
                    "Aucun passage ne contient le terme placé entre guillemets. Les guillemets le rendent obligatoire : retirez-les pour chercher par le sens, surtout si la question n’est pas écrite dans la langue des pièces.",
                  )
                : t(
                    "Essayez une autre formulation, des mots plus simples, ou vérifiez que les pièces sont prêtes pour la recherche.",
                  )}
          </p>
          {requiredMissing && (
            <Button
              type="button"
              variant="outline"
              disabled={searching}
              onClick={onRetryWithoutQuotes}
            >
              {t("Relancer sans les guillemets")}
            </Button>
          )}
        </div>
      )}
    </section>
  );
}
