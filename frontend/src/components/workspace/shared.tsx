import {
  CircleCheck,
  CircleDashed,
  CircleSlash,
  CircleX,
  Trash2,
} from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { useLanguage } from "../../i18n";
import { statusLabel, statuses } from "../../lib/workspace";
import type { WorkspaceItem, WorkspaceStatus } from "../../types";
import { Button } from "../ui/button";

export const statusIcon = {
  to_check: CircleDashed,
  confirmed: CircleCheck,
  contradicted: CircleX,
  dismissed: CircleSlash,
} as const;

export function excerptLabel(item: WorkspaceItem) {
  const text = item.text.length > 90 ? item.text.slice(0, 89) + "…" : item.text;
  return `${item.document_name}${item.page ? ` (p. ${item.page})` : ""} — ${text}`;
}

export function toggle(list: string[], value: string, checked: boolean) {
  return checked
    ? [...list.filter((id) => id !== value), value]
    : list.filter((id) => id !== value);
}

/** Pastille de statut : icône et libellé, jamais la couleur seule. */
export function StatusBadge({ status }: { status: WorkspaceStatus }) {
  const { t } = useLanguage();
  const Icon = statusIcon[status];
  return (
    <span className="status-badge" data-status={status}>
      <Icon size={14} aria-hidden="true" />
      {t(statusLabel[status])}
    </span>
  );
}

/** Choix du statut en un clic, visible d’un coup d’œil. */
export function StatusChips({
  value,
  onChange,
  disabled,
  label,
}: {
  value: WorkspaceStatus;
  onChange: (status: WorkspaceStatus) => void;
  disabled?: boolean;
  label?: string;
}) {
  const { t } = useLanguage();
  return (
    <div
      className="status-chips"
      role="radiogroup"
      aria-label={label ?? t("Statut")}
    >
      {statuses.map((status) => {
        const Icon = statusIcon[status];
        return (
          <button
            key={status}
            type="button"
            role="radio"
            aria-checked={value === status}
            className="status-chip"
            data-status={status}
            disabled={disabled}
            onClick={() => value !== status && onChange(status)}
          >
            <Icon size={14} aria-hidden="true" />
            {t(statusLabel[status])}
          </button>
        );
      })}
    </div>
  );
}

/** Suppression en deux temps, sans fenêtre du navigateur. */
export function ConfirmButton({
  onConfirm,
  disabled,
  label,
  question,
  children,
}: {
  onConfirm: () => void;
  disabled?: boolean;
  label?: string;
  question: string;
  children?: ReactNode;
}) {
  const { t } = useLanguage();
  const [asking, setAsking] = useState(false);
  const confirm = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (asking) confirm.current?.focus();
  }, [asking]);
  if (!asking)
    return (
      <Button
        type="button"
        variant="ghost"
        className="danger-ghost"
        disabled={disabled}
        onClick={() => setAsking(true)}
      >
        {children ?? (
          <>
            <Trash2 size={15} aria-hidden="true" />
            {label ?? t("Supprimer")}
          </>
        )}
      </Button>
    );
  return (
    <span className="confirm-inline" role="group" aria-label={question}>
      <span>{question}</span>
      <Button
        ref={confirm}
        type="button"
        variant="ghost"
        className="danger-ghost"
        onClick={() => {
          setAsking(false);
          onConfirm();
        }}
      >
        {t("Oui, supprimer")}
      </Button>
      <Button type="button" variant="ghost" onClick={() => setAsking(false)}>
        {t("Annuler")}
      </Button>
    </span>
  );
}

/** Cases à cocher pour lier des passages épinglés, avec recherche si la liste est longue. */
export function ItemPicker({
  items,
  selected,
  onChange,
  disabled,
}: {
  items: WorkspaceItem[];
  selected: string[];
  onChange: (ids: string[]) => void;
  disabled: boolean;
}) {
  const { t } = useLanguage();
  const [filter, setFilter] = useState("");
  if (!items.length)
    return (
      <p className="workspace-empty">
        {t("Aucun passage épinglé à lier pour l’instant.")}
      </p>
    );
  const needle = filter.trim().toLocaleLowerCase();
  const shown = needle
    ? items.filter(
        (item) =>
          selected.includes(item.item_id) ||
          excerptLabel(item).toLocaleLowerCase().includes(needle),
      )
    : items;
  return (
    <fieldset className="workspace-picker" disabled={disabled}>
      <legend>
        {t("Passages à l’appui")} ({selected.length})
      </legend>
      {items.length > 6 && (
        <input
          className="workspace-picker-filter"
          type="search"
          value={filter}
          dir="auto"
          placeholder={t("Filtrer les passages…")}
          aria-label={t("Filtrer les passages…")}
          onChange={(event) => setFilter(event.currentTarget.value)}
        />
      )}
      <div className="workspace-picker-list">
        {shown.map((item) => (
          <label key={item.item_id}>
            <input
              type="checkbox"
              checked={selected.includes(item.item_id)}
              onChange={(event) =>
                onChange(
                  toggle(selected, item.item_id, event.currentTarget.checked),
                )
              }
            />
            <span dir="auto">{excerptLabel(item)}</span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

/** Liste des passages liés, affichée sous une note, une relation ou un événement. */
export function LinkedItems({
  ids,
  items,
  onShow,
}: {
  ids: string[];
  items: WorkspaceItem[];
  onShow?: (id: string) => void;
}) {
  const { t } = useLanguage();
  const linked = ids
    .map((id) => items.find((item) => item.item_id === id))
    .filter(Boolean) as WorkspaceItem[];
  if (!linked.length) return null;
  return (
    <div className="workspace-linked">
      <span>{t("Passages à l’appui")}</span>
      <ul>
        {linked.map((item) => (
          <li key={item.item_id} dir="auto">
            {onShow ? (
              <button type="button" onClick={() => onShow(item.item_id)}>
                {excerptLabel(item)}
              </button>
            ) : (
              excerptLabel(item)
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function useRunner(onError: (message: string) => void) {
  return async function run(action: () => Promise<unknown>) {
    onError("");
    try {
      await action();
      return true;
    } catch (e) {
      onError((e as Error).message);
      return false;
    }
  };
}
