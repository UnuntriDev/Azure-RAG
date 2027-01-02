import { useSyncExternalStore } from "react";

export interface AppSettings {
  defaultChatMode: "agent" | "rag";
}

const DEFAULTS: AppSettings = {
  defaultChatMode: "agent",
};

const STORAGE_KEY = "rag-app-settings";

function loadSettings(): AppSettings {
  if (typeof window === "undefined") return DEFAULTS;
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    return raw ? { ...DEFAULTS, ...JSON.parse(raw) } : DEFAULTS;
  } catch {
    return DEFAULTS;
  }
}

function saveSettings(s: AppSettings): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(s));
  } catch {}
}

let current: AppSettings | null = null; // read on first use, kept when storage is blocked
const listeners = new Set<() => void>();

// Another tab changed the settings. Not in subscribe: no component may be using them right now.
if (typeof window !== "undefined") {
  window.addEventListener("storage", (e) => {
    if (e.key !== STORAGE_KEY && e.key !== null) return; // null: the whole storage was cleared
    current = null;
    listeners.forEach((listener) => listener());
  });
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function update<K extends keyof AppSettings>(key: K, value: AppSettings[K]) {
  current = { ...(current ?? loadSettings()), [key]: value };
  saveSettings(current);
  listeners.forEach((listener) => listener());
}

export function useSettings() {
  // The static HTML is built with the defaults, so hydration has to start from them too.
  const settings = useSyncExternalStore(
    subscribe,
    () => (current ??= loadSettings()),
    () => DEFAULTS,
  );
  return { settings, update };
}
