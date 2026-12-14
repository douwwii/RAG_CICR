import { useEffect, useId, useRef, useState } from "react";
import { useLanguage } from "../i18n";
import { Button } from "./ui/button";

/**
 * Saisie d’un chemin de sous-dossier (« Auditions/2024 ») : création, renommage
 * ou rangement d’une pièce. Les sous-dossiers existants sont proposés.
 */
export function FolderDialog({
  title,
  initial = "",
  suggestions,
  allowRoot = false,
  submitLabel,
  onSubmit,
  onClose,
}: {
  title: string;
  initial?: string;
  suggestions: string[];
  /** Un chemin vide désigne la racine du dossier d’enquête. */
  allowRoot?: boolean;
  submitLabel: string;
  onSubmit: (path: string) => Promise<void>;
  onClose: () => void;
}) {
  const { t } = useLanguage();
  const dialog = useRef<HTMLDialogElement>(null);
  const id = useId();
  const [value, setValue] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  const path = value
    .split("/")
    .map((part) => part.trim())
    .filter(Boolean)
    .join("/");
  async function submit() {
    setBusy(true);
    setError("");
    try {
      await onSubmit(path);
      onClose();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }
  return (
    <dialog
      ref={dialog}
      className="manage-dialog folder-dialog"
      aria-labelledby={`${id}-title`}
      onCancel={(event) => {
        if (busy) event.preventDefault();
        else onClose();
      }}
    >
      <form
        method="dialog"
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <h2 id={`${id}-title`}>{title}</h2>
        <label htmlFor={`${id}-path`}>{t("Chemin du sous-dossier")}</label>
        <input
          id={`${id}-path`}
          autoFocus
          list={`${id}-folders`}
          value={value}
          placeholder={
            allowRoot
              ? t("Vide : racine du dossier")
              : t("Par exemple : Auditions/2024")
          }
          maxLength={3000}
          onChange={(e) => setValue(e.target.value)}
        />
        <datalist id={`${id}-folders`}>
          {suggestions.map((folder) => (
            <option key={folder} value={folder} />
          ))}
        </datalist>
        <p className="muted">{t("Séparez les niveaux par « / ».")}</p>
        {error && (
          <p className="error-message" role="alert">
            {t(error)}
          </p>
        )}
        <div className="dialog-actions">
          <Button
            type="button"
            variant="outline"
            disabled={busy}
            onClick={onClose}
          >
            {t("Annuler")}
          </Button>
          <Button
            type="submit"
            disabled={busy || (!allowRoot && !path) || path === initial}
          >
            {submitLabel}
          </Button>
        </div>
      </form>
    </dialog>
  );
}
