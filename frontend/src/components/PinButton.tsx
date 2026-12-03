import { Pin } from "lucide-react";
import { useLanguage } from "../i18n";
import type { WorkspaceItem } from "../types";
import { Button } from "./ui/button";

/** Bouton bascule : épingle un passage au carnet ou le retire. */
export function PinButton({
  pinned,
  onPin,
  onUnpin,
  disabled,
}: {
  pinned: WorkspaceItem | undefined;
  onPin: () => void;
  onUnpin: () => void;
  disabled?: boolean;
}) {
  const { t } = useLanguage();
  return (
    <Button
      type="button"
      variant="outline"
      className="workspace-pin"
      aria-pressed={!!pinned}
      disabled={disabled}
      onClick={pinned ? onUnpin : onPin}
    >
      <Pin size={15} aria-hidden="true" />
      {t(pinned ? "Épinglé" : "Épingler")}
    </Button>
  );
}
