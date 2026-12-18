import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { useNavigate, type NavigateOptions } from "react-router-dom";

interface NavigationBlocker {
  id: string;
  message: string;
  isActive: boolean;
}

interface PendingNavigation {
  to: string;
  options?: NavigateOptions;
}

interface NavigationGuardContextValue {
  registerBlocker: (blocker: NavigationBlocker) => void;
  unregisterBlocker: (id: string) => void;
  updateBlocker: (id: string, isActive: boolean) => void;
  hasActiveBlocker: () => boolean;
  requestNavigation: (to: string, options?: NavigateOptions) => void;
  pendingNavigation: PendingNavigation | null;
  activeBlockerMessage: string | null;
  confirmNavigation: () => void;
  cancelNavigation: () => void;
}

const NavigationGuardContext = createContext<NavigationGuardContextValue | null>(null);

export function NavigationGuardProvider({ children }: { children: ReactNode }) {
  const navigate = useNavigate();
  const blockersRef = useRef<Map<string, NavigationBlocker>>(new Map());
  const [pendingNavigation, setPendingNavigation] = useState<PendingNavigation | null>(null);
  const [activeBlockerMessage, setActiveBlockerMessage] = useState<string | null>(null);
  // Counter that increments whenever a blocker's active state changes, so
  // the beforeunload effect can re-evaluate.
  const [blockerVersion, setBlockerVersion] = useState(0);

  const getFirstActiveBlocker = useCallback((): NavigationBlocker | undefined => {
    for (const blocker of blockersRef.current.values()) {
      if (blocker.isActive) return blocker;
    }
    return undefined;
  }, []);

  const hasActiveBlocker = useCallback((): boolean => {
    return getFirstActiveBlocker() !== undefined;
  }, [getFirstActiveBlocker]);

  const registerBlocker = useCallback((blocker: NavigationBlocker) => {
    blockersRef.current.set(blocker.id, blocker);
    setBlockerVersion((v) => v + 1);
  }, []);

  const unregisterBlocker = useCallback((id: string) => {
    blockersRef.current.delete(id);
    setBlockerVersion((v) => v + 1);
  }, []);

  const updateBlocker = useCallback((id: string, isActive: boolean) => {
    const existing = blockersRef.current.get(id);
    if (existing) {
      existing.isActive = isActive;
      setBlockerVersion((v) => v + 1);
    }
  }, []);

  const requestNavigation = useCallback(
    (to: string, options?: NavigateOptions) => {
      const blocker = getFirstActiveBlocker();
      if (blocker) {
        setPendingNavigation({ to, options });
        setActiveBlockerMessage(blocker.message);
      } else {
        navigate(to, options);
      }
    },
    [getFirstActiveBlocker, navigate]
  );

  const confirmNavigation = useCallback(() => {
    const pending = pendingNavigation;
    setPendingNavigation(null);
    setActiveBlockerMessage(null);
    if (pending) {
      navigate(pending.to, pending.options);
    }
  }, [pendingNavigation, navigate]);

  const cancelNavigation = useCallback(() => {
    setPendingNavigation(null);
    setActiveBlockerMessage(null);
  }, []);

  // Centralized beforeunload handler
  useEffect(() => {
    if (!hasActiveBlocker()) return;
    const handleBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
      return "";
    };
    window.addEventListener("beforeunload", handleBeforeUnload);
    return () => window.removeEventListener("beforeunload", handleBeforeUnload);
  }, [blockerVersion, hasActiveBlocker]);

  return (
    <NavigationGuardContext.Provider
      value={{
        registerBlocker,
        unregisterBlocker,
        updateBlocker,
        hasActiveBlocker,
        requestNavigation,
        pendingNavigation,
        activeBlockerMessage,
        confirmNavigation,
        cancelNavigation,
      }}
    >
      {children}
    </NavigationGuardContext.Provider>
  );
}

export function useNavigationGuard(): NavigationGuardContextValue {
  const ctx = useContext(NavigationGuardContext);
  if (!ctx) {
    throw new Error("useNavigationGuard must be used within a NavigationGuardProvider");
  }
  return ctx;
}

/**
 * Convenience hook for pages to register a navigation blocker.
 * Registers on mount, unregisters on unmount, and updates active state reactively.
 */
export function useNavigationBlocker(id: string, message: string, isActive: boolean) {
  const { registerBlocker, unregisterBlocker, updateBlocker } = useNavigationGuard();

  useEffect(() => {
    registerBlocker({ id, message, isActive });
    return () => unregisterBlocker(id);
    // Only register/unregister on mount/unmount
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    updateBlocker(id, isActive);
  }, [id, isActive, updateBlocker]);
}

/**
 * Drop-in replacement for useNavigate() that checks active blockers
 * before navigating. If a blocker is active, shows the confirmation dialog.
 */
export function useGuardedNavigate() {
  const { requestNavigation } = useNavigationGuard();
  return useCallback(
    (to: string, options?: NavigateOptions) => {
      requestNavigation(to, options);
    },
    [requestNavigation]
  );
}
