import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { ServicesHealth } from "../types";

/** État des services distants (analyse automatique, transcription), relu toutes les 30 secondes. */
export function useServices() {
  const [health, setHealth] = useState<ServicesHealth | null>(null);
  const [supported, setSupported] = useState(true);
  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    const controller = new AbortController();
    async function poll() {
      try {
        const value = await api.services(controller.signal);
        if (active) setHealth(value);
      } catch {
        // Un serveur antérieur n’expose pas cette route : l’indicateur reste masqué.
        if (active) setSupported(false);
        return;
      }
      if (active) timer = setTimeout(() => void poll(), 30000);
    }
    void poll();
    return () => {
      active = false;
      controller.abort();
      clearTimeout(timer);
    };
  }, []);
  return supported ? health : null;
}
