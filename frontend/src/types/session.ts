import type { IdentificationResponse } from "./card";
import type { EbayExportSettings, EbayListingItem } from "./ebay";
import type { StorageAssignment } from "./settings";

export type UploadMode = "front-back" | "front-only";

export type ExportPlatform = "ebay" | "tcgplayer";
export type CsvExportPlatform = ExportPlatform | "cardkingdom";

export interface UploadSession {
  id: string;
  name: string;
  createdAt: string;
  cardIds: string[];
  mode: UploadMode;
  durationMs?: number;
  language?: string;
}

export interface CardEntry {
  id: string;
  file: File;
  preview: string;
  backFile?: File;
  backPreview?: string;
  sessionId: string;
  status: "uploading" | "identified" | "error" | "pending";
  result?: IdentificationResponse;
  listing?: EbayListingItem;
  storage?: StorageAssignment;
  /** @see PersistedCard.ingestFront */
  ingestFront?: number;
  ingestBack?: number;
  errorReason?: CardErrorReason;
}

export type CardErrorReason = "unreadable";

export type SessionStatus = "identifying" | "ready" | "failed";

export interface PersistedCard {
  id: string;
  preview: string;
  backPreview?: string;
  sessionId: string;
  /** "pending" only occurs while a server-side ingest job is still running. */
  status: "identified" | "error" | "pending";
  result?: IdentificationResponse;
  listing?: EbayListingItem;
  storage?: StorageAssignment;
  /**
   * Server-owned: which uploaded scans this card is made of. The ingest job
   * needs them to re-identify a card or swap its sides, so they must survive a
   * round-trip through this client even though nothing here reads them.
   */
  ingestFront?: number;
  ingestBack?: number;
  errorReason?: CardErrorReason;
}

export interface ExportRecord {
  platform: ExportPlatform;
  method: "csv" | "direct";
  exportedAt: string;
  cardCount: number;
}

export interface Session {
  id: string;
  name: string;
  createdAt: string;
  updatedAt: string;
  cardCount: number;
  identifiedCount: number;
  cards: PersistedCard[];
  sessions: UploadSession[];
  settings: EbayExportSettings;
  exportHistory?: ExportRecord[];
  listedPlatforms?: ExportPlatform[];
  lastPublishedScheduledTime?: string;
  sessionFullyPublishedAt?: string;
  language?: string;
  /** Server-owned; absent on sessions saved before background ingest existed. */
  status?: SessionStatus;
  ingest?: SessionIngestSettings;
}

/** Identification settings captured at drop time, replayed by the ingest job. */
export interface SessionIngestSettings {
  mode: UploadMode;
  game: string;
  language: string;
  verifySet: boolean;
  setIds: string[];
  chaosSort?: { locationLabel: string; startNumber: number };
  resumeCount?: number;
}

export interface SessionPreviewCard {
  id: string;
  imageUrl: string;
  marketPrice: number;
}

export interface SessionSummary {
  id: string;
  name: string;
  createdAt: string;
  updatedAt: string;
  cardCount: number;
  identifiedCount: number;
  listedPlatforms?: ExportPlatform[];
  previewCards: SessionPreviewCard[];
  lastPublishedScheduledTime?: string;
  sessionFullyPublishedAt?: string;
  status?: SessionStatus;
  erroredCount?: number;
}

/** Ingest progress for one session (GET /session-store/{id}/status). */
export interface SessionProgress {
  status: SessionStatus;
  total: number;
  identified: number;
  errored: number;
  pending: number;
  updatedAt?: string;
}

/** Upload session detail as returned by the backend */
export interface UploadSessionDetail {
  id: string;
  name: string;
  language: string;
  mode: string;
  settings_json?: EbayExportSettings;
  card_count: number;
  identified_count: number;
  created_at: string;
  updated_at: string;
  cards?: PersistedCard[];
}

export interface CreateUploadSessionInput {
  id: string;
  name: string;
  language: string;
  mode: string;
  settings_json?: EbayExportSettings;
  duration_ms?: number;
}

/** Card update payload sent to the backend */
export interface CardUpdatePayload {
  result?: IdentificationResponse;
  listing?: Partial<EbayListingItem>;
  storage?: StorageAssignment;
  status?: string;
}

export interface BulkCardUpdateResult {
  updated: number;
}

export interface SyncUserResponse {
  status: string;
  user_id?: string;
}

export interface StatusResponse {
  status: string;
}
