import { Eye, EyeOff, LoaderCircle, Plus, RefreshCw } from "lucide-react";
import { useState } from "react";
import type { NamesApi } from "../../hooks/useNames";
import type { WorkspaceApi } from "../../hooks/useWorkspace";
import { useLanguage } from "../../i18n";
import { groupNames } from "../../lib/names";
import { kindGroupLabel, kindLabel } from "../../lib/workspace";
import type { NameKind, NameSummary } from "../../types";
import { Button } from "../ui/button";
import { useRunner } from "./shared";

const nameKinds: NameKind[] = ["person", "organization", "place"];
const PAGE = 40;

/** Noms relevés dans les pièces et pas encore repris au carnet : une proposition, jamais un fait. */
export function DetectedNames({
  names,
  workspace,
  readOnly,
  onProfile,
  onAdopt,
  onError,
}: {
  names: NamesApi;
  workspace: WorkspaceApi;
  readOnly: boolean;
  onProfile: (nameId: string) => void;
  onAdopt: (name: NameSummary) => void;
  onError: (message: string) => void;
}) {
  const { t } = useLanguage();
  const run = useRunner(onError);
  const [kind, setKind] = useState<NameKind | "all">("all");
  const [text, setText] = useState("");
  const [withIgnored, setWithIgnored] = useState(false);
  const [limit, setLimit] = useState(PAGE);
  const data = names.data;
  // Personnes d’abord ; dans chaque type, l’ordre du serveur (nombre de pièces) est conservé.
  // Les écritures voisines (coquille, ordre des mots, nom tronqué) partagent une ligne.
  const pending = groupNames(
    (data?.names ?? [])
      .filter((name) => !name.entity_id)
      .sort((a, b) => nameKinds.indexOf(a.kind) - nameKinds.indexOf(b.kind)),
  );
  const ignoredCount = pending.filter((row) => row.head.ignored).length;
  const needle = text.trim().toLocaleLowerCase();
  const shown = pending.filter(
    (row) =>
      (withIgnored || !row.head.ignored) &&
      (kind === "all" || row.head.kind === kind) &&
      (!needle ||
        [row.head, ...row.close].some((name) =>
          [name.name, ...name.variants.map((variant) => variant.text)].some(
            (written) => written.toLocaleLowerCase().includes(needle),
          ),
        )),
  );

  async function toggleIgnored(name: NameSummary) {
    const ok = await run(() =>
      name.ignored
        ? workspace.restoreName(name.name_id)
        : workspace.ignoreName({
            name_id: name.name_id,
            kind: name.kind,
            name: name.name,
          }),
    );
    if (ok) await names.reload();
  }

  const coverage = data?.coverage;
  return (
    <section className="detected-names" aria-labelledby="detected-names-title">
      <header className="detected-names-head">
        <h3 id="detected-names-title">
          {t("Noms relevés dans les pièces")}
          {data?.status === "ready" && ` (${pending.length})`}
        </h3>
        <span className="provenance">{t("Relevé automatique")}</span>
      </header>
      <p className="people-hint">
        {t(
          "Relevé de ce que disent les pièces, pas un fait établi. Un nom n’est pas une identité : deux homonymes partagent la même ligne, et rien n’entre au carnet sans votre accord.",
        )}
      </p>
      {names.error && (
        <p className="error-message" role="alert">
          {names.error}
        </p>
      )}
      {!data && !names.error && (
        <div className="detected-names-loading" role="status">
          <span className="sr-only">{t("Chargement du relevé…")}</span>
          <span className="skeleton" aria-hidden="true" />
          <span className="skeleton" aria-hidden="true" />
          <span className="skeleton" aria-hidden="true" />
        </div>
      )}
      {data?.status === "missing" &&
        (data.included === 0 ? (
          <p className="people-empty">
            {t("Importez une pièce pour obtenir le relevé des noms.")}
          </p>
        ) : (
          <div className="detected-names-bar">
            <Button
              type="button"
              variant="outline"
              disabled={readOnly || names.busy}
              onClick={() => void names.prepare()}
            >
              <RefreshCw size={15} aria-hidden="true" />
              {t("Préparer le relevé")}
            </Button>
            <p className="people-hint">
              {t(
                "Qwen lit chaque section des pièces publiées ; le relevé se prépare en arrière-plan.",
              )}
            </p>
          </div>
        ))}
      {data?.status === "preparing" && (
        <p className="processing-note" role="status">
          <LoaderCircle size={16} aria-hidden="true" className="spin" />
          {t("Préparation du relevé")} : {data.progress?.done ?? 0} /{" "}
          {data.progress?.total ?? 0} {t("sections lues")}
        </p>
      )}
      {data?.status === "error" && (
        <div className="error-message" role="alert">
          <span>
            {data.error === "qwen_unreachable"
              ? t("Qwen est injoignable : le relevé n’a pas pu être préparé.")
              : t("La préparation du relevé a échoué.")}
          </span>
          <Button
            type="button"
            variant="outline"
            disabled={readOnly || names.busy}
            onClick={() => void names.prepare()}
          >
            {t("Réessayer")}
          </Button>
        </div>
      )}
      {data?.status === "ready" && coverage && (
        <div className="detected-names-bar">
          <p className="people-hint">
            {coverage.units} {t("sections lues")}
            {coverage.rejected > 0 &&
              ` · ${coverage.rejected} ${t("propositions rejetées, introuvables dans la source")}`}
            {coverage.errors > 0 &&
              ` · ${coverage.errors} ${t("sections en erreur")}`}
            {data.excluded.length > 0 &&
              ` · ${data.excluded.length} ${t("pièces non publiées exclues")}`}
          </p>
          {coverage.errors > 0 && (
            <Button
              type="button"
              variant="outline"
              disabled={readOnly || names.busy}
              onClick={() => void names.prepare()}
            >
              {t("Compléter le relevé")}
            </Button>
          )}
        </div>
      )}
      {data?.status === "ready" && pending.length > 0 && (
        <>
          <div className="detected-names-filters">
            <label>
              <span>{t("Chercher un nom")}</span>
              <input
                type="search"
                dir="auto"
                value={text}
                onChange={(event) => {
                  setText(event.currentTarget.value);
                  setLimit(PAGE);
                }}
              />
            </label>
            <label>
              <span>{t("Type")}</span>
              <select
                value={kind}
                onChange={(event) => {
                  setKind(event.currentTarget.value as NameKind | "all");
                  setLimit(PAGE);
                }}
              >
                <option value="all">{t("Tous les types")}</option>
                {nameKinds.map((value) => (
                  <option key={value} value={value}>
                    {t(kindGroupLabel[value])}
                  </option>
                ))}
              </select>
            </label>
            {ignoredCount > 0 && (
              <label className="detected-names-toggle">
                <input
                  type="checkbox"
                  checked={withIgnored}
                  onChange={(event) =>
                    setWithIgnored(event.currentTarget.checked)
                  }
                />
                <span>
                  {t("Afficher les noms ignorés")} ({ignoredCount})
                </span>
              </label>
            )}
          </div>
          {!shown.length && (
            <p className="people-empty">
              {t("Aucun nom ne correspond à ces filtres.")}
            </p>
          )}
          <ul className="detected-names-list">
            {shown.slice(0, limit).map(({ head: name, close }) => (
              <li
                key={name.name_id}
                className={`detected-name ${name.ignored ? "is-ignored" : ""}`}
              >
                <div className="detected-name-body">
                  <p className="detected-name-title">
                    <strong>
                      <bdi>{name.name}</bdi>
                    </strong>
                    <span className="people-kind">
                      {t(kindLabel[name.kind])}
                    </span>
                  </p>
                  <small>
                    {name.document_count}{" "}
                    {t(name.document_count > 1 ? "pièces" : "pièce")}
                    {name.detail_count > 0 &&
                      ` · ${name.detail_count} ${t(name.detail_count > 1 ? "éléments relevés" : "élément relevé")}`}
                  </small>
                  {name.variants.length > 0 && (
                    <p className="detected-name-forms" dir="auto">
                      {t("Aussi écrit")} :{" "}
                      {name.variants.map((variant) => variant.text).join(" ; ")}
                    </p>
                  )}
                  {close.length > 0 && (
                    <p className="detected-name-forms" dir="auto">
                      {t("Écritures voisines")} :{" "}
                      {close.map((other) => other.name).join(" ; ")}
                    </p>
                  )}
                </div>
                <div className="detected-name-actions">
                  <Button
                    type="button"
                    variant="ghost"
                    onClick={() => onProfile(name.name_id)}
                  >
                    {t("Voir le profil")}
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    disabled={readOnly}
                    onClick={() => onAdopt(name)}
                  >
                    <Plus size={15} aria-hidden="true" />
                    {t("Ajouter au carnet")}
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    disabled={readOnly}
                    title={t(
                      name.ignored ? "Rétablir ce nom" : "Ignorer ce nom",
                    )}
                    aria-label={`${t(name.ignored ? "Rétablir ce nom" : "Ignorer ce nom")} : ${name.name}`}
                    onClick={() => void toggleIgnored(name)}
                  >
                    {name.ignored ? (
                      <Eye size={15} aria-hidden="true" />
                    ) : (
                      <EyeOff size={15} aria-hidden="true" />
                    )}
                  </Button>
                </div>
              </li>
            ))}
          </ul>
          {shown.length > limit && (
            <Button
              type="button"
              variant="ghost"
              onClick={() => setLimit(limit + PAGE)}
            >
              {t("Afficher plus de noms")} ({shown.length - limit})
            </Button>
          )}
        </>
      )}
      {data?.status === "ready" && !pending.length && (
        <p className="people-empty">
          {data.names.length
            ? t("Tous les noms relevés sont déjà repris dans le carnet.")
            : t("Aucun nom n’a été relevé dans les pièces.")}
        </p>
      )}
    </section>
  );
}
