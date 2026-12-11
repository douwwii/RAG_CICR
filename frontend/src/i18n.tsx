import { createContext, useContext, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { Globe } from "lucide-react";
import translations from "./translations.json";
export type Language = "fr" | "en" | "es" | "ar";
const languages: Language[] = ["fr", "en", "es", "ar"];
const messages: Record<string, Record<string, string>> = translations;
const Context = createContext({
  language: "en" as Language,
  setLanguage: (_: Language) => {},
  t: (s: string) => s,
});
export function LanguageProvider({ children }: { children: ReactNode }) {
  const [language, setLanguage] = useState<Language>(() => {
    try {
      const stored = localStorage.getItem("sillage-language");
      return languages.includes(stored as Language)
        ? (stored as Language)
        : "en";
    } catch {
      return "en";
    }
  });
  useEffect(() => {
    document.documentElement.lang = language;
    document.documentElement.dir = language === "ar" ? "rtl" : "ltr";
    document.title =
      language === "fr"
        ? "Sillage — Recherche documentaire"
        : `Sillage — ${messages["Recherche documentaire"][language]}`;
    try {
      localStorage.setItem("sillage-language", language);
    } catch {
      /* Storage can be disabled. */
    }
  }, [language]);
  const t = (text: string): string => {
    const progress = /^Découpage Qwen : (\d+\/\d+) caractères$/.exec(text);
    if (progress && language === "fr") return `Découpage en passages : ${progress[1]} caractères`;
    // Une entrée peut porter « fr » pour reformuler un message du serveur en langage courant.
    if (language === "fr") return messages[text]?.fr ?? text;
    if (progress)
      return `${messages["Découpage Qwen"][language]}: ${progress[1]} ${messages["caractères"][language]}`;
    return messages[text]?.[language] ?? text;
  };
  return (
    <Context.Provider value={{ language, setLanguage, t }}>
      {children}
    </Context.Provider>
  );
}
export const useLanguage = () => useContext(Context);
export function LanguageSelector() {
  const { language, setLanguage } = useLanguage();
  return (
    <label className="language-selector">
      <Globe size={16} aria-hidden="true" />
      <select
        aria-label="Langue / Language / Idioma / اللغة"
        value={language}
        onChange={(e) => setLanguage(e.target.value as Language)}
      >
        <option value="fr">Français</option>
        <option value="en">English</option>
        <option value="es">Español</option>
        <option value="ar">العربية</option>
      </select>
    </label>
  );
}
