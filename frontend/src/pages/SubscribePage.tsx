import { useAuth } from "@/hooks/useAuth";
import { useSubscription } from "@/hooks/useSubscription";
import { Check, DollarSign, Languages, Loader2, ScanLine, ShoppingCart } from "lucide-react";
import { useState } from "react";

const FEATURES = [
  { icon: ScanLine, text: "Scan & identify cards with AI" },
  { icon: DollarSign, text: "Auto-pricing from TCGPlayer" },
  { icon: ShoppingCart, text: "Direct eBay publishing" },
  { icon: Languages, text: "English + Japanese + Chinese support" },
];

export default function SubscribePage() {
  const { subscribe, refreshSubscription } = useSubscription();
  const { signOut } = useAuth();
  const [isLoading, setIsLoading] = useState(false);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubscribe = async () => {
    setError(null);
    setIsLoading(true);
    try {
      await subscribe();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to start checkout");
      setIsLoading(false);
    }
  };

  const handleRefresh = async () => {
    setIsRefreshing(true);
    try {
      await refreshSubscription();
    } finally {
      setIsRefreshing(false);
    }
  };

  return (
    <div className="flex min-h-dvh items-center justify-center bg-page px-4">
      <div className="w-full max-w-md">
        <div className="card-panel text-center">
          {/* Logo */}
          <div className="mb-6 flex justify-center">
            <img src="/logo.svg" alt="Card Lister" className="h-14 w-14 rounded-2xl object-cover shadow-elevated" />
          </div>

          <h1 className="text-2xl font-bold text-content-primary">Unlock Card Lister</h1>
          <p className="mt-2 text-sm text-content-secondary">Everything you need to list your cards fast</p>

          {/* Features */}
          <div className="mt-6 space-y-3 text-left">
            {FEATURES.map(({ icon: Icon, text }) => (
              <div key={text} className="flex items-center gap-3">
                <div className="flex h-8 w-8 flex-shrink-0 items-center justify-center rounded-lg bg-accent/10">
                  <Icon size={16} className="text-accent" />
                </div>
                <span className="text-sm text-content-secondary">{text}</span>
              </div>
            ))}
          </div>

          {/* Pricing */}
          <div className="mt-8 rounded-xl border border-accent/20 bg-accent/5 p-5">
            <div className="flex items-baseline justify-center gap-1">
              <span className="text-3xl font-bold text-content-primary">$10</span>
              <span className="text-sm text-content-muted">/month</span>
            </div>
            <span className="mt-1 inline-block rounded-full bg-success/10 px-2.5 py-0.5 text-xs font-medium text-success">
              7-day free trial
            </span>
          </div>

          {/* Error */}
          {error && (
            <p className="mt-4 rounded-md bg-red-500/10 px-3 py-2 text-xs text-red-500 dark:text-red-400">{error}</p>
          )}

          {/* CTA */}
          <button
            onClick={handleSubscribe}
            disabled={isLoading}
            className="btn-primary mt-6 w-full justify-center py-2.5 text-base"
          >
            {isLoading ? <Loader2 size={18} className="animate-spin" /> : <Check size={18} />}
            Start Free Trial
          </button>

          {/* Refresh / Sign out */}
          <div className="mt-4 flex items-center justify-center gap-3">
            <button
              onClick={handleRefresh}
              disabled={isRefreshing}
              className="text-xs font-medium text-accent hover:text-accent-hover"
            >
              {isRefreshing ? "Checking..." : "Already subscribed? Refresh"}
            </button>
            <span className="text-content-faint">|</span>
            <button onClick={signOut} className="text-xs text-content-muted hover:text-content-secondary">
              Sign out
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
