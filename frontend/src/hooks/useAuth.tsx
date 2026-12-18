import { getBillingStatus } from "@/lib/api/billing";
import { syncUser } from "@/lib/api/user";
import { setAccessTokenProvider } from "@/lib/authToken";
import { IS_LOCAL_DEV } from "@/lib/mode";
import { supabase } from "@/lib/supabase";
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";

// --- Types ---
export interface AuthUser {
  id: string;
  email: string;
  displayName: string | null;
  avatarUrl: string | null;
}

export interface SubscriptionInfo {
  status: "active" | "trialing" | "past_due" | "canceled" | "inactive";
  trialEnd?: string;
  currentPeriodEnd?: string;
}

interface AuthContextValue {
  user: AuthUser | null;
  isLoading: boolean;
  isAuthenticated: boolean;
  subscription: SubscriptionInfo | null;
  accessToken: string | null;
  signInWithGoogle: () => Promise<void>;
  signInWithEmail: (email: string, password: string) => Promise<void>;
  signUp: (email: string, password: string) => Promise<void>;
  signOut: () => Promise<void>;
  refreshSubscription: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

const LOCAL_DEV_USER: AuthUser = {
  id: "dev-user",
  email: "dev@local",
  displayName: "Developer",
  avatarUrl: null,
};

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(IS_LOCAL_DEV ? LOCAL_DEV_USER : null);
  const [isLoading, setIsLoading] = useState(!IS_LOCAL_DEV);
  const [subscription, setSubscription] = useState<SubscriptionInfo | null>(IS_LOCAL_DEV ? { status: "active" } : null);
  const tokenRef = useRef<string | null>(null);

  // Register the token getter on mount
  useEffect(() => {
    setAccessTokenProvider(() => tokenRef.current);
    return () => setAccessTokenProvider(() => null);
  }, []);

  const fetchSubscription = useCallback(async () => {
    if (IS_LOCAL_DEV) {
      setSubscription({ status: "active" });
      return;
    }
    try {
      const data = await getBillingStatus();
      setSubscription({
        status: (data.status || "inactive") as SubscriptionInfo["status"],
        trialEnd: data.trial_end,
        currentPeriodEnd: data.current_period_end,
      });
    } catch {
      setSubscription({ status: "inactive" });
    }
  }, []);

  const syncUserToBackend = useCallback(async (displayName: string | null, avatarUrl: string | null) => {
    try {
      await syncUser({ display_name: displayName ?? undefined, avatar_url: avatarUrl ?? undefined });
    } catch {
      // sync is best-effort
    }
  }, []);

  // Local dev bypass — user & subscription are initialized synchronously in useState
  // so no useEffect needed (avoids a flash of unauthenticated state on reload)

  // Supabase auth listener
  useEffect(() => {
    if (IS_LOCAL_DEV || !supabase) return;

    const {
      data: { subscription: authSub },
    } = supabase.auth.onAuthStateChange(async (event, session) => {
      if (session?.user) {
        const u = session.user;
        const authUser: AuthUser = {
          id: u.id,
          email: u.email ?? "",
          displayName: u.user_metadata?.full_name ?? u.user_metadata?.name ?? null,
          avatarUrl: u.user_metadata?.avatar_url ?? null,
        };
        tokenRef.current = session.access_token;
        setUser(authUser);

        if (event === "SIGNED_IN") {
          await syncUserToBackend(authUser.displayName, authUser.avatarUrl);
        }

        await fetchSubscription();
      } else {
        tokenRef.current = null;
        setUser(null);
        setSubscription(null);
      }
      setIsLoading(false);
    });

    return () => {
      authSub.unsubscribe();
    };
  }, [fetchSubscription, syncUserToBackend]);

  const signInWithGoogle = useCallback(async () => {
    if (!supabase) throw new Error("Supabase not configured");
    const { error } = await supabase.auth.signInWithOAuth({
      provider: "google",
      options: { redirectTo: window.location.origin },
    });
    if (error) throw error;
  }, []);

  const signInWithEmail = useCallback(async (email: string, password: string) => {
    if (!supabase) throw new Error("Supabase not configured");
    const { error } = await supabase.auth.signInWithPassword({ email, password });
    if (error) throw error;
  }, []);

  const signUp = useCallback(async (email: string, password: string) => {
    if (!supabase) throw new Error("Supabase not configured");
    const { error } = await supabase.auth.signUp({ email, password });
    if (error) throw error;
  }, []);

  const signOut = useCallback(async () => {
    if (IS_LOCAL_DEV) return;
    if (!supabase) return;
    await supabase.auth.signOut();
    tokenRef.current = null;
    setUser(null);
    setSubscription(null);
  }, []);

  const refreshSubscription = useCallback(async () => {
    await fetchSubscription();
  }, [fetchSubscription]);

  return (
    <AuthContext.Provider
      value={{
        user,
        isLoading,
        isAuthenticated: !!user,
        subscription,
        accessToken: tokenRef.current,
        signInWithGoogle,
        signInWithEmail,
        signUp,
        signOut,
        refreshSubscription,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within AuthProvider");
  return ctx;
}
