import { extension, type FileFamily } from "../../fileKinds";
import type { SourceDocument } from "../../types";

/** Puces de filtre de l’arborescence, cumulables (une pièce doit les satisfaire toutes). */
export type PieceChip =
  | "attention"
  | "unreviewed"
  | "audio"
  | "scans"
  | "emails"
  | "office";
export interface PieceFilter {
  text: string;
  chips: Set<PieceChip>;
}
export const emptyFilter = (): PieceFilter => ({ text: "", chips: new Set() });

export const chipLabels: Record<PieceChip, string> = {
  attention: "À régler",
  unreviewed: "OCR non relu",
  audio: "Audio",
  scans: "Scans et photos",
  emails: "Courriels",
  office: "Bureautique",
};

/** États qui demandent une action de l’enquêteur. */
export const ATTENTION_STATUSES: SourceDocument["status"][] = [
  "error",
  "stopped",
  "not_indexed",
  "review",
];

export const statusText: Record<SourceDocument["status"], string> = {
  done: "Prêt pour la recherche",
  review: "Transcription à relire",
  running: "En préparation",
  queued: "En attente",
  error: "Échec de la préparation",
  not_indexed: "Pas encore consultable",
  stopped: "OCR arrêté",
};

/** OCR en attente ou en cours : c’est lui qu’un arrêt interrompt. */
export const ocrRunning = (doc: SourceDocument) =>
  ["queued", "running"].includes(doc.status) &&
  !!doc.job?.stage.startsWith("OCR");

export const busy = (doc: SourceDocument) =>
  ["queued", "running"].includes(doc.status);

/** Famille d’une pièce d’après le nom du fichier reçu (une pièce jointe garde le sien). */
export type PieceFamily = FileFamily | "scan";
export function pieceFamily(doc: SourceDocument): PieceFamily {
  if (doc.audio) return "audio";
  const suffix = extension(doc.name.split(" › ").pop() ?? doc.name);
  if ([".eml", ".msg"].includes(suffix)) return "email";
  if ([".html", ".htm", ".xhtml"].includes(suffix)) return "html";
  if (
    [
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
    ].includes(suffix)
  )
    return "image";
  if (suffix === ".pdf") return doc.ocr ? "scan" : "pdf";
  if (doc.kind === "pdf") return "office";
  return "text";
}

export function matchesFilter(
  doc: SourceDocument,
  filter: PieceFilter,
): boolean {
  const text = filter.text.trim().toLocaleLowerCase();
  if (
    text &&
    !`${doc.folder ?? ""}/${doc.name}`.toLocaleLowerCase().includes(text)
  )
    return false;
  const family = pieceFamily(doc);
  for (const chip of filter.chips) {
    if (chip === "attention" && !ATTENTION_STATUSES.includes(doc.status))
      return false;
    if (chip === "unreviewed" && !(doc.unreviewed_pages ?? 0)) return false;
    if (chip === "audio" && !doc.audio) return false;
    if (
      chip === "scans" &&
      !(family === "scan" || family === "image" || doc.ocr)
    )
      return false;
    if (chip === "emails" && family !== "email" && !doc.parent_document_id)
      return false;
    if (chip === "office" && family !== "office") return false;
  }
  return true;
}

export const isFiltering = (filter: PieceFilter) =>
  !!filter.text.trim() || filter.chips.size > 0;

export interface FolderNode {
  path: string;
  name: string;
  folders: FolderNode[];
  documents: SourceDocument[];
}

const byName = (a: SourceDocument, b: SourceDocument) =>
  a.name.localeCompare(b.name);

/** Arborescence des sous-dossiers déclarés et de ceux qui contiennent des pièces. */
export function buildTree(
  folders: string[],
  documents: SourceDocument[],
): FolderNode {
  const root: FolderNode = { path: "", name: "", folders: [], documents: [] };
  const nodes = new Map<string, FolderNode>([["", root]]);
  const ensure = (path: string): FolderNode => {
    const existing = nodes.get(path);
    if (existing) return existing;
    const cut = path.lastIndexOf("/");
    const parent = ensure(cut < 0 ? "" : path.slice(0, cut));
    const node: FolderNode = {
      path,
      name: path.slice(cut + 1),
      folders: [],
      documents: [],
    };
    parent.folders.push(node);
    nodes.set(path, node);
    return node;
  };
  folders.forEach(ensure);
  for (const doc of documents) ensure(doc.folder ?? "").documents.push(doc);
  const sort = (node: FolderNode) => {
    node.folders.sort((a, b) => a.name.localeCompare(b.name));
    node.documents.sort(byName);
    node.folders.forEach(sort);
  };
  sort(root);
  return root;
}

export const countDocuments = (node: FolderNode): number =>
  node.documents.length +
  node.folders.reduce((sum, child) => sum + countDocuments(child), 0);

/** Ordre de lecture de l’arbre (sous-dossiers d’abord), ou de la liste filtrée : sert à la
 * sélection par plage et à la navigation pièce précédente / suivante. */
export function orderedDocuments(
  documents: SourceDocument[],
  folders: string[],
  filter: PieceFilter,
): SourceDocument[] {
  if (isFiltering(filter))
    return documents
      .filter((doc) => matchesFilter(doc, filter))
      .sort(
        (a, b) =>
          (a.folder ?? "").localeCompare(b.folder ?? "") || byName(a, b),
      );
  const out: SourceDocument[] = [];
  const walk = (node: FolderNode) => {
    node.folders.forEach(walk);
    out.push(...node.documents);
  };
  walk(buildTree(folders, documents));
  return out;
}

/** Durée lisible d’une estimation (« 2 h 05 », « 12 min », « < 1 min »). */
export function duration(seconds: number): string {
  if (seconds < 60) return "< 1 min";
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  return `${Math.floor(minutes / 60)} h ${String(minutes % 60).padStart(2, "0")}`;
}
