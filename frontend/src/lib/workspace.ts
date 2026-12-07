import type { EntityKind, WorkspaceOrigin, WorkspaceStatus } from "../types";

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
