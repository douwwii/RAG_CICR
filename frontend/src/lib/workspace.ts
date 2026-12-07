import type {
  EntityKind,
  EntityRole,
  NameDetailCategory,
  WorkspaceOrigin,
  WorkspaceStatus,
} from "../types";

/** Libellés français (clés de traduction) des valeurs de l’espace de travail. */
export const statuses: WorkspaceStatus[] = [
  "to_check",
  "confirmed",
  "contradicted",
  "dismissed",
];
export const statusLabel: Record<WorkspaceStatus, string> = {
  to_check: "À vérifier",
  confirmed: "Confirmé",
  contradicted: "Contredit",
  dismissed: "Écarté",
};
export const originLabel: Record<WorkspaceOrigin, string> = {
  search: "Recherche",
  analysis: "Analyse documentaire",
  chronology: "Chronologie",
  reader: "Lecture d’une pièce",
  summary: "Vue d’ensemble",
  profile: "Profil d’un protagoniste",
};
export const roles: EntityRole[] = [
  "",
  "victim",
  "missing",
  "witness",
  "suspect",
  "authority",
  "other",
];
export const roleLabel: Record<EntityRole, string> = {
  "": "Rôle non précisé",
  victim: "Victime",
  missing: "Personne disparue",
  witness: "Témoin",
  suspect: "Mis en cause",
  authority: "Autorité",
  other: "Autre rôle",
};
export const detailCategories: NameDetailCategory[] = [
  "identity",
  "role",
  "contact",
  "link",
  "other",
];
export const detailCategoryLabel: Record<NameDetailCategory, string> = {
  identity: "Identité",
  role: "Fonction ou rôle",
  contact: "Coordonnées et identifiants",
  link: "Liens",
  other: "Autres éléments",
};
export const kinds: EntityKind[] = ["person", "place", "organization", "other"];
export const kindLabel: Record<EntityKind, string> = {
  person: "Personne",
  place: "Lieu",
  organization: "Organisation",
  other: "Autre",
};
export const kindGroupLabel: Record<EntityKind, string> = {
  person: "Personnes",
  place: "Lieux",
  organization: "Organisations",
  other: "Autres",
};
