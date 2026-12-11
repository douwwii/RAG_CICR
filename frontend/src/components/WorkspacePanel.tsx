import {
  CalendarDays,
  ChevronDown,
  Download,
  FileJson,
  FileText,
  History,
  Lock,
  Pin,
  Printer,
  StickyNote,
  Users,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { ProfileRequest } from "../App";
import type { WorkspaceApi } from "../hooks/useWorkspace";
import { usePersistentState } from "../hooks/usePersistentState";
import { useLanguage } from "../i18n";
import { statusLabel } from "../lib/workspace";
import type {
  DocumentLanguage,
  HistoryEntry,
  Selection,
  WorkspaceStatus,
} from "../types";
import { EventsSection } from "./workspace/EventsSection";
import { ItemsSection } from "./workspace/ItemsSection";
import { JournalSection } from "./workspace/JournalSection";
import { NotesSection } from "./workspace/NotesSection";
import { PeopleSection } from "./workspace/PeopleSection";
import type { ProfileTarget } from "./workspace/ProfileView";
import { statusIcon } from "./workspace/shared";

const sections = ["items", "notes", "people", "events", "journal"] as const;
export type WorkspaceSection = (typeof sections)[number];

function ExportMenu({ dossier }: { dossier: string }) {
  const { t } = useLanguage();
  const menu = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    const close = (event: Event) => {
      if (menu.current?.open && !menu.current.contains(event.target as Node))
        menu.current.open = false;
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape" && menu.current?.open)
        menu.current.open = false;
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", escape);
    };
  }, []);
  return (
    <details className="export-menu" ref={menu}>
      <summary className="button button-outline">
        <Download size={15} aria-hidden="true" />
        {t("Exporter")}
        <ChevronDown size={14} aria-hidden="true" />
      </summary>
      <div className="export-menu-list">
        <a href={api.workspaceReport(dossier)} target="_blank" rel="noreferrer">
          <Printer size={16} aria-hidden="true" />
          <span>
            <strong>{t("Rapport imprimable")}</strong>
            <small>{t("À imprimer ou enregistrer en PDF")}</small>
          </span>
        </a>
        <a href={api.workspaceExport(dossier)} download>
          <FileText size={16} aria-hidden="true" />
          <span>
            <strong>{t("Texte Markdown")}</strong>
            <small>{t("Pour un traitement de texte ou Obsidian")}</small>
          </span>
        </a>
        <a href={api.workspaceBackup(dossier)} download>
          <FileJson size={16} aria-hidden="true" />
          <span>
            <strong>{t("Copie de sauvegarde")}</strong>
            <small>
              {t("Fichier complet du carnet, à conserver en lieu sûr")}
            </small>
          </span>
        </a>
      </div>
    </details>
  );
}

