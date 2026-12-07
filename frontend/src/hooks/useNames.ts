import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { NamesOverview } from "../types";

/** Relevé des noms d’un dossier ; relu régulièrement tant qu’il est en préparation. */
export function useNames(dossier: string) {
  const [state, setState] = useState<{
    dossier: string;
    data: NamesOverview | null;
    error: string;
  } | null>(null);
  const [busy, setBusy] = useState(false);
  const latest = useRef(0);

  const load = useCallback(
    async (prepare = false) => {
      const request = ++latest.current;
      try {
        const data = await api.names(dossier, prepare);
        if (request === latest.current) setState({ dossier, data, error: "" });
      } catch (e) {
        if (request === latest.current)
          setState((previous) => ({
            dossier,
            data: previous?.dossier === dossier ? previous.data : null,
            error: (e as Error).message,
          }));
      }
    },
    [dossier],
  );

  useEffect(() => {
    void load();
    return () => {
      latest.current++;
    };
  }, [load]);

  const current = state?.dossier === dossier ? state : null;
  const preparing = current?.data?.status === "preparing";
  useEffect(() => {
    if (!preparing) return;
    const timer = setInterval(() => void load(), 3000);
    return () => clearInterval(timer);
  }, [preparing, load]);

  return {
    data: current?.data ?? null,
    error: current?.error ?? "",
    loading: !current,
    busy,
    reload: () => load(),
    async prepare() {
      setBusy(true);
      try {
        await load(true);
      } finally {
        setBusy(false);
      }
    },
  };
}

export type NamesApi = ReturnType<typeof useNames>;
