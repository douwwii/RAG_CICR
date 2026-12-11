import { useLanguage } from "../i18n";
import type { ServicesHealth } from "../types";

/** Voyant des services distants : savoir avant de lancer une opération longue. */
export function ServiceStatus({ health }: { health: ServicesHealth | null }) {
  const { t } = useLanguage();
  if (!health) return null;
  const rows = [
    {
      key: "analysis",
      label: "Analyse automatique",
      state: health.analysis.status,
    },
    {
      key: "transcription",
      label: "Transcription des scans",
      state: health.transcription.status,
    },
  ] as const;
  return (
    <details className="service-status">
      <summary>
        {rows.map((row) => (
          <span
            key={row.key}
            className="service-dot"
            data-state={row.state}
            aria-hidden="true"
          />
        ))}
        {t(
          rows.every((row) => row.state === "ok")
            ? "Services disponibles"
            : rows.some((row) => row.state === "unreachable")
              ? "Service distant injoignable"
              : "État des services inconnu",
        )}
      </summary>
      <div className="service-status-panel">
        <ul>
          {rows.map((row) => (
            <li key={row.key}>
              <span
                className="service-dot"
                data-state={row.state}
                aria-hidden="true"
              />
              <span>
                <strong>{t(row.label)}</strong>
                <small>
                  {t(
                    row.state === "ok"
                      ? "Disponible"
                      : row.state === "unreachable"
                        ? "Injoignable"
                        : "Inconnu",
                  )}
                </small>
              </span>
            </li>
          ))}
        </ul>
        {rows.some((row) => row.state === "unreachable") && (
          <p>
            {t(
              "Sans analyse automatique, la recherche rapide reste possible : elle classe les passages par proximité de sens, sans avis sur leur pertinence. Pour rétablir le service, vérifiez la connexion au serveur distant (voir le guide d’installation).",
            )}
          </p>
        )}
      </div>
    </details>
  );
}
