import { useCallback, useEffect, useState } from "react";

/** Sous-onglets de la fiche d’une pièce. */
export type PieceView = "resume" | "pages" | "audio" | "images" | "liens";
const VIEWS: PieceView[] = ["resume", "pages", "audio", "images", "liens"];

export interface PieceRoute {
  piece: string | null;
  view: PieceView;
  page: number | null;
}

function read(): PieceRoute {
  const query = new URLSearchParams(window.location.search);
  const view = query.get("vue") as PieceView;
  const page = Number(query.get("page"));
  return {
    piece: query.get("piece"),
    view: VIEWS.includes(view) ? view : "resume",
    page: Number.isInteger(page) && page > 0 ? page : null,
  };
}

/** Pièce ouverte et sous-onglet, gardés dans l’adresse : le retour arrière du navigateur
 * referme la fiche et un lien direct la rouvre. Pas de routeur dans l’application. */
export function usePieceRoute() {
  const [route, setRoute] = useState<PieceRoute>(read);
  useEffect(() => {
    const sync = () => setRoute(read());
    window.addEventListener("popstate", sync);
    return () => window.removeEventListener("popstate", sync);
  }, []);
  const write = useCallback((next: PieceRoute, push: boolean) => {
    const query = new URLSearchParams(window.location.search);
    for (const [key, value] of [
      ["piece", next.piece],
      ["vue", next.piece && next.view !== "resume" ? next.view : null],
      ["page", next.piece && next.page ? String(next.page) : null],
    ] as const) {
      if (value) query.set(key, value);
      else query.delete(key);
    }
    const search = query.toString();
    const url = `${window.location.pathname}${search ? "?" + search : ""}${window.location.hash}`;
    if (push) window.history.pushState(null, "", url);
    else window.history.replaceState(null, "", url);
    setRoute(next);
  }, []);
  const open = useCallback(
    (piece: string, view: PieceView = "resume", page: number | null = null) =>
      write({ piece, view, page }, read().piece !== piece),
    [write],
  );
  const show = useCallback(
    (view: PieceView, page: number | null = null) => {
      const current = read();
      if (current.piece) write({ piece: current.piece, view, page }, false);
    },
    [write],
  );
  const close = useCallback(
    () => write({ piece: null, view: "resume", page: null }, false),
    [write],
  );
  return { ...route, open, show, close };
}
export type PieceRouter = ReturnType<typeof usePieceRoute>;
