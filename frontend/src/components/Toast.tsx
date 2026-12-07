import { Check, X } from "lucide-react";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useLanguage } from "../i18n";

type ToastAction = { label: string; run: () => void };
type Toast = {
  id: number;
  message: string;
  action?: ToastAction;
  tone: "done" | "error";
};
type Notify = (
  message: string,
  options?: { action?: ToastAction; tone?: Toast["tone"] },
) => void;

const Context = createContext<Notify>(() => {});

/** Confirme brièvement une action (« Passage épinglé ») sans bloquer le travail. */
export function ToastProvider({ children }: { children: ReactNode }) {
  const { t } = useLanguage();
  const [toasts, setToasts] = useState<Toast[]>([]);
  const next = useRef(0);
  const dismiss = useCallback(
    (id: number) =>
      setToasts((list) => list.filter((toast) => toast.id !== id)),
    [],
  );
  const notify = useCallback<Notify>((message, options) => {
    const id = ++next.current;
    setToasts((list) => [
      ...list.slice(-2),
      { id, message, action: options?.action, tone: options?.tone ?? "done" },
    ]);
  }, []);
  return (
    <Context.Provider value={notify}>
      {children}
      <div className="toast-stack" role="status" aria-live="polite">
        {toasts.map((toast) => (
          <ToastItem
            key={toast.id}
            toast={toast}
            onClose={() => dismiss(toast.id)}
            closeLabel={t("Fermer")}
          />
        ))}
      </div>
    </Context.Provider>
  );
}

function ToastItem({
  toast,
  onClose,
  closeLabel,
}: {
  toast: Toast;
  onClose: () => void;
  closeLabel: string;
}) {
  const { t } = useLanguage();
  const [paused, setPaused] = useState(false);
  useEffect(() => {
    if (paused) return;
    const timer = setTimeout(onClose, toast.action ? 7000 : 4500);
    return () => clearTimeout(timer);
  }, [paused, onClose, toast.action]);
  return (
    <div
      className={`toast toast-${toast.tone}`}
      onMouseEnter={() => setPaused(true)}
      onMouseLeave={() => setPaused(false)}
      onFocus={() => setPaused(true)}
      onBlur={() => setPaused(false)}
    >
      {toast.tone === "done" && <Check size={16} aria-hidden="true" />}
      <span>{t(toast.message)}</span>
      {toast.action && (
        <button
          type="button"
          className="toast-action"
          onClick={() => {
            toast.action!.run();
            onClose();
          }}
        >
          {t(toast.action.label)}
        </button>
      )}
      <button
        type="button"
        className="toast-close"
        aria-label={closeLabel}
        onClick={onClose}
      >
        <X size={14} aria-hidden="true" />
      </button>
    </div>
  );
}

export const useToast = () => useContext(Context);
