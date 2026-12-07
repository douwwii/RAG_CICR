import { useEffect, useState } from "react";

/** État mémorisé dans le navigateur, pour reprendre la session là où elle s’était arrêtée. */
export function usePersistentState<T>(
  key: string,
  initial: T,
  accept: (value: unknown) => boolean = () => true,
) {
  const [value, setValue] = useState<T>(() => {
    try {
      const stored = localStorage.getItem(key);
      if (stored === null) return initial;
      const parsed: unknown = JSON.parse(stored);
      return accept(parsed) ? (parsed as T) : initial;
    } catch {
      return initial;
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem(key, JSON.stringify(value));
    } catch {
      /* Le stockage du navigateur peut être désactivé. */
    }
  }, [key, value]);
  return [value, setValue] as const;
}
