export type DocumentLanguage = "fr" | "en" | "es" | "ar";
export interface Dossier {
  document_language?: DocumentLanguage | null;
  archived?: boolean;
  dossier_id: string;
  title: string;
  person_ids: string[];
}
export type Status =
  | "queued"
  | "running"
  | "done"
  | "error"
  | "not_indexed"
  | "review"
  | "stopped";
export interface Job {
  job_id: string;
  document_id: string;
  dossier_id: string;
  filename: string;
  status: Status;
  stage: string;
  error: string | null;
  warning: string | null;
  page_count: number | null;
  passage_count: number | null;
  /** Import en cours derrière lequel cet import en attente patiente (file unique). */
  blocked_by?: { filename: string; stage: string };
}
export interface SourceDocument {
  document_id: string;
  dossier_id: string;
  name: string;
  kind: string;
  status: Status;
  job: Job | null;
  has_pdf: boolean;
  ocr?: boolean;
  audio?: boolean;
  audio_unreviewed?: boolean;
  audio_revision?: string | null;
  /** Sous-dossier dans le dossier d’enquête (« Auditions/2024 »), vide à la racine. */
  folder?: string;
  /** Pièce convertie (bureautique, image, audio) dont l’original est téléchargeable. */
  has_source_file?: boolean;
  /** Courriel dont cette pièce est une pièce jointe. */
  parent_document_id?: string | null;
  /** Date d’import (UTC, ISO 8601). */
  created_at?: string | null;
  /** Pages OCR transcrites et pas encore relues. */
  unreviewed_pages?: number;
}
/** Page physique d’une pièce PDF, avec son texte publié et l’éventuel brouillon de correction OCR. */
export type PieceOrigin = "digital" | "ocr";
export interface PiecePage {
  page: number;
  origin: PieceOrigin;
  text: string;
  /** null pour une page numérique. */
  reviewed: boolean | null;
  /** Page OCR : transcription publiée seule (le texte indexé peut y ajouter la description d’image). */
  transcription?: string;
  observations?: string;
  image_description?: string;
  draft?: { transcription: string; image_description: string };
  retrying?: boolean;
  error?: string;
}
/** État de l’ingestion d’un dossier, calculé par le serveur. */
export interface Ingestion {
  ready: number;
  waiting_index: number;
  waiting_ocr: number;
  waiting_audio: number;
  audio_running: { document_id: string; name: string; stage: string } | null;
  attention: number;
  ocr: {
    document_id: string;
    name: string;
    page: number;
    pages: number;
  } | null;
  ocr_pages_left: number;
  eta_seconds: number | null;
}
/** Bilan d’un import de dossier : fichiers ignorés et doublons. */
export interface ImportReport {
  report_id: number;
  created_at: string;
  root: string;
  ignored: { path: string; reason: string }[];
  duplicates: { path: string; document_id: string }[];
}
/** Résultat de l’envoi d’un fichier ; un courriel liste aussi ses pièces jointes. */
export interface UploadResult {
  job: Job;
  duplicate: boolean;
  attachments?: {
    name: string;
    job?: Job;
    duplicate?: boolean;
    error?: string;
  }[];
}
export interface Hit {
  passage_id: string;
  document_id: string;
  dossier_id: string;
  title: string;
  text: string;
  /** Similarité cosinus ; null pour un passage trouvé par le seul mot exact. */
  score: number | null;
  relevance?: "direct" | "partial" | "context" | "unrelated";
  relevance_reason?: string;
  evidence_quote?: string;
  page_start: number | null;
  page_end: number | null;
  name: string;
  kind: string;
  has_original_pdf?: boolean;
  content_kind?: "image_description";
  /** Passage issu d’un OCR qui n’a pas encore été relu. */
  ocr_unreviewed?: boolean;
  audio_unreviewed?: boolean;
  audio_ms?: number;
  /** Modes exacts : positions du passage et des occurrences dans le texte source (fin exclue). */
  start?: number;
  end?: number;
  matches?: [number, number][];
  /** Mot exact : page de la première occurrence. */
  page?: number | null;
  channels?: ("semantic" | "exact")[];
}
export type SearchKind = "semantic" | "exact" | "semantic_exact";
/** Bilan du mode « Mot exact » : totaux complets, quelle que soit la page affichée. */
export interface ExactSummary {
  term: string;
  normalized: string;
  prefix: boolean;
  total: number;
  passage_total: number;
  offset: number;
  limit: number;
  next_offset: number | null;
  documents: {
    document_id: string;
    name: string;
    count: number;
    passages: number;
  }[];
  duration_seconds: number;
}
/** Bilan du mode « Sens + mot exact ». */
export interface FusionSummary {
  query: string;
  required: string[];
  terms: { term: string; passages: number; weight: number }[];
  semantic_count: number;
  exact_count: number;
  fusion: {
    method: "weighted_scores";
    semantic_weight: number;
    lexical: "bm25";
    k1: number;
    b: number;
    depth: number;
  };
}
export type AnalysisInput =
  | { dossier: string; document: string }
  | { file: File };

