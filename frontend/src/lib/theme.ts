export type ThemeChoice = "light" | "dark" | "system";

const STORAGE_KEY = "apimon-theme";

export function getStoredTheme(): ThemeChoice {
  if (typeof window === "undefined") return "dark";
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY);
    return stored === "light" || stored === "system" || stored === "dark" ? stored : "dark";
  } catch {
    return "dark";
  }
}

export function resolveTheme(choice: ThemeChoice): "light" | "dark" {
  if (choice !== "system") return choice;
  if (typeof window === "undefined") return "dark";
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function applyTheme(choice: ThemeChoice): void {
  const resolved = resolveTheme(choice);
  const root = document.documentElement;
  root.dataset.theme = resolved;
  root.dataset.themeChoice = choice;
  try {
    window.localStorage.setItem(STORAGE_KEY, choice);
  } catch {
    // storage can be unavailable in private contexts
  }
}

export function cycleTheme(choice: ThemeChoice): ThemeChoice {
  const next: ThemeChoice = choice === "dark" ? "light" : choice === "light" ? "system" : "dark";
  applyTheme(next);
  return next;
}
