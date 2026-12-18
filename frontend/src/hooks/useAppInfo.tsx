import { getAppInfo } from "@/lib/api/app";
import { APP_VERSION } from "@/lib/constants";
import type { AppInfo } from "@/types";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

export const LEGACY_APP_INFO: AppInfo = {
  version: APP_VERSION,
  desktop: false,
  dev_mode: true,
  data_dir: "",
  restore_error: null,
  card_db: { installed: true, card_count: 0, version: null, size_bytes: 0 },
  tesseract: { available: true, version: null, path: null },
  ebay: { configured: true, connected: true, broker_available: false, mode: "own_keys" },
};

const PENDING_APP_INFO: AppInfo = { ...LEGACY_APP_INFO, dev_mode: false };

interface AppInfoContextValue {
  info: AppInfo;
  loaded: boolean;
  legacy: boolean;
  devMode: boolean;
  refresh: () => Promise<AppInfo>;
  setInfo: (info: AppInfo) => void;
}

const AppInfoContext = createContext<AppInfoContextValue>({
  info: LEGACY_APP_INFO,
  loaded: true,
  legacy: true,
  devMode: true,
  refresh: async () => LEGACY_APP_INFO,
  setInfo: () => {},
});

export function AppInfoProvider({ children }: { children: ReactNode }) {
  const [info, setInfo] = useState<AppInfo>(PENDING_APP_INFO);
  const [loaded, setLoaded] = useState(false);
  const [legacy, setLegacy] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const next = await getAppInfo();
      setInfo(next);
      setLegacy(false);
      return next;
    } catch {
      setInfo(LEGACY_APP_INFO);
      setLegacy(true);
      return LEGACY_APP_INFO;
    } finally {
      setLoaded(true);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const value = useMemo(
    () => ({ info, loaded, legacy, devMode: info.dev_mode, refresh, setInfo }),
    [info, loaded, legacy, refresh]
  );

  return <AppInfoContext.Provider value={value}>{children}</AppInfoContext.Provider>;
}

export function useAppInfo() {
  return useContext(AppInfoContext);
}
