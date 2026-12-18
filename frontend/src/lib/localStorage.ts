const PREFIX = "pokemon-lister-ui-";

export function loadSetting<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(PREFIX + key);
    if (raw !== null) return JSON.parse(raw) as T;
  } catch {}
  return fallback;
}

export function saveSetting<T>(key: string, value: T): void {
  localStorage.setItem(PREFIX + key, JSON.stringify(value));
}

export const STORAGE_KEYS = {
  settings: "pokemon-lister-settings",
  chaosSort: "pokemon-lister-chaos-sort",
  uploadMode: "pokemon-lister-upload-mode",
  setFilter: "pokemon-lister-set-filter",
  locationInput: "pokemon-lister-location-input",
  language: "pokemon-lister-language",
  verifySet: "pokemon-lister-verify-set",
  game: "pokemon-lister-game",
} as const;