export interface AnalysisFinding {
  finding_id?: number;
  description: string;
  text: string;
  start: number;
  end: number;
  page: number | null;
  page_end: number | null;
  content_kind: "image_description" | null;
  /** « direct » : répond à toutes les conditions de la question ; « related » : élément connexe. */
  relevance?: "direct" | "related";
  /** Section qui a produit le constat (ajoutée par le client, renvoyée lors d’une reprise). */
  section?: number;
}

/** Reprise d’un relevé : sections déjà lues et constats déjà affichés. */
export interface AnalysisResume {
  revision: string;
  sections: number[];
  findings: Pick<
    AnalysisFinding,
    "finding_id" | "section" | "start" | "end" | "description" | "relevance"
  >[];
}

/** Constat transmis à la synthèse de fin de relevé, numéroté globalement dans l’ordre d’affichage. */
export interface SurveySummaryFinding {
  ref: number;
  document: string;
  relevance: "direct" | "related";
  description: string;
  quote: string;
}
/** Synthèse rédigée : phrases et renvois [n], constats réellement transmis (`used`) sur `total`. */
export interface SurveySummary {
  sentences: { text: string; refs: number[] }[];
  total: number;
  /** Nombre d’appels successifs : chaque lot de constats complète la synthèse précédente. */
  steps: number;
}

export type AnalysisEvent =
  | {
      event: "start";
      total: number;
      local_source: (Pick<Source, "kind"> & { text: string | null }) | null;
      has_original_pdf: boolean;
      document_sections?: number;
      skipped_sections?: number;
      revision?: string;
    }
  | {
      event: "section";
      findings: AnalysisFinding[] | null;
      rejected_citations?: number;
      section?: number;
    }
  /** Relecture finale : constats directs déjà relus et identifiants passés parmi les éléments connexes. */
  | { event: "review"; total: number; checked: number; related: number[] }
  | { event: "end" };

export interface Selection {
  audio_ms?: number;
  start?: number;
  end?: number;
  local?: { source: Source; pdf?: File };
  dossier_id?: string;
  document_id: string;
  name: string;
  page: number;
  has_original_pdf?: boolean;
  text?: string;
  content_kind?: "image_description";
}
export interface Source {
  kind: "pdf" | "text";
  name: string;
  text?: string;
  audio?: AudioTranscript;
}

export interface AudioCue {
  index: number;
  start: number;
  end: number;
  start_ms: number;
  end_ms: number;
  text: string;
}

export interface AudioTranscript {
  model: string;
  reviewed: boolean;
  revision: string;
  cues: AudioCue[];
}

export interface SearchResponse {
  retrieval: {
    diversify: boolean;
    mode: SearchKind;
    document_ids: string[] | null;
  };
  results: Hit[];
  exact?: ExactSummary | FusionSummary;
  assessment: {
    coverage: "direct" | "partial" | "context" | "none" | "contradictory";
    summary: { text: string; passage_ids: string[] }[];
  } | null;
  reranking: {
    status: "applied" | "fallback" | "empty" | "skipped";
    candidate_count: number;
    calls: number;
    duration_seconds: number;
    warning: string | null;
  };
}

export interface OCRState {
  pages: {
    page: number;
    transcription: string;
    observations: string;
    image_description?: string;
    raw: string;
  }[];
  page_count?: number;
  model?: string;
}

export interface SummaryClaim {
  text: string;
  source_ids: string[];
}
export interface SummaryNode {
  key: string;
  title: string;
  level: string;
  claims: SummaryClaim[];
  limits: string;
  children: SummaryNode[];
  themes?: SummaryNode[];
  document_id?: string;
  document_ids?: string[];
}
export interface Overview {
  generated_at: string | null;
  revision: string;
  status: string;
  error: "qwen_unreachable" | null;
  tree: SummaryNode | null;
  included: number;
  excluded: string[];
  sources: Record<string, Omit<Selection, "page"> & { page: number | null }>;
}
/** Portée d'une réponse générale, comptée par le serveur et non par le modèle. */
export interface GeneralAnswerScope {
  passages: number;
  documents: number;
  dossier_documents: number;
  synthesis: boolean;
  rejected: number;
}
export interface GeneralAnswer {
  claims: SummaryClaim[];
  limits: string;
  revision: string;
  sources: Overview["sources"];
  scope: GeneralAnswerScope;
}

