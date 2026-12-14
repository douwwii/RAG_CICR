import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  FolderUp,
  LoaderCircle,
  X,
} from "lucide-react";
import { api } from "../api/client";
import { useLanguage } from "../i18n";
import {
  classifyFile,
  filesFromDrop,
  filesFromInput,
  folderOf,
  type FileFamily,
  type FolderFile,
} from "../fileKinds";
import { Button } from "./ui/button";

const familyLabels: Record<FileFamily, string> = {
  audio: "Audio",
  pdf: "PDF",
  office: "Documents bureautiques",
  image: "Photos et images",
  email: "Courriels",
  text: "Fichiers texte",
  html: "Pages web",
};

interface Report {
  sent: number;
  duplicates: number;
  failures: { path: string; error: string }[];
}

/**
 * Import d’un dossier du disque : bilan avant lancement, envoi fichier par fichier
 * (l’arborescence devient des sous-dossiers), puis bilan final. Le serveur indexe d’abord
 * les pièces numériques ; les OCR suivent dans leur propre file.
 */
export function FolderImportDialog({
  dossier,
  title,
  onClose,
  onImported,
  onDossierCreated,
}: {
  dossier: string;
  title: string;
  onClose: () => void;
  onImported: () => Promise<void>;
  /** Nouveau dossier d’enquête créé pour l’import : l’application le sélectionne. */
  onDossierCreated: (id: string) => Promise<void>;
}) {
  const { t } = useLanguage();
  const dialog = useRef<HTMLDialogElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const cancelled = useRef(false);
  const [files, setFiles] = useState<FolderFile[]>([]);
  const [target, setTarget] = useState<"current" | "new">("current");
  const [dragging, setDragging] = useState(false);
  const [reading, setReading] = useState(false);
  const [progress, setProgress] = useState<{
    done: number;
    total: number;
  } | null>(null);
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState("");
  const sending = !!progress && !report;

  useEffect(() => {
    dialog.current?.showModal();
    // webkitdirectory n’est pas un attribut React connu : le poser directement.
    input.current?.setAttribute("webkitdirectory", "");
  }, []);

  const root = files[0]?.path.split("/")[0] ?? "";
  const plan = useMemo(() => {
    const accepted: (FolderFile & { family: FileFamily })[] = [];
    const ignored: (FolderFile & { reason: string })[] = [];
    for (const item of files) {
      const kind = classifyFile(item.file);
      if ("family" in kind) accepted.push({ ...item, family: kind.family });
      else ignored.push({ ...item, reason: kind.reason });
    }
    const counts = new Map<FileFamily, number>();
    for (const item of accepted)
      counts.set(item.family, (counts.get(item.family) ?? 0) + 1);
    const size = accepted.reduce((sum, item) => sum + item.file.size, 0);
    return { accepted, ignored, counts, size };
  }, [files]);

  function choose(selected: FolderFile[]) {
    setError("");
    setReport(null);
    setProgress(null);
    setFiles(selected.sort((a, b) => a.path.localeCompare(b.path)));
  }

  async function start() {
    setError("");
    cancelled.current = false;
    let destination = dossier;
    try {
      if (target === "new") {
        const created = await api.createDossier(
          root || t("Dossier importé"),
          null,
        );
        destination = created.dossier_id;
      }
    } catch (e) {
      setError((e as Error).message);
      return;
    }
    // Dans le dossier actif, le dossier choisi devient un sous-dossier ; un nouveau dossier
    // d’enquête porte déjà son nom.
    const keepRoot = target === "current";
    const result: Report = { sent: 0, duplicates: 0, failures: [] };
    // Doublons conservés pour le bilan de l’onglet Pièces : chemin du fichier → pièce existante.
    const duplicates: { path: string; document_id: string }[] = [];
    setProgress({ done: 0, total: plan.accepted.length });
    for (const [index, item] of plan.accepted.entries()) {
      if (cancelled.current) break;
      try {
        const response = await api.upload(
          destination,
          item.file,
          undefined,
          folderOf(item.path, keepRoot),
        );
        if (response.duplicate) {
          result.duplicates++;
          duplicates.push({ path: item.path, document_id: response.job.document_id });
        } else result.sent++;
        for (const attachment of response.attachments ?? []) {
          if (attachment.error)
            result.failures.push({
              path: attachment.name,
              error: attachment.error,
            });
          else if (attachment.duplicate) {
            result.duplicates++;
            if (attachment.job)
              duplicates.push({ path: attachment.name, document_id: attachment.job.document_id });
          }
          else result.sent++;
        }
      } catch (e) {
        result.failures.push({ path: item.path, error: (e as Error).message });
      }
      setProgress({ done: index + 1, total: plan.accepted.length });
    }
    setReport(result);
    // Bilan conservé par le serveur : fichiers ignorés, échecs d’envoi et doublons.
    await api
      .saveImportReport(destination, {
        root: root || t("Dossier importé"),
        ignored: [
          ...plan.ignored.map(({ path, reason }) => ({ path, reason })),
          ...result.failures.map(({ path, error }) => ({ path, reason: error })),
        ]
          .slice(0, 2000)
          .map(({ path, reason }) => ({ path: path.slice(-1000), reason: reason.slice(0, 300) })),
        duplicates: duplicates.slice(0, 2000).map((item) => ({ ...item, path: item.path.slice(-1000) })),
      })
      .catch(() => undefined);
    if (destination !== dossier) await onDossierCreated(destination);
    else await onImported();
  }

  return (
    <dialog
      ref={dialog}
      className="import-dialog folder-import"
      aria-labelledby="folder-import-title"
      onCancel={(event) => {
        if (sending) event.preventDefault();
        else onClose();
      }}
    >
      <div className="dialog-head">
        <span className="file-square">
          <FolderUp size={22} />
        </span>
        <Button
          variant="ghost"
          size="icon"
          disabled={sending}
          onClick={onClose}
          aria-label={t("Fermer l’importation")}
        >
          <X size={18} />
        </Button>
      </div>
      <h2 id="folder-import-title">{t("Importer un dossier complet")}</h2>
      <p className="muted">
        {t(
          "Sillage conserve les sous-dossiers et transcrit les scans, photos et enregistrements audio en arrière-plan.",
        )}
      </p>

      {!progress && (
        <>
          <button
            type="button"
            disabled={reading}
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
              setReading(true);
              filesFromDrop(e.dataTransfer.items)
                .then(choose)
                .catch(() =>
                  setError(
                    t(
                      "Lecture du dossier impossible. Choisissez-le avec le bouton.",
                    ),
                  ),
                )
                .finally(() => setReading(false));
            }}
          >
            {reading ? (
              <LoaderCircle size={25} className="spin" />
            ) : (
              <FolderUp size={25} />
            )}
            <strong>{root ? root : t("Déposez un dossier ici")}</strong>
            <span>
              {root
                ? t("Choisir un autre dossier")
                : t("ou cliquez pour le choisir")}
            </span>
            <small>
              {t(
                "PDF, bureautique, photos, courriels, pages web, audio et fichiers texte.",
              )}
            </small>
          </button>
          <input
            ref={input}
            type="file"
            multiple
            hidden
            onChange={(e) =>
              e.target.files && choose(filesFromInput(e.target.files))
            }
          />
        </>
      )}

      {files.length > 0 && !progress && (
        <section className="folder-plan" aria-label={t("Bilan avant import")}>
          <p>
            <strong>
              {plan.accepted.length} {t("fichier(s) à importer")}
            </strong>{" "}
            · {(plan.size / 1024 / 1024).toFixed(1)} {t("Mo")}
          </p>
          <ul className="folder-plan-counts">
            {[...plan.counts].map(([family, count]) => (
              <li key={family}>
                {t(familyLabels[family])} : {count}
              </li>
            ))}
          </ul>
          {plan.ignored.length > 0 && (
            <details className="folder-plan-ignored">
              <summary>
                {plan.ignored.length} {t("fichier(s) ignoré(s)")}
              </summary>
              <ul>
                {plan.ignored.map((item) => (
                  <li key={item.path}>
                    <bdi>{item.path}</bdi> — {t(item.reason)}
                  </li>
                ))}
              </ul>
            </details>
          )}
          <fieldset className="folder-target">
            <legend>{t("Destination")}</legend>
            <label>
              <input
                type="radio"
                name="folder-target"
                checked={target === "current"}
                onChange={() => setTarget("current")}
              />
              <span>
                {t("Dans le dossier")} <strong dir="auto">{title}</strong>,{" "}
                {t("sous-dossier")} <strong><bdi>{root}</bdi></strong>
              </span>
            </label>
            <label>
              <input
                type="radio"
                name="folder-target"
                checked={target === "new"}
                onChange={() => setTarget("new")}
              />
              <span>
                {t("Dans un nouveau dossier d’enquête nommé")}{" "}
                <strong><bdi>{root}</bdi></strong>
              </span>
            </label>
          </fieldset>
        </section>
      )}

      {progress && (
        <section className="folder-progress" aria-live="polite">
          <progress max={progress.total} value={progress.done} />
          <p>
            {report ? t("Envoi terminé") : t("Envoi des fichiers")} :{" "}
            {progress.done} / {progress.total}
          </p>
        </section>
      )}

      {report && (
        <div className="success-message" role="status">
          <CheckCircle2 size={18} />
          <span>
            {report.sent} {t("pièce(s) reçue(s)")}, {report.duplicates}{" "}
            {t("déjà présente(s)")}, {report.failures.length} {t("refusée(s)")},{" "}
            {plan.ignored.length} {t("ignorée(s)")}.{" "}
            {t(
              "Le traitement se poursuit dans la liste des pièces : la recherche porte sur les pièces prêtes.",
            )}
          </span>
        </div>
      )}
      {report && report.failures.length > 0 && (
        <details className="folder-plan-ignored" open>
          <summary>{t("Fichiers refusés")}</summary>
          <ul>
            {report.failures.map((item) => (
              <li key={item.path}>
                <bdi>{item.path}</bdi> — {t(item.error)}
              </li>
            ))}
          </ul>
        </details>
      )}
      {error && (
        <div className="error-message" role="alert">
          <AlertCircle size={18} />
          <span>{error}</span>
        </div>
      )}

      <div className="dialog-actions">
        {sending ? (
          <Button
            type="button"
            variant="outline"
            onClick={() => (cancelled.current = true)}
          >
            {t("Arrêter l’envoi")}
          </Button>
        ) : report ? (
          <Button type="button" onClick={onClose}>
            {t("Voir les pièces")}
          </Button>
        ) : (
          <>
            <Button type="button" variant="outline" onClick={onClose}>
              {t("Annuler")}
            </Button>
            <Button
              type="button"
              disabled={!plan.accepted.length}
              onClick={() => void start()}
            >
              <FolderUp size={16} aria-hidden="true" />
              {t("Lancer l’ingestion")}
            </Button>
          </>
        )}
      </div>
    </dialog>
  );
}
