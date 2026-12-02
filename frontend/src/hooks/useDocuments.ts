import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { SourceDocument } from "../types";

export function useDocuments(dossier: string) {
  const [snapshot, setSnapshot] = useState<{
    dossier: string;
    documents: SourceDocument[];
    error: string;
  } | null>(null);
  const scope = useRef("");
  const latest = useRef(0);

  const reload = useCallback(async () => {
    if (!dossier || scope.current !== dossier) return;
    const request = ++latest.current;
    try {
      const documents = await api.documents(dossier);
      if (request === latest.current) setSnapshot({ dossier, documents, error: "" });
    } catch (e) {
      if (request === latest.current) {
        setSnapshot((previous) => ({
          dossier,
          documents: previous?.dossier === dossier ? previous.documents : [],
          error: (e as Error).message,
        }));
      }
    }
  }, [dossier]);

  useEffect(() => {
    scope.current = dossier;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      await reload();
      if (active) timer = setTimeout(poll, 2500);
    }
    if (dossier) void poll();
    return () => {
      active = false;
      latest.current++;
      scope.current = "";
      clearTimeout(timer);
    };
  }, [dossier, reload]);

  const current = snapshot?.dossier === dossier ? snapshot : null;
  return {
    documents: current?.documents ?? [],
    error: current?.error ?? "",
    loading: !!dossier && !current,
    reload,
  };
}
