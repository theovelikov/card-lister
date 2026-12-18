export type CardDbState = "idle" | "downloading" | "verifying" | "installing" | "done" | "error";

export interface CardDbStatus {
  state: CardDbState;
  bytes_done: number;
  bytes_total: number;
  error: string | null;
}

export type EbaySignInMode = "broker" | "own_keys" | "none";

export interface AppInfo {
  version: string;
  desktop: boolean;
  dev_mode: boolean;
  data_dir: string;
  restore_error: string | null;
  card_db: { installed: boolean; card_count: number; version: string | null; size_bytes: number };
  tesseract: { available: boolean; version: string | null; path: string | null };
  ebay: { configured: boolean; connected: boolean; broker_available: boolean; mode: EbaySignInMode };
}

export type EbayKeysSource = "env" | "settings" | "none";

export interface EbayKeys {
  client_id: string;
  has_secret: boolean;
  ru_name: string;
  source: EbayKeysSource;
}

export interface EbayKeysInput {
  client_id: string;
  client_secret: string | null;
  ru_name: string;
}

export interface RestoreResult {
  ok: true;
  restart_required: true;
}
