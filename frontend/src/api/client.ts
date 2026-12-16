import type {
  AnalysisEvent,
  AnalysisInput,
  AnalysisResume,
  SurveySummary,
  SurveySummaryFinding,
  OCRState,
  Overview,
  GeneralAnswer,
  SearchResponse,
  SearchKind,
  Dossier,
  DocumentLanguage,
  Job,
  Source,
  UploadResult,
  ImportReport,
  Ingestion,
  PiecePage,
  SourceDocument,
  EntityKind,
  EntityProfile,
  EntityRole,
  IgnoredName,
  NameKind,
  NameProfile,
  NamesOverview,
  Occurrences,
  Workspace,
  WorkspaceEntity,
  WorkspaceItem,
  WorkspaceNote,
  WorkspacePin,
  WorkspaceRelation,
  WorkspaceStatus,
  WorkspaceEvent,
  WorkspaceEventValues,
  HistoryEntry,
  HistoryKind,
  HistoryDetails,
  ServicesHealth,
} from "../types";
import type { Language } from "../i18n";
import type { Chronology } from "../types";
async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch("/api" + path, init);
  } catch {
    throw new Error(
      "Le serveur local est inaccessible. Vérifiez que le backend est démarré.",
    );
  }
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    throw new Error(
      typeof error?.detail === "string" ? error.detail : "La requête a échoué.",
    );
  }
  return response.json() as Promise<T>;
}
const scope = (id: string) => `/dossiers/${encodeURIComponent(id)}`;
const sendJson = (method: string, data: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(data),
});
const workspaceScope = (id: string) => scope(id) + "/workspace";
export const api = {
  summarizeSurvey: (
    question: string,
    language: DocumentLanguage,
    findings: SurveySummaryFinding[],
    signal: AbortSignal,
  ) =>
    request<SurveySummary>("/document-analysis/summary", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, language, findings }),
      signal,
    }),
  async analyzeDocument(
    input: AnalysisInput,
    question: string,
    language: DocumentLanguage,
    signal: AbortSignal,
    onEvent: (event: AnalysisEvent) => void,
    options: { resume?: AnalysisResume } = {},
  ) {
    const body = new FormData();
    body.set("question", question);
    body.set("language", language);
    if (options.resume) body.set("resume", JSON.stringify(options.resume));
    if ("file" in input) {
      body.set("file", input.file);
    } else {
      body.set("dossier_id", input.dossier);
      body.set("document_id", input.document);
    }
    const response = await fetch("/api/document-analysis", {
      method: "POST",
      body,
      signal,
    });
    if (!response.ok || !response.body) {
      const error = await response.json().catch(() => null);
      throw new Error(
        typeof error?.detail === "string"
          ? error.detail
          : "La requête a échoué.",
      );
    }
    const reader = response.body
      .pipeThrough(new TextDecoderStream())
      .getReader();
    let buffer = "";
    let ended = false;
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += value;
        const lines = buffer.split("\n");
        buffer = lines.pop() ?? "";
        for (const line of lines) {
          const event = JSON.parse(line) as AnalysisEvent;
          if (event.event === "end") ended = true;
          onEvent(event);
        }
      }
      if (!ended) throw new Error("La connexion a été interrompue.");
    } finally {
      await reader.cancel().catch(() => {});
      reader.releaseLock();
    }
  },
  generalSource: (id: string, reference: string) =>
    request<Overview["sources"][string]>(
      scope(id) + "/overview/sources/" + encodeURIComponent(reference),
    ),
  overview: (id: string, prepare = false) =>
    request<Overview>(scope(id) + "/overview", {
      method: prepare ? "POST" : "GET",
    }),
  chronology: (id: string, prepare = false) =>
    request<Chronology>(scope(id) + "/chronology", {
      method: prepare ? "POST" : "GET",
    }),
  generalQuestion: (id: string, question: string, language: DocumentLanguage) =>
    request<GeneralAnswer>(scope(id) + "/general/questions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, language }),
    }),
  ocr: (id: string, document: string) =>
    request<OCRState>(
      scope(id) + `/documents/${encodeURIComponent(document)}/ocr`,
    ),
  editOCR: (
    id: string,
    document: string,
    data: {
      pages?: string[];
      image_descriptions?: string[];
      publish?: boolean;
      retry?: boolean;
      retry_page?: number;
      destination?: string;
    },
  ) =>
    request<{ ok: boolean; dossier_id: string }>(
      scope(id) + `/documents/${encodeURIComponent(document)}/ocr`,
      {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(data),
      },
    ),
  uploadOCR: (id: string, file: File) => {
    const body = new FormData();
    body.append("file", file);
    return request<{ job: Job }>(scope(id) + "/ocr-imports", {
      method: "POST",
      body,
    });
  },
  deleteItem: (id: string, document?: string) =>
    request(
      scope(id) +
        (document ? `/documents/${encodeURIComponent(document)}` : "") +
        "?confirmed=true",
      { method: "DELETE" },
    ),
  retryDocument: (id: string, document: string) =>
    request(scope(id) + `/documents/${encodeURIComponent(document)}/retry`, {
      method: "POST",
    }),
  createDossier: (title: string, document_language: DocumentLanguage | null) =>
    request<Dossier>("/dossiers", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title, document_language }),
    }),
  updateDossier: (
    id: string,
    data: {
      title?: string;
      archived?: boolean;
      document_language?: DocumentLanguage | null;
    },
  ) =>
    request(scope(id), {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    }),
  moveDocument: (id: string, document: string, destination: string) =>
    request(scope(id) + `/documents/${encodeURIComponent(document)}/move`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ destination }),
    }),
  dossiers: () => request<Dossier[]>("/dossiers"),
  documents: (id: string) =>
    request<SourceDocument[]>(scope(id) + "/documents"),
  search: (
    id: string,
    question: string,
    signal: AbortSignal,
    document_ids: string[] | null,
    candidate_k: number,
    top_k: number,
    diversify: boolean,
    analysis = true,
    exact: {
      mode?: SearchKind;
      offset?: number;
      prefix?: boolean;
      folder?: string;
    } = {},
  ) =>
    request<SearchResponse>(scope(id) + "/search", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      // « analysis » n’est envoyé que pour la recherche rapide : un serveur plus ancien reste compatible.
      // De même, mode, offset et prefix ne sont envoyés que hors de la recherche par le sens.
      body: JSON.stringify({
        question,
        top_k,
        candidate_k,
        document_ids,
        diversify,
        ...(analysis ? {} : { analysis: false }),
        ...(exact.mode && exact.mode !== "semantic"
          ? { mode: exact.mode }
          : {}),
        ...(exact.offset ? { offset: exact.offset } : {}),
        ...(exact.prefix ? { prefix: true } : {}),
        ...(exact.folder ? { folder: exact.folder } : {}),
      }),
      signal,
    }),
  translateExcerpt: (
    id: string,
    text: string,
    language: Language,
    signal: AbortSignal,
  ) =>
    request<{ translation: string }>(
      (id ? scope(id) : "") + "/excerpt-translation",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, language }),
        signal,
      },
    ),
  upload: (id: string, file: File, original?: File, folder = "") => {
    const body = new FormData();
    body.append("file", file);
    if (original) body.append("original_pdf", original);
    if (folder) body.append("folder", folder);
    return request<UploadResult>(scope(id) + "/imports", {
      method: "POST",
      body,
    });
  },
  stopOCR: (job: string) =>
    request<Job>(`/jobs/${encodeURIComponent(job)}/stop`, { method: "POST" }),
  resumeOCR: (job: string) =>
    request<Job>(`/jobs/${encodeURIComponent(job)}/resume`, { method: "POST" }),
  indexPartial: (job: string) =>
    request<Job>(`/jobs/${encodeURIComponent(job)}/index-partial`, {
      method: "POST",
    }),
  folders: (id: string) =>
    request<{ folders: string[] }>(scope(id) + "/folders"),
  createFolder: (id: string, path: string) =>
    request<{ folders: string[] }>(
      scope(id) + "/folders",
      sendJson("POST", { path }),
    ),
  renameFolder: (id: string, path: string, new_path: string) =>
    request<{ folders: string[] }>(
      scope(id) + "/folders",
      sendJson("PATCH", { path, new_path }),
    ),
  deleteFolder: (id: string, path: string) =>
    request<{ folders: string[] }>(
      scope(id) + "/folders?path=" + encodeURIComponent(path),
      { method: "DELETE" },
    ),
  setDocumentFolder: (id: string, document: string, folder: string) =>
    request(
      scope(id) + `/documents/${encodeURIComponent(document)}/folder`,
      sendJson("POST", { folder }),
    ),
  pages: (id: string, document: string) =>
    request<PiecePage[]>(
      scope(id) + `/documents/${encodeURIComponent(document)}/pages`,
    ),
  editPage: (
    id: string,
    document: string,
    page: number,
    body: {
      transcription?: string;
      image_description?: string;
      reviewed?: boolean;
    },
  ) =>
    request<PiecePage>(
      scope(id) +
        `/documents/${encodeURIComponent(document)}/ocr/pages/${page}`,
      sendJson("PUT", body),
    ),
  publishDrafts: (id: string, document: string) =>
    request<Job>(
      scope(id) + `/documents/${encodeURIComponent(document)}/ocr/publish`,
      { method: "POST" },
    ),
  retryPage: (id: string, document: string, page: number) =>
    request<{ ok: boolean }>(
      scope(id) +
        `/documents/${encodeURIComponent(document)}/ocr/pages/${page}/retry`,
      { method: "POST" },
    ),
  ingestion: (id: string) => request<Ingestion>(scope(id) + "/ingestion"),
  importReports: (id: string) =>
    request<ImportReport[]>(scope(id) + "/import-reports"),
  saveImportReport: (
    id: string,
    report: Pick<ImportReport, "root" | "ignored" | "duplicates">,
  ) =>
    request<ImportReport>(
      scope(id) + "/import-reports",
      sendJson("POST", report),
    ),
  sourceFile: (id: string, document: string) =>
    "/api" +
    scope(id) +
    `/documents/${encodeURIComponent(document)}/source-file`,
  audio: (id: string, document: string) =>
    "/api" + scope(id) + `/documents/${encodeURIComponent(document)}/audio`,
  audioText: (id: string, document: string) =>
    "/api" +
    scope(id) +
    `/documents/${encodeURIComponent(document)}/audio/transcript.txt`,
  publishAudio: (
    id: string,
    document: string,
    body: {
      revision: string;
      edits: Record<number, string>;
      reviewed: boolean;
    },
  ) =>
    request<Job>(
      scope(id) + `/documents/${encodeURIComponent(document)}/audio/publish`,
      sendJson("POST", body),
    ),
  source: (
    id: string,
    document: string,
    signal: AbortSignal,
    originalPdf = false,
  ) =>
    request<Source>(
      scope(id) +
        `/documents/${encodeURIComponent(document)}/source` +
        (originalPdf ? "?original_pdf=true" : ""),
      { signal },
    ),
  file: (id: string, document: string, page?: number) =>
    "/api" +
    scope(id) +
    `/documents/${encodeURIComponent(document)}/file` +
    (page === undefined ? "" : `#page=${page}`),
  workspace: (id: string) => request<Workspace>(workspaceScope(id)),
  workspaceExport: (id: string) => "/api" + workspaceScope(id) + "/export",
  workspaceReport: (id: string) => "/api" + workspaceScope(id) + "/report",
  workspaceBackup: (id: string) => "/api" + workspaceScope(id) + "/backup",
  services: (signal?: AbortSignal) =>
    request<ServicesHealth>("/health/services", { signal }),
  addHistory: (
    id: string,
    data: {
      kind: HistoryKind;
      question: string;
      details: HistoryDetails;
      result_count: number;
    },
  ) =>
    request<HistoryEntry>(
      workspaceScope(id) + "/history",
      sendJson("POST", data),
    ),
  deleteHistory: (id: string, entry: string) =>
    request(workspaceScope(id) + `/history/${encodeURIComponent(entry)}`, {
      method: "DELETE",
    }),
  clearHistory: (id: string) =>
    request(workspaceScope(id) + "/history", { method: "DELETE" }),
  createEvent: (id: string, data: WorkspaceEventValues) =>
    request<WorkspaceEvent>(
      workspaceScope(id) + "/events",
      sendJson("POST", data),
    ),
  updateEvent: (
    id: string,
    event: string,
    data: Partial<WorkspaceEventValues>,
  ) =>
    request<WorkspaceEvent>(
      workspaceScope(id) + `/events/${encodeURIComponent(event)}`,
      sendJson("PATCH", data),
    ),
  deleteEvent: (id: string, event: string) =>
    request(workspaceScope(id) + `/events/${encodeURIComponent(event)}`, {
      method: "DELETE",
    }),
  pinItem: (id: string, data: WorkspacePin) =>
    request<WorkspaceItem>(
      workspaceScope(id) + "/items",
      sendJson("POST", data),
    ),
  updateItem: (
    id: string,
    item: string,
    data: { status?: WorkspaceStatus; comment?: string },
  ) =>
    request<WorkspaceItem>(
      workspaceScope(id) + `/items/${encodeURIComponent(item)}`,
      sendJson("PATCH", data),
    ),
  deleteWorkspaceItem: (id: string, item: string) =>
    request(workspaceScope(id) + `/items/${encodeURIComponent(item)}`, {
      method: "DELETE",
    }),
  createNote: (
    id: string,
    data: { title: string; body: string; item_ids: string[] },
  ) =>
    request<WorkspaceNote>(
      workspaceScope(id) + "/notes",
      sendJson("POST", data),
    ),
  updateNote: (
    id: string,
    note: string,
    data: { title?: string; body?: string; item_ids?: string[] },
  ) =>
    request<WorkspaceNote>(
      workspaceScope(id) + `/notes/${encodeURIComponent(note)}`,
      sendJson("PATCH", data),
    ),
  deleteNote: (id: string, note: string) =>
    request(workspaceScope(id) + `/notes/${encodeURIComponent(note)}`, {
      method: "DELETE",
    }),
  createEntity: (
    id: string,
    data: {
      kind: EntityKind;
      name: string;
      description: string;
      aliases: string[];
      role?: EntityRole;
      item_ids?: string[];
    },
  ) =>
    request<WorkspaceEntity>(
      workspaceScope(id) + "/entities",
      sendJson("POST", data),
    ),
  updateEntity: (
    id: string,
    entity: string,
    data: {
      name?: string;
      description?: string;
      aliases?: string[];
      role?: EntityRole;
      item_ids?: string[];
    },
  ) =>
    request<WorkspaceEntity>(
      workspaceScope(id) + `/entities/${encodeURIComponent(entity)}`,
      sendJson("PATCH", data),
    ),
  mergeEntity: (id: string, entity: string, source: string) =>
    request<WorkspaceEntity>(
      workspaceScope(id) + `/entities/${encodeURIComponent(entity)}/merge`,
      sendJson("POST", { source_id: source }),
    ),
  entityProfile: (id: string, entity: string) =>
    request<EntityProfile>(
      workspaceScope(id) + `/entities/${encodeURIComponent(entity)}/profile`,
    ),
  ignoreName: (
    id: string,
    data: { name_id: string; kind: NameKind; name: string },
  ) =>
    request<IgnoredName>(
      workspaceScope(id) + "/ignored-names",
      sendJson("POST", data),
    ),
  restoreName: (id: string, name: string) =>
    request(workspaceScope(id) + `/ignored-names/${encodeURIComponent(name)}`, {
      method: "DELETE",
    }),
  names: (id: string, prepare = false) =>
    request<NamesOverview>(scope(id) + "/names", {
      method: prepare ? "POST" : "GET",
    }),
  nameProfile: (id: string, name: string) =>
    request<NameProfile>(scope(id) + `/names/${encodeURIComponent(name)}`),
  occurrences: (id: string, forms: string[]) =>
    request<Occurrences>(
      scope(id) + "/names/occurrences",
      sendJson("POST", { forms }),
    ),
  deleteEntity: (id: string, entity: string) =>
    request(workspaceScope(id) + `/entities/${encodeURIComponent(entity)}`, {
      method: "DELETE",
    }),
  createRelation: (
    id: string,
    data: {
      source_entity: string;
      target_entity: string;
      label: string;
      status: WorkspaceStatus;
      comment: string;
      item_ids: string[];
    },
  ) =>
    request<WorkspaceRelation>(
      workspaceScope(id) + "/relations",
      sendJson("POST", data),
    ),
  updateRelation: (
    id: string,
    relation: string,
    data: {
      label?: string;
      status?: WorkspaceStatus;
      comment?: string;
      item_ids?: string[];
    },
  ) =>
    request<WorkspaceRelation>(
      workspaceScope(id) + `/relations/${encodeURIComponent(relation)}`,
      sendJson("PATCH", data),
    ),
  deleteRelation: (id: string, relation: string) =>
    request(workspaceScope(id) + `/relations/${encodeURIComponent(relation)}`, {
      method: "DELETE",
    }),
};