export function WorkspacePanel({
  dossier,
  documentLanguage,
  workspace,
  readOnly = false,
  focus,
  onOpen,
  onReplay,
  onSearch,
  onSearchName,
  onChronology,
  profileRequest,
  onProfileShown,
}: {
  dossier: string;
  documentLanguage?: DocumentLanguage | null;
  workspace: WorkspaceApi;
  readOnly?: boolean;
  /** Passage à mettre en évidence (après un épinglage, par exemple). */
  focus?: { item: string; nonce: number } | null;
  onOpen: (selection: Selection) => void;
  onReplay: (entry: HistoryEntry) => void;
  onSearch: () => void;
  /** Lance la recherche précise sur un nom, depuis un profil. */
  onSearchName: (name: string) => void;
  onChronology: () => void;
  /** Profil demandé depuis la vue d’ensemble ; sans cible, la section des personnes. */
  profileRequest?: ProfileRequest;
  onProfileShown?: () => void;
}) {
  const { t } = useLanguage();
  const { data } = workspace;
  const [section, setSection] = usePersistentState<WorkspaceSection>(
    "sillage-carnet-section",
    "items",
    (value) => sections.includes(value as WorkspaceSection),
  );
  const [error, setError] = useState("");
  const [statusFilter, setStatusFilter] = useState<WorkspaceStatus | "all">(
    "all",
  );
  const [highlighted, setHighlighted] = useState<string | null>(null);
  const [opening, setOpening] = useState<ProfileTarget | null>(
    profileRequest?.target ?? null,
  );
  useEffect(() => {
    if (!profileRequest) return;
    setOpening(profileRequest.target);
    setSection("people");
    onProfileShown?.();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [profileRequest?.nonce]);

  function showItem(id: string) {
    setStatusFilter("all");
    setSection("items");
    setHighlighted(id);
  }
  useEffect(() => {
    if (focus) showItem(focus.item);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focus?.nonce]);
  useEffect(() => {
    if (!highlighted || section !== "items") return;
    const frame = requestAnimationFrame(() =>
      document
        .getElementById(`item-${highlighted}`)
        ?.scrollIntoView({ block: "center", behavior: "smooth" }),
    );
    const timer = setTimeout(() => setHighlighted(null), 2600);
    return () => {
      cancelAnimationFrame(frame);
      clearTimeout(timer);
    };
  }, [highlighted, section]);

  if (!data) {
    return (
      <section className="workspace-panel" aria-label={t("Carnet")}>
        {workspace.error ? (
          <p className="error-message workspace-error" role="alert">
            {t(workspace.error)}
            <button
              type="button"
              className="button button-outline"
              onClick={() => void workspace.reload()}
            >
              {t("Réessayer")}
            </button>
          </p>
        ) : (
          <div className="workspace-loading" role="status">
            <span className="sr-only">{t("Chargement…")}</span>
            <span className="skeleton" style={{ height: 36 }} />
            <span className="skeleton" style={{ height: 120 }} />
            <span className="skeleton" style={{ height: 120 }} />
          </div>
        )}
      </section>
    );
  }

  const counts = {
    items: data.items.length,
    notes: data.notes.length,
    people: data.entities.length,
    events: data.events.length,
    journal: data.history?.length ?? 0,
  };
  const tabs: { id: WorkspaceSection; label: string; icon: typeof Pin }[] = [
    { id: "items", label: "Passages", icon: Pin },
    { id: "notes", label: "Notes", icon: StickyNote },
    { id: "people", label: "Personnes et liens", icon: Users },
    { id: "events", label: "Événements", icon: CalendarDays },
    { id: "journal", label: "Journal", icon: History },
  ];
  const byStatus = (["to_check", "confirmed", "contradicted"] as const).map(
    (status) => ({
      status,
      count: data.items.filter((item) => item.status === status).length,
    }),
  );

  return (
    <section className="workspace-panel" aria-label={t("Carnet")}>
      <div className="workspace-toolbar">
        <p className="workspace-intro">
          {t(
            "Ce que vous gardez ici vous appartient : les passages sont copiés mot pour mot, vos annotations ne sont jamais modifiées par Sillage.",
          )}
        </p>
        <ExportMenu dossier={dossier} />
      </div>
      {data.items.length > 0 && (
        <div className="workspace-summary" aria-label={t("État des passages")}>
          {byStatus.map(({ status, count }) => {
            const Icon = statusIcon[status];
            return (
              <button
                key={status}
                type="button"
                className="workspace-summary-item"
                data-status={status}
                aria-pressed={section === "items" && statusFilter === status}
                onClick={() => {
                  setSection("items");
                  setStatusFilter(statusFilter === status ? "all" : status);
                }}
              >
                <Icon size={16} aria-hidden="true" />
                <strong>{count}</strong>
                <span>{t(statusLabel[status])}</span>
              </button>
            );
          })}
        </div>
      )}
      {readOnly && (
        <p className="workspace-banner" role="status">
          <Lock size={15} aria-hidden="true" />
          {t("Dossier archivé : le carnet est en lecture seule.")}
        </p>
      )}
      {error && (
        <p className="error-message workspace-error" role="alert">
          {t(error)}
        </p>
      )}
      <nav className="subtabs" aria-label={t("Rubriques du carnet")}>
        {tabs.map(({ id, label, icon: Icon }) => (
          <button
            key={id}
            type="button"
            className="subtab"
            aria-current={section === id ? "page" : undefined}
            onClick={() => setSection(id)}
          >
            <Icon size={16} aria-hidden="true" />
            {t(label)}
            <span className="subtab-count">{counts[id]}</span>
          </button>
        ))}
      </nav>
      <div className="workspace-section">
        {section === "items" && (
          <ItemsSection
            dossier={dossier}
            documentLanguage={documentLanguage}
            workspace={workspace}
            readOnly={readOnly}
            statusFilter={statusFilter}
            setStatusFilter={setStatusFilter}
            highlighted={highlighted}
            onOpen={onOpen}
            onError={setError}
            onSearch={onSearch}
          />
        )}
        {section === "notes" && (
          <NotesSection
            workspace={workspace}
            readOnly={readOnly}
            onError={setError}
            onShowItem={showItem}
          />
        )}
        {section === "people" && (
          <PeopleSection
            dossier={dossier}
            documentLanguage={documentLanguage}
            workspace={workspace}
            readOnly={readOnly}
            onError={setError}
            onShowItem={showItem}
            onOpen={onOpen}
            onSearchName={onSearchName}
            onChronology={onChronology}
            initialProfile={opening}
            onProfileOpened={() => setOpening(null)}
          />
        )}
        {section === "events" && (
          <EventsSection
            workspace={workspace}
            readOnly={readOnly}
            onError={setError}
            onShowItem={showItem}
            onChronology={onChronology}
          />
        )}
        {section === "journal" && (
          <JournalSection
            dossier={dossier}
            workspace={workspace}
            readOnly={readOnly}
            onOpen={onOpen}
            onReplay={onReplay}
            onError={setError}
          />
        )}
      </div>
    </section>
  );
}
