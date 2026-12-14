/**
 * Classement des fichiers d’un dossier à importer, aligné sur src/file_formats.py :
 * le bilan affiché avant l’envoi annonce les mêmes refus que le serveur.
 */
export type FileFamily = "pdf" | "text" | "office" | "image" | "email" | "html";

const families: Record<Exclude<FileFamily, "text">, string[]> = {
  pdf: [".pdf"],
  html: [".html", ".htm", ".xhtml"],
  office: [
    ".doc",
    ".docx",
    ".docm",
    ".odt",
    ".rtf",
    ".wpd",
    ".pages",
    ".ppt",
    ".pptx",
    ".odp",
    ".key",
    ".xls",
    ".xlsx",
    ".xlsm",
    ".ods",
    ".numbers",
  ],
  image: [
    ".jpg",
    ".jpeg",
    ".png",
    ".tif",
    ".tiff",
    ".bmp",
    ".gif",
    ".webp",
    ".heic",
    ".heif",
  ],
  email: [".eml", ".msg"],
};

/** Raisons de refus, libellés traduits par l’appelant. */
export const ignoredReasons = {
  audio: "Fichier audio : la transcription audio n’est pas prise en charge.",
  video: "Fichier vidéo : la transcription vidéo n’est pas prise en charge.",
  archive: "Archive : extrayez-la puis importez son contenu.",
  program: "Programme ou image disque : non pris en charge.",
  system: "Fichier système ou temporaire ignoré.",
  empty: "Fichier vide.",
} as const;

const ignored: Record<string, keyof typeof ignoredReasons> = Object.fromEntries(
  [
    ...[
      ".mp3",
      ".wav",
      ".m4a",
      ".aac",
      ".ogg",
      ".oga",
      ".opus",
      ".flac",
      ".wma",
      ".amr",
    ].map((e) => [e, "audio"]),
    ...[
      ".mp4",
      ".mov",
      ".avi",
      ".mkv",
      ".webm",
      ".wmv",
      ".m4v",
      ".3gp",
      ".mpg",
      ".mpeg",
    ].map((e) => [e, "video"]),
    ...[".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz"].map(
      (e) => [e, "archive"],
    ),
    ...[
      ".exe",
      ".dll",
      ".so",
      ".dylib",
      ".app",
      ".msi",
      ".dmg",
      ".iso",
      ".bin",
    ].map((e) => [e, "program"]),
  ],
);
const systemFiles = new Set([
  ".ds_store",
  "thumbs.db",
  "desktop.ini",
  ".localized",
]);

export function extension(name: string) {
  const dot = name.lastIndexOf(".");
  return dot > 0 ? name.slice(dot).toLowerCase() : "";
}

/** Famille d’un fichier, ou la raison de son refus. */
export function classifyFile(
  file: File,
):
  | { family: FileFamily }
  | { reason: (typeof ignoredReasons)[keyof typeof ignoredReasons] } {
  const name = file.name;
  const lower = name.toLowerCase();
  if (
    systemFiles.has(lower) ||
    name.startsWith("._") ||
    name.startsWith("~$")
  ) {
    return { reason: ignoredReasons.system };
  }
  if (!file.size) return { reason: ignoredReasons.empty };
  const suffix = extension(name);
  if (ignored[suffix]) return { reason: ignoredReasons[ignored[suffix]] };
  for (const [family, suffixes] of Object.entries(families)) {
    if (suffixes.includes(suffix)) return { family: family as FileFamily };
  }
  return { family: "text" };
}

/** Fichier accompagné de son chemin relatif dans le dossier choisi (« Affaire/Auditions/pv.pdf »). */
export interface FolderFile {
  file: File;
  path: string;
}

/** Fichiers d’un dossier déposé par glisser-déposer, sous-dossiers compris. */
export async function filesFromDrop(
  items: DataTransferItemList,
): Promise<FolderFile[]> {
  const entries = Array.from(items)
    .map((item) => item.webkitGetAsEntry?.())
    .filter((entry): entry is FileSystemEntry => !!entry);
  const files: FolderFile[] = [];
  async function walk(entry: FileSystemEntry, prefix: string): Promise<void> {
    const path = prefix ? `${prefix}/${entry.name}` : entry.name;
    if (entry.isFile) {
      const file = await new Promise<File>((resolve, reject) =>
        (entry as FileSystemFileEntry).file(resolve, reject),
      );
      files.push({ file, path });
      return;
    }
    const reader = (entry as FileSystemDirectoryEntry).createReader();
    // readEntries rend les entrées par lots : relire jusqu’à un lot vide.
    for (;;) {
      const batch = await new Promise<FileSystemEntry[]>((resolve, reject) =>
        reader.readEntries(resolve, reject),
      );
      if (!batch.length) break;
      for (const child of batch) await walk(child, path);
    }
  }
  for (const entry of entries) await walk(entry, "");
  return files;
}

/** Fichiers d’un champ « choisir un dossier » (webkitdirectory). */
export function filesFromInput(list: FileList): FolderFile[] {
  return Array.from(list).map((file) => ({
    file,
    path: file.webkitRelativePath || file.name,
  }));
}

/** Sous-dossier d’un fichier, sans son nom ni, si demandé, le dossier racine choisi. */
export function folderOf(path: string, keepRoot: boolean) {
  const parts = path.split("/").slice(0, -1);
  return (keepRoot ? parts : parts.slice(1)).join("/");
}