export interface ChronologyMention {
  mention_id: string;
  document_id: string;
  name: string;
  quote: string;
  start: number;
  end: number;
  page: number | null;
  content_kind: "image_description" | null;
  has_original_pdf: boolean;
  date_text: string;
  date_start: string | null;
  date_end: string | null;
  precision: "day" | "month" | "year" | "unknown";
  derivation: "explicit" | "inferred";
  inference_note: string;
  date_role: "event" | "document" | "other";
  label: string;
  persons: string[];
  places: string[];
  speaker: string;
  modality: "stated" | "reported" | "uncertain" | "negated";
}
export interface Chronology {
  revision: string;
  status: "ready" | "missing" | "preparing" | "error";
  error: "qwen_unreachable" | null;
  generated_at: string | null;
  progress: { done: number; total: number } | null;
  coverage: { units: number; errors: number; rejected: number } | null;
  included: number;
  excluded: string[];
  mentions: ChronologyMention[];
  /** Durées et heures isolées, sans date relevée, non restituées. */
  ignored?: number;
}

export type WorkspaceStatus =
  | "to_check"
  | "confirmed"
  | "contradicted"
  | "dismissed";
export type WorkspaceOrigin =
  | "search"
  | "analysis"
  | "chronology"
  | "reader"
  | "summary"
  | "profile";
export type EntityRole =
  | ""
  | "victim"
  | "missing"
  | "witness"
  | "suspect"
  | "authority"
  | "other";
export type EntityKind = "person" | "place" | "organization" | "other";
export interface WorkspaceItem {
  item_id: string;
  dossier_id: string;
  document_id: string;
  document_name: string;
  text: string;
  start: number | null;
  end: number | null;
  page: number | null;
  content_kind: "image_description" | null;
  has_original_pdf: boolean;
  origin: WorkspaceOrigin;
  question: string | null;
  mention_id?: string | null;
  mention?: ChronologyMention | null;
  status: WorkspaceStatus;
  comment: string;
  source_state: "present" | "moved" | "deleted";
  created_at: string;
  updated_at: string;
}
export interface WorkspaceNote {
  note_id: string;
  dossier_id: string;
  title: string;
  body: string;
  item_ids: string[];
  created_at: string;
  updated_at: string;
}
export interface WorkspaceEntity {
  entity_id: string;
  dossier_id: string;
  kind: EntityKind;
  name: string;
  description: string;
  aliases: string[];
  role: EntityRole;
  /** Passages épinglés à l’appui de ce protagoniste. */
  item_ids: string[];
  created_at: string;
  updated_at: string;
}
/** Nom relevé que l’enquêteur a choisi de ne plus voir dans la liste. */
export interface IgnoredName {
  dossier_id: string;
  name_id: string;
  kind: NameKind;
  name: string;
  created_at: string;
}

/* Relevé des noms : donnée dérivée des pièces, jamais écrite dans le carnet. */
export type NameKind = "person" | "organization" | "place";
export type NamesStatus = "missing" | "preparing" | "ready" | "error";
export interface NameVariant {
  text: string;
  count: number;
  /** Écriture aussi portée par un autre nom du même type : jamais attribuée d’office. */
  ambiguous: boolean;
}
export interface NameSummary {
  name_id: string;
  kind: NameKind;
  name: string;
  variants: NameVariant[];
  /** Nom le plus relevé parmi les écritures voisines de celle-ci ; lui-même s’il n’en a pas. */
  group: string;
  unit_count: number;
  document_count: number;
  detail_count: number;
  /** Protagoniste du carnet qui porte cette écriture, le cas échéant. */
  entity_id: string | null;
  ignored: boolean;
  /** Pièces où le nom est relevé. */
  document_ids: string[];
}
export interface NamesOverview {
  revision: string;
  status: NamesStatus;
  error: string | null;
  generated_at: string | null;
  progress: { done: number; total: number } | null;
  coverage: { units: number; errors: number; rejected: number } | null;
  included: number;
  excluded: string[];
  names: NameSummary[];
  suggestions: {
    name_ids: string[];
    reason: "close" | "variant" | "partial";
  }[];
}
export type NameDetailCategory =
  | "identity"
  | "role"
  | "contact"
  | "link"
  | "other";
