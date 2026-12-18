import { useAuth } from "@/hooks/useAuth";
import { IS_LOCAL_DEV } from "@/lib/mode";
import { Loader2 } from "lucide-react";
import { Navigate, Outlet } from "react-router-dom";

export default function SubscriptionGate() {
  const { subscription } = useAuth();

  // In local dev mode, always pass through
  if (IS_LOCAL_DEV) {
    return <Outlet />;
  }

  // Still loading subscription info — show spinner
  if (subscription === null) {
    return (
      <div className="flex h-dvh items-center justify-center bg-page">
        <Loader2 size={28} className="animate-spin text-accent" />
      </div>
    );
  }

  // Active or trialing — allow through
  if (subscription.status === "active" || subscription.status === "trialing") {
    return <Outlet />;
  }

  // No active subscription — redirect to subscribe page
  return <Navigate to="/subscribe" replace />;
}
