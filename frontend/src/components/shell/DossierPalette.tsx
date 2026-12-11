import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import {
  Check,
  Folder,
  FolderArchive,
  Plus,
  Search,
  Settings2,
} from "lucide-react";
import { useLanguage } from "../../i18n";
import { Button } from "../ui/button";
import type { Dossier } from "../../types";

/**
 * Palette des dossiers (Ctrl K) : retrouver, ouvrir, gérer ou créer un dossier
 * sans quitter l’écran en cours. Le clavier suffit : ↑ ↓ pour parcourir,
 * Entrée pour ouvrir, Échap pour fermer.
 */
export function DossierPalette({
  open,
  dossiers,
  current,
  loading,
  error,
  onRetry,
  onClose,
  onSelect,
  onManage,
  onCreate,
}: {
  open: boolean;
  dossiers: Dossier[];
  current: string;
  loading: boolean;
  error: string;
  onRetry: () => void;
  onClose: () => void;
  onSelect: (dossier: Dossier) => void;
  onManage: (dossier: Dossier) => void;
  onCreate: () => void;
}) {
  const { t } = useLanguage();
  const dialog = useRef<HTMLDialogElement>(null);
  const field = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const [query, setQuery] = useState("");
  const currentArchived = !!dossiers.find((d) => d.dossier_id === current)
    ?.archived;
  const [archivedView, setArchivedView] = useState(currentArchived);
  const [cursor, setCursor] = useState(0);

  useLayoutEffect(() => {
    const element = dialog.current;
    if (!element) return;
    if (open && !element.open) {
      setQuery("");
      setArchivedView(currentArchived);
      element.showModal();
      requestAnimationFrame(() => field.current?.focus());
    } else if (!open && element.open) element.close();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const counts = useMemo(
    () => ({
      active: dossiers.filter((d) => !d.archived).length,
      archived: dossiers.filter((d) => d.archived).length,
    }),
    [dossiers],
  );
  const visible = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase();
    return dossiers.filter(
      (d) =>
        !!d.archived === archivedView &&
        (!needle || d.title.toLocaleLowerCase().includes(needle)),
    );
  }, [dossiers, query, archivedView]);

  useEffect(() => {
    const index = visible.findIndex((d) => d.dossier_id === current);
    setCursor(index >= 0 && !query ? index : 0);
  }, [visible, current, query]);

  useEffect(() => {
    list.current
      ?.querySelector<HTMLElement>(`[data-index="${cursor}"]`)
      ?.scrollIntoView({ block: "nearest" });
  }, [cursor]);

  function keys(event: React.KeyboardEvent) {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setCursor((c) => Math.min(visible.length - 1, c + 1));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setCursor((c) => Math.max(0, c - 1));
    } else if (event.key === "Enter" && !event.nativeEvent.isComposing) {
      const target = visible[cursor];
      if (target) {
        event.preventDefault();
        onSelect(target);
      }
    }
  }

  const optionId = (index: number) => `dossier-option-${index}`;
  return (
    <dialog
      ref={dialog}
      className="palette"
      aria-labelledby="palette-title"
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <h2 id="palette-title" className="sr-only">
        {t("Changer de dossier")}
      </h2>
      <div className="palette-search">
        <Search size={18} aria-hidden="true" />
        <input
          ref={field}
          type="search"
          role="combobox"
          aria-expanded="true"
          aria-controls="dossier-options"
          aria-activedescendant={visible.length ? optionId(cursor) : undefined}
          aria-label={t("Rechercher un dossier")}
          placeholder={t("Rechercher un dossier…")}
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={keys}
          dir="auto"
        />
        <kbd>{t("Échap")}</kbd>
      </div>
      <div className="palette-tabs" role="group" aria-label={t("Dossiers")}>
        <button
          type="button"
          aria-pressed={!archivedView}
          onClick={() => setArchivedView(false)}
        >
          {t("En cours")} <span>{counts.active}</span>
        </button>
        <button
          type="button"
          aria-pressed={archivedView}
          onClick={() => setArchivedView(true)}
        >
          {t("Archivés")} <span>{counts.archived}</span>
        </button>
      </div>
      <div className="palette-body">
        {loading && !dossiers.length && (
          <div className="palette-skeleton" role="status">
            <span className="sr-only">{t("Chargement…")}</span>
            {[0, 1, 2].map((i) => (
              <span key={i} className="skeleton" />
            ))}
          </div>
        )}
        {error && (
          <div className="error-message" role="alert">
            {t(error)}
            <Button variant="outline" onClick={onRetry}>
              {t("Réessayer")}
            </Button>
          </div>
        )}
        {!loading && !error && !visible.length && (
          <p className="palette-empty" role="status">
            {query
              ? t("Aucun dossier ne correspond à cette recherche.")
              : t(archivedView ? "Aucun dossier archivé" : "Aucun dossier")}
          </p>
        )}
        <ul
          ref={list}
          id="dossier-options"
          role="listbox"
          aria-label={t(archivedView ? "Dossiers archivés" : "Dossiers")}
        >
          {visible.map((d, index) => (
            <li
              key={d.dossier_id}
              id={optionId(index)}
              role="option"
              aria-selected={index === cursor}
              data-index={index}
              data-current={d.dossier_id === current || undefined}
              className="palette-option"
              onMouseMove={() => setCursor(index)}
            >
              <button
                type="button"
                tabIndex={-1}
                className="palette-open"
                onClick={() => onSelect(d)}
              >
                {d.archived ? (
                  <FolderArchive size={17} aria-hidden="true" />
                ) : (
                  <Folder size={17} aria-hidden="true" />
                )}
                <span dir="auto">{d.title}</span>
                {d.dossier_id === current && (
                  <Check
                    size={16}
                    className="palette-check"
                    aria-label={t("Dossier ouvert")}
                  />
                )}
              </button>
              <button
                type="button"
                className="palette-manage"
                aria-label={`${t("Gérer le dossier")} : ${d.title}`}
                title={t("Gérer le dossier")}
                onClick={() => onManage(d)}
              >
                <Settings2 size={16} aria-hidden="true" />
              </button>
            </li>
          ))}
        </ul>
      </div>
      <footer className="palette-footer">
        <Button type="button" variant="outline" onClick={onCreate}>
          <Plus size={16} aria-hidden="true" />
          {t("Nouveau dossier")}
        </Button>
        <span className="palette-hint" aria-hidden="true">
          <kbd>↑</kbd>
          <kbd>↓</kbd> {t("pour parcourir")}, <kbd>{t("Entrée")}</kbd>{" "}
          {t("pour ouvrir")}
        </span>
      </footer>
    </dialog>
  );
}
