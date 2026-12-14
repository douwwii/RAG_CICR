import { useLanguage } from "../i18n";
import { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  FileUp,
  FolderUp,
  LoaderCircle,
  Upload,
  X,
} from "lucide-react";
import { api } from "../api/client";
import { Button } from "./ui/button";
export function ImportDialog({
  dossier,
  title,
  onClose,
  onImported,
  onScan,
  onFolder,
}: {
  dossier: string;
  title: string;
  onClose: () => void;
  onImported: () => Promise<void>;
  /** Ouvre l’outil de numérisation pour un document scanné. */
  onScan?: () => void;
  /** Ouvre l’import d’un dossier complet. */
  onFolder?: () => void;
}) {
  const { t } = useLanguage();
  const dialog = useRef<HTMLDialogElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const originalInput = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [original, setOriginal] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [dragging, setDragging] = useState(false);
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  function select(candidate?: File) {
    setError("");
    setMessage("");
    setFile(null);
    setOriginal(null);
    if (originalInput.current) originalInput.current.value = "";
    if (!candidate) return;
    setFile(candidate);
  }
  async function submit() {
    if (!file) return;
    setBusy(true);
    setError("");
    try {
      const result = await api.upload(dossier, file, original ?? undefined);
      setMessage(
        result.duplicate
          ? t(
              "Ce document existe déjà dans ce dossier. Son statut figure dans la liste des documents.",
            )
          : t(
              "Document reçu. Vous pouvez suivre son traitement dans la liste des documents.",
            ),
      );
      setFile(null);
      setOriginal(null);
      if (input.current) input.current.value = "";
      await onImported();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <dialog
      ref={dialog}
      className="import-dialog"
      aria-labelledby="import-title"
      onCancel={(event) => {
        if (busy) event.preventDefault();
        else onClose();
      }}
    >
      <div className="dialog-head">
        <span className="file-square">
          <FileUp size={22} />
        </span>
        <Button
          variant="ghost"
          size="icon"
          disabled={busy}
          onClick={onClose}
          aria-label={t("Fermer l’importation")}
        >
          <X size={18} />
        </Button>
      </div>
      <h2 id="import-title">{t("Ajouter une pièce au dossier")}</h2>
      <p className="muted">
        {t("Sillage lit la pièce et la prépare pour la recherche. Pour un PDF, cela peut prendre quelques minutes ; vous pouvez continuer à travailler pendant ce temps.")}
      </p>
      <div className="destination">
        <span>{t("Dossier")}</span>
        <strong>{title}</strong>
      </div>
      <button
        disabled={busy}
        className={`dropzone ${dragging ? "dragging" : ""}`}
        onClick={() => input.current?.click()}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          select(e.dataTransfer.files[0]);
        }}
      >
        <Upload size={25} />
        <strong>{file ? file.name : t("Déposez votre document ici")}</strong>
        <span>
          {file
            ? `${(file.size / 1024).toFixed(0)} KB · ${t("Prêt à envoyer")}`
            : t("ou cliquez pour choisir un fichier")}
        </span>
        <small>
          {t("PDF, Word, Excel, PowerPoint, OpenDocument, photos, courriels, pages web et fichiers texte.")}
        </small>
      </button>
      <input
        ref={input}
        type="file"
        hidden
        onChange={(e) => select(e.target.files?.[0])}
      />
      <p className="import-limit">
        {t("PDF de 100 000 pages au plus. Documents de 50 millions de caractères au plus.")}
      </p>
      <p className="import-scan">
        {t("Les scans et les photos sont transcrits automatiquement par Qwen, puis signalés « OCR non relu ».")}
        {onScan && (
          <>
            {" "}
            <button type="button" className="link-button" disabled={busy} onClick={onScan}>
              {t("Numériser un scan sans l’ajouter au dossier")}
            </button>
          </>
        )}
      </p>
      {onFolder && (
        <Button type="button" variant="outline" disabled={busy} onClick={onFolder}>
          <FolderUp size={16} aria-hidden="true" />
          {t("Importer un dossier complet")}
        </Button>
      )}
      {file && !file.name.toLowerCase().endsWith(".pdf") && (
        <div className="import-original">
          <label htmlFor="import-original-file">
            {t("PDF original de la transcription (facultatif)")}
          </label>
          <input
            id="import-original-file"
            ref={originalInput}
            type="file"
            accept=".pdf,application/pdf"
            disabled={busy}
            onChange={(e) => {
              setError("");
              setOriginal(e.target.files?.[0] ?? null);
            }}
          />
          {original && (
            <Button
              variant="ghost"
              disabled={busy}
              onClick={() => {
                setOriginal(null);
                if (originalInput.current) originalInput.current.value = "";
              }}
            >
              {t("Retirer le PDF")}
            </Button>
          )}
          <p className="import-limit">
            {t("Les titres « ## Page N » de la transcription doivent correspondre aux pages du PDF.")}
          </p>
        </div>
      )}
      {error && (
        <div className="error-message" role="alert">
          <AlertCircle size={17} />
          {t(error)}
        </div>
      )}
      {message && (
        <div className="success-message" role="status">
          <CheckCircle2 size={18} />
          {t(message)}
        </div>
      )}
      <div className="dialog-actions">
        <Button variant="outline" onClick={onClose} disabled={busy}>
          {message ? t("Fermer") : t("Annuler")}
        </Button>
        <Button
          onClick={() => {
            void submit();
          }}
          disabled={!file || busy}
        >
          {busy ? (
            <LoaderCircle className="spin" size={16} />
          ) : (
            <Upload size={16} />
          )}{" "}
          {busy ? t("Envoi du document…") : t("Ajouter au dossier")}
        </Button>
      </div>
    </dialog>
  );
}
