import { LoaderCircle, Users } from "lucide-react";
import { useState } from "react";
import { useNames } from "../hooks/useNames";
import { useLanguage } from "../i18n";
import { groupNames } from "../lib/names";
import { kindGroupLabel } from "../lib/workspace";
import type { EntityKind, WorkspaceEntity } from "../types";
import { Button } from "./ui/button";
import type { ProfileTarget } from "./workspace/ProfileView";

const groups: EntityKind[] = ["person", "organization", "place", "other"];
const SHOWN = 12;

type Entry = {
  key: string;
  kind: EntityKind;
  name: string;
  /** Nombre de pièces où le nom est relevé ; absent pour une fiche sans nom relevé. */
  documents: number | null;
  /** Nombre de sections où le nom ou une écriture voisine est relevé. */
  units: number;
  target: ProfileTarget;
  mine: boolean;
};

/** Vue d’ensemble des protagonistes : fiches du carnet d’abord, puis noms relevés dans les pièces. */
export function NamesCard({
  dossier,
  entities,
  onProfile,
}: {
  dossier: string;
  entities: WorkspaceEntity[];
  /** Ouvre un profil dans le carnet ; sans cible, la liste complète. */
  onProfile: (target: ProfileTarget | null) => void;
}) {
  const { t } = useLanguage();
  const names = useNames(dossier);
  const [all, setAll] = useState(false);
  const data = names.data;
  const detected = (data?.names ?? []).filter((name) => !name.ignored);
  const joined = new Set(detected.map((name) => name.entity_id));
  // Une fiche dont plusieurs écritures sont relevées n’apparaît qu’une fois.
  const seen = new Set<string>();
  const entries: Entry[] = [
    ...entities
      .filter((entity) => !joined.has(entity.entity_id))
      .map((entity) => ({
        key: entity.entity_id,
        kind: entity.kind,
        name: entity.name,
        documents: null,
        units: 0,
        target: { type: "entity" as const, id: entity.entity_id },
        mine: true,
      })),
    ...detected.flatMap((name) => {
      const owner = entities.find(
        (entity) => entity.entity_id === name.entity_id,
      );
      if (!owner || seen.has(owner.entity_id)) return [];
      seen.add(owner.entity_id);
      return [
        {
          key: name.name_id,
          kind: owner.kind,
          name: owner.name,
          documents: name.document_count,
          units: name.unit_count,
          target: { type: "entity" as const, id: owner.entity_id },
          mine: true,
        },
      ];
    }),
    // Noms encore libres : une entrée par groupe d’écritures voisines.
    ...groupNames(
      detected.filter(
        (name) =>
          !entities.some((entity) => entity.entity_id === name.entity_id),
      ),
    ).map(({ head, close }) => ({
      key: head.name_id,
      kind: head.kind as EntityKind,
      name: head.name,
      documents: head.document_count,
      units: [head, ...close].reduce((sum, name) => sum + name.unit_count, 0),
      target: { type: "name" as const, id: head.name_id },
      mine: false,
    })),
  ].sort((a, b) => Number(b.mine) - Number(a.mine));
  const mine = entries.filter((entry) => entry.mine).length;
  // Un nom relevé une seule fois est le plus souvent du bruit : masqué tant qu’on ne le demande pas.
  const once = entries.filter((entry) => !entry.mine && entry.units < 2).length;
  const visible = all
    ? entries
    : entries.filter((entry) => entry.mine || entry.units >= 2);

  return (
    <section className="general-card names-card">
      <div className="general-card-heading">
        <Users size={19} aria-hidden="true" />
        <h2>{t("Protagonistes et noms du dossier")}</h2>
      </div>
      {names.error && (
        <p className="error-message" role="alert">
          {names.error}
        </p>
      )}
      {data?.status === "preparing" && (
        <p className="processing-note" role="status">
          <LoaderCircle size={16} aria-hidden="true" className="spin" />
          {t("Préparation du relevé")} : {data.progress?.done ?? 0} /{" "}
          {data.progress?.total ?? 0} {t("sections lues")}
        </p>
      )}
      {data?.status === "error" && (
        <p className="error-message" role="alert">
          {data.error === "qwen_unreachable"
            ? t("Qwen est injoignable : le relevé n’a pas pu être préparé.")
            : t("La préparation du relevé a échoué.")}
        </p>
      )}
      {!data && !names.error && (
        <div className="names-card-loading" role="status">
          <span className="sr-only">{t("Chargement du relevé…")}</span>
          <span className="skeleton" aria-hidden="true" />
          <span className="skeleton" aria-hidden="true" />
          <span className="skeleton" aria-hidden="true" />
        </div>
      )}
      {!entries.length && data && data.status !== "preparing" && (
        <p className="names-card-empty">
          {t(
            data.status === "ready"
              ? "Aucun nom n’a été relevé dans les pièces."
              : "Aucun protagoniste pour l’instant.",
          )}
        </p>
      )}
      {(data?.status === "missing" || data?.status === "error") &&
        data.included > 0 && (
          <Button
            type="button"
            variant="outline"
            disabled={names.busy}
            onClick={() => void names.prepare()}
          >
            {t(data.status === "error" ? "Réessayer" : "Préparer le relevé")}
          </Button>
        )}
      {groups.map((kind) => {
        const list = visible.filter((entry) => entry.kind === kind);
        if (!list.length) return null;
        return (
          <div className="names-card-group" key={kind}>
            <h3>
              {t(kindGroupLabel[kind])} <small>({list.length})</small>
            </h3>
            <ul>
              {list.slice(0, SHOWN).map((entry) => (
                <li key={entry.key}>
                  <button
                    type="button"
                    className={`names-card-chip ${entry.mine ? "is-mine" : ""}`}
                    title={t(
                      entry.mine
                        ? "Fiche du carnet : ouvrir le profil"
                        : "Nom relevé dans les pièces : ouvrir le profil",
                    )}
                    onClick={() => onProfile(entry.target)}
                  >
                    <bdi>{entry.name}</bdi>
                    {entry.documents !== null && (
                      <small
                        aria-label={`${entry.documents} ${t(entry.documents > 1 ? "pièces" : "pièce")}`}
                      >
                        {entry.documents}
                      </small>
                    )}
                  </button>
                </li>
              ))}
              {list.length > SHOWN && (
                <li className="names-card-more">
                  + {list.length - SHOWN} {t("autres")}
                </li>
              )}
            </ul>
          </div>
        );
      })}
      {entries.length > 0 && (
        <>
          <div className="names-card-actions">
            <Button
              type="button"
              variant="outline"
              onClick={() => onProfile(null)}
            >
              {t("Voir tous les noms dans le carnet")}
            </Button>
            {once > 0 && (
              <Button
                type="button"
                variant="ghost"
                aria-pressed={all}
                onClick={() => setAll(!all)}
              >
                {t(
                  all
                    ? "Masquer les noms cités une seule fois"
                    : "Afficher les noms cités une seule fois",
                )}{" "}
                ({once})
              </Button>
            )}
          </div>
          <p className="names-card-note">
            {mine > 0 && (
              <>
                <span className="names-card-legend" aria-hidden="true" />
                {t("Surligné : fiche de votre carnet.")}{" "}
              </>
            )}
            {t(
              "Les autres noms sont relevés automatiquement, avec le nombre de pièces qui les citent : ce que disent les pièces, pas un fait établi.",
            )}
          </p>
        </>
      )}
    </section>
  );
}
