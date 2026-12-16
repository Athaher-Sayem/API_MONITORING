import { Monitor, Moon, Sun } from "lucide-react";
import { useState } from "react";
import { cycleTheme, getStoredTheme, type ThemeChoice } from "../lib/theme";

const LABELS: Record<ThemeChoice, string> = {
  light: "Light theme",
  dark: "Dark theme",
  system: "System theme",
};

export function ThemeToggle({ compact = false }: { compact?: boolean }) {
  const [choice, setChoice] = useState<ThemeChoice>(() => getStoredTheme());
  const Icon = choice === "light" ? Sun : choice === "dark" ? Moon : Monitor;
  return (
    <button
      type="button"
      onClick={() => setChoice(cycleTheme(choice))}
      aria-label={`${LABELS[choice]} — switch theme`}
      title={LABELS[choice]}
      className={
        compact
          ? "inline-flex h-8 w-8 items-center justify-center rounded-lg text-muted transition-colors hover:bg-elevated hover:text-foreground"
          : "inline-flex h-9 items-center gap-2 rounded-lg border border-border bg-surface px-3 text-xs font-medium text-muted transition-colors hover:border-border-strong hover:text-foreground"
      }
    >
      <Icon size={15} aria-hidden="true" />
      {!compact && <span>{LABELS[choice]}</span>}
    </button>
  );
}
