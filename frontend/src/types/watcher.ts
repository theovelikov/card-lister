export interface WatcherErrorSummary {
  subfolder: string;
  error_count: number;
}

export interface WatcherSlotStatus {
  slot: number;
  enabled: boolean;
  running: boolean;
  watch_directory?: string;
  mode?: string;
  language?: string;
  game?: string;
  debounce_seconds?: number;
  move_processed?: boolean;
  image_extensions?: string[];
  pending_subfolders?: string[];
  pending_file_count?: number;
}

export interface WatcherStatusResponse {
  watchers: WatcherSlotStatus[];
  stats?: {
    files_processed: number;
    errors: number;
    sessions_created: number;
  };
  error_summary?: WatcherErrorSummary[];
}

export interface WatcherConfig {
  enabled?: boolean;
  directory?: string;
  mode?: string;
  language?: string;
  game?: string;
  debounce_seconds?: number;
  move_processed?: boolean;
  image_extensions?: string;
}

export interface DirectoryValidation {
  valid: boolean;
  exists: boolean;
  readable: boolean;
  subfolder_count: number;
  subfolders: string[];
}

export interface BrowseDirectoryResult {
  current: string;
  parent: string | null;
  directories: { name: string; path: string }[];
}

export interface ExcludedSetsResponse {
  excluded_set_ids: string[];
  defaults: string[];
}
