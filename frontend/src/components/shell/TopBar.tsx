import type { LucideIcon } from "lucide-react";
import { ChevronsUpDown, Moon, Sun } from "lucide-react";
import { LanguageSelector, useLanguage } from "../../i18n";
import { HelpDialog } from "../HelpDialog";
import { ServiceStatus } from "../ServiceStatus";
import type { Dossier, ServicesHealth } from "../../types";

export type Theme = "night" | "day";

export type NavItem<T extends string> = {
  id: T;
  label: string;
  /** Libellé court de la barre d’onglets mobile, si le libellé complet est long. */
  short?: string;
  icon: LucideIcon;
  count?: number;
};

/** Marque : le sillage d’un bateau, deux vagues dont l’une s’efface. */
export function SillageMark({ size = 22 }: { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      aria-hidden="true"
    >
      <path d="M3 16.5c3 0 3-2 6-2s3 2 6 2 3-2 6-2" />
      <path d="M6 11c2 0 2.5-1.5 4.5-1.5S13 11 15 11" opacity=".5" />
    </svg>
  );
}

/**
 * Barre haute : le dossier actif se change comme une commande (Ctrl K),
 * les outils restent visibles, les réglages de session à l’extrémité.
 */
export function TopBar<T extends string>({
  active,
  catalogLoading,
  onOpenDossiers,
  items,
  current,
  onNavigate,
  services,
  theme,
  onTheme,
}: {
  active?: Dossier;
  catalogLoading: boolean;
  onOpenDossiers: () => void;
  items: NavItem<T>[];
  current: T;
  onNavigate: (id: T) => void;
  services: ServicesHealth | null;
  theme: Theme;
  onTheme: (theme: Theme) => void;
}) {
  const { t } = useLanguage();
  return (
    <header className="topbar">
      <div className="topbar-brand">
        <SillageMark />
        <span>Sillage</span>
      </div>
      <button
        type="button"
        className="dossier-switch"
        onClick={onOpenDossiers}
        aria-haspopup="dialog"
        aria-keyshortcuts="Control+K"
        title={t("Changer de dossier")}
      >
        <span className="dossier-switch-label">
          <small>{t("Dossier")}</small>
          <strong dir="auto">
            {active?.title ??
              (catalogLoading ? t("Chargement…") : t("Aucun dossier ouvert"))}
          </strong>
        </span>
        {active?.archived && (
          <span className="archived-badge">{t("Archivé")}</span>
        )}
        <kbd className="dossier-switch-key">Ctrl K</kbd>
        <ChevronsUpDown size={15} aria-hidden="true" />
      </button>
      <nav className="tool-nav" aria-label={t("Outils")}>
        {items.map(({ id, label, short, icon: Icon, count }) => (
          <button
            key={id}
            type="button"
            className="tool-nav-item"
            aria-current={current === id ? "page" : undefined}
            onClick={() => onNavigate(id)}
          >
            <Icon size={18} aria-hidden="true" />
            <span
              className="tool-nav-label"
              data-has-short={short ? "" : undefined}
            >
              {t(label)}
            </span>
            {short && <span className="tool-nav-short">{t(short)}</span>}
            {!!count && (
              <span className="tool-nav-count" aria-label={`${count}`}>
                {count}
              </span>
            )}
          </button>
        ))}
      </nav>
      <div className="topbar-end">
        <ServiceStatus health={services} />
        <button
          type="button"
          className="theme-toggle"
          aria-pressed={theme === "day"}
          title={t(
            theme === "night"
              ? "Passer au thème clair"
              : "Passer au thème sombre",
          )}
          aria-label={t(
            theme === "night"
              ? "Passer au thème clair"
              : "Passer au thème sombre",
          )}
          onClick={() => onTheme(theme === "night" ? "day" : "night")}
        >
          {theme === "night" ? (
            <Sun size={17} aria-hidden="true" />
          ) : (
            <Moon size={17} aria-hidden="true" />
          )}
        </button>
        <LanguageSelector />
        <HelpDialog />
      </div>
    </header>
  );
}
