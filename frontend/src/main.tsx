import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { LanguageProvider } from "./i18n";
import App from "./App";
import { ToastProvider } from "./components/Toast";
import "./styles/index.css";
createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <LanguageProvider><ToastProvider><App /></ToastProvider></LanguageProvider>
  </StrictMode>,
);