export interface NameDetail {
  detail_id: string;
  category: NameDetailCategory;
  label: string;
  quote: string;
  start: number;
  end: number;
  document_id: string;
  document_name: string;
  content_kind: "image_description" | null;
  page: number | null;
  has_original_pdf: boolean;
}
/** Renvoi vers un autre nom relevé : voisin de passage ou rapprochement proposé. */
export interface NameLink {
  name_id: string;
  name: string;
  kind: NameKind;
  entity_id: string | null;
  count?: number;
  reason?: "close" | "variant" | "partial";
}
export interface NameAutomatic {
  details: NameDetail[];
  documents: { document_id: string; name: string; units: number }[];
  cooccurring: NameLink[];
  suggestions: NameLink[];
  chronology: ChronologyMention[];
}
export type NameProfile = NameSummary & NameAutomatic;
export interface EntityProfile {
  entity: WorkspaceEntity;
  forms: string[];
  automatic: NameAutomatic & {
    status: NamesStatus | "unavailable";
    names: NameSummary[];
  };
}
export interface OccurrenceExcerpt {
  text: string;
  start: number;
  end: number;
  match_start: number;
  match_end: number;
  /** Toutes les occurrences visibles dans l’extrait, en positions absolues. */
  matches: [number, number][];
  content_kind: "image_description" | null;
  page: number | null;
  has_original_pdf: boolean;
}
export interface Occurrences {
  total: number;
  documents: {
    document_id: string;
    name: string;
    count: number;
    /** Occurrences visibles dans les extraits fournis. */
    shown: number;
    excerpts: OccurrenceExcerpt[];
  }[];
}
export interface WorkspaceRelation {
  relation_id: string;
  dossier_id: string;
  source_entity: string;
  target_entity: string;
  label: string;
  status: WorkspaceStatus;
  comment: string;
  item_ids: string[];
  created_at: string;
  updated_at: string;
}
export interface WorkspaceEvent {
  event_id: string;
  dossier_id: string;
  title: string;
  date_start: string | null;
  date_end: string | null;
  comment: string;
  status: WorkspaceStatus;
  entity_ids: string[];
  item_ids: string[];
  created_at: string;
  updated_at: string;
}
export interface Workspace {
  items: WorkspaceItem[];
  notes: WorkspaceNote[];
  entities: WorkspaceEntity[];
  relations: WorkspaceRelation[];
  events: WorkspaceEvent[];
  history?: HistoryEntry[];
  ignored_names?: IgnoredName[];
}
export type HistoryKind = "search" | "analysis" | "general";
/** Trace automatique d’une recherche, d’une analyse ou d’une question générale. */
export interface HistoryEntry {
  entry_id: string;
  dossier_id: string;
  kind: HistoryKind;
  question: string;
  details: HistoryDetails;
  result_count: number;
  created_at: string;
}
/** Passage conservé dans le journal, tel qu’il a été proposé à ce moment-là. */
export interface HistoryPassage {
  document_id: string;
  name: string;
  text: string;
  title?: string;
  page: number | null;
  page_end?: number | null;
  start?: number;
  end?: number;
  relevance?: Hit["relevance"];
  description?: string;
  content_kind?: "image_description" | null;
  has_original_pdf?: boolean;
}
export interface HistoryDetails {
  quick?: boolean;
  search_mode?: SearchKind;
  occurrences?: number;
  coverage?: NonNullable<SearchResponse["assessment"]>["coverage"] | null;
  document_names?: string[];
  passages?: HistoryPassage[];
  claims?: { text: string; sources: HistoryPassage[] }[];
  limits?: string;
}
export interface WorkspaceEventValues {
  title: string;
  date_start: string | null;
  date_end: string | null;
  comment: string;
  status: WorkspaceStatus;
  entity_ids: string[];
  item_ids: string[];
}
export type ServiceState = "ok" | "unreachable" | "unknown";
export interface ServicesHealth {
  analysis: { status: ServiceState; model?: string | null };
  transcription: { status: ServiceState; model?: string | null };
}
export interface WorkspacePin {
  document_id: string;
  document_name: string;
  text: string;
  origin: WorkspaceOrigin;
  start?: number;
  end?: number;
  page?: number | null;
  content_kind?: "image_description";
  has_original_pdf?: boolean;
  question?: string;
  mention_id?: string;
  mention?: ChronologyMention;
}
