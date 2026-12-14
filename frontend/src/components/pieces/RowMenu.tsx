import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { MoreHorizontal } from "lucide-react";
import { useLanguage } from "../../i18n";

export interface MenuAction {
  label: string;
  icon: ReactNode;
  run: () => void;
  danger?: boolean;
}

/** Menu d’actions d’une ligne ou d’une fiche : les actions rares restent hors de vue. */
export function RowMenu({
  label,
  actions,
}: {
  label: string;
  actions: MenuAction[];
}) {
  const { t } = useLanguage();
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (event: MouseEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    };
    const key = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
        trigger.current?.focus();
      }
    };
    document.addEventListener("mousedown", away);
    window.addEventListener("keydown", key);
    root.current?.querySelector<HTMLButtonElement>("[role=menuitem]")?.focus();
    return () => {
      document.removeEventListener("mousedown", away);
      window.removeEventListener("keydown", key);
    };
  }, [open]);
  if (!actions.length) return null;
  return (
    <div className="row-menu" ref={root}>
      <button
        ref={trigger}
        type="button"
        className="row-menu-trigger"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={`${t("Actions pour")} ${label}`}
        title={t("Plus d’actions")}
        onClick={() => setOpen((v) => !v)}
      >
        <MoreHorizontal size={16} aria-hidden="true" />
      </button>
      {open && (
        <div className="row-menu-list" role="menu">
          {actions.map((action) => (
            <button
              key={action.label}
              type="button"
              role="menuitem"
              className={action.danger ? "danger-text" : undefined}
              onClick={() => {
                setOpen(false);
                action.run();
              }}
            >
              {action.icon}
              {t(action.label)}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
