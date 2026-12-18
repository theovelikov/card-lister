import { useAuth } from "@/hooks/useAuth";
import { createCheckoutSession, createPortalSession } from "@/lib/api";
import { useCallback } from "react";

export function useSubscription() {
  const { subscription, refreshSubscription } = useAuth();

  const subscribe = useCallback(async () => {
    const { url } = await createCheckoutSession();
    window.location.href = url;
  }, []);

  const manageSubscription = useCallback(async () => {
    const { url } = await createPortalSession();
    window.open(url, "_blank");
  }, []);

  return {
    subscription,
    subscribe,
    manageSubscription,
    refreshSubscription,
  };
}
