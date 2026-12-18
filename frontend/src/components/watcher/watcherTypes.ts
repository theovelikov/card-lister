import type { DirectoryValidation, WatcherSlotStatus } from "@/types";

export interface SlotState {
  enabled: boolean;
  directory: string;
  mode: "front-back" | "front-only";
  language: "en" | "ja" | "ch";
  game: "pokemon" | "mtg";
  debounce: number;
  moveProcessed: boolean;
  extensions: string;
  running: boolean;
  validation: DirectoryValidation | null;
  validating: boolean;
  showBrowser: boolean;
}

export function defaultSlot(): SlotState {
  return {
    enabled: false,
    directory: "",
    mode: "front-back",
    language: "en",
    game: "pokemon",
    debounce: 5.0,
    moveProcessed: true,
    extensions: ".jpg,.jpeg,.png,.tiff,.tif,.bmp",
    running: false,
    validation: null,
    validating: false,
    showBrowser: false,
  };
}

export function slotFromStatus(ws: WatcherSlotStatus): SlotState {
  return {
    enabled: ws.enabled,
    directory: ws.watch_directory || "",
    mode: (ws.mode as "front-back" | "front-only") || "front-back",
    language: (ws.language as "en" | "ja" | "ch") || "en",
    game: (ws.game as "pokemon" | "mtg") || "pokemon",
    debounce: ws.debounce_seconds ?? 5.0,
    moveProcessed: ws.move_processed ?? true,
    extensions: ws.image_extensions?.join(",") || ".jpg,.jpeg,.png,.tiff,.tif,.bmp",
    running: ws.running,
    validation: null,
    validating: false,
    showBrowser: false,
  };
}
