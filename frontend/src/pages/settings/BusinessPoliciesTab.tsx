import Select, { type SelectOption } from "@/components/ui/Select";
import { ApiError } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/grader/format";
import type { EbayBusinessPolicies, EbayExportSettings } from "@/types";
import { AlertCircle, MapPin, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Link, useOutletContext } from "react-router-dom";
import type { SettingsOutletContext } from "../SettingsPage";

function CreateLocation({
  s,
  onCreated,
}: {
  s: EbayExportSettings;
  onCreated: (policies: EbayBusinessPolicies, key: string) => void;
}) {
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const city = s.item_location?.trim() ?? "";
  const zip = s.item_postal_code?.trim() ?? "";

  if (!zip) {
    return (
      <p className="rounded-lg border border-dashed border-border px-3 py-2 text-xs text-content-muted">
        No eBay location yet. Add your city and ZIP code under{" "}
        <Link to="/settings/listings" className="font-medium text-accent hover:underline">
          Listings → Item location
        </Link>{" "}
        and Card Lister can create one for you.
      </p>
    );
  }

  const handleCreate = async () => {
    setCreating(true);
    setError(null);
    try {
      const { createDefaultEbayLocation } = await import("@/lib/api");
      const { merchant_location_key, ...policies } = await createDefaultEbayLocation(city, zip);
      onCreated(policies, merchant_location_key);
    } catch (e) {
      setError(apiErrorMessage(e));
    } finally {
      setCreating(false);
    }
  };

  const place = city ? `${city} ${zip}` : zip;
  return (
    <div className="space-y-1.5">
      <button
        onClick={handleCreate}
        disabled={creating}
        className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-xs font-medium text-content-secondary transition-colors hover:bg-elevated disabled:opacity-50"
      >
        <MapPin size={13} />
        {creating ? "Creating..." : `Create location for ${place}`}
      </button>
      {error && <p className="text-xs text-red-600 dark:text-red-400">{error}</p>}
    </div>
  );
}

export default function BusinessPoliciesTab() {
  const { s, update } = useOutletContext<SettingsOutletContext>();
  const [policies, setPolicies] = useState<EbayBusinessPolicies | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [connected, setConnected] = useState<boolean | null>(null);

  const fetchPolicies = useCallback(async () => {
    try {
      const { getEbayBusinessPolicies } = await import("@/lib/api");
      const data = await getEbayBusinessPolicies();
      setPolicies(data);
      setError(null);
      setConnected(true);
    } catch (e) {
      const msg = e instanceof Error ? e.message : "";
      if (e instanceof ApiError && e.status === 401) {
        setConnected(false);
      } else {
        setError(msg || "Failed to load policies");
        setConnected(true);
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchPolicies();
  }, [fetchPolicies]);

  const handleRefresh = async () => {
    setRefreshing(true);
    setError(null);
    try {
      const { refreshEbayBusinessPolicies } = await import("@/lib/api");
      const data = await refreshEbayBusinessPolicies();
      setPolicies(data);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to refresh policies");
    } finally {
      setRefreshing(false);
    }
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center py-12">
        <div className="h-6 w-6 animate-spin rounded-full border-2 border-content-faint border-t-accent" />
      </div>
    );
  }

  if (connected === false) {
    return (
      <div className="space-y-4">
        <div>
          <h2 className="text-lg font-semibold text-content-primary">Business Policies</h2>
          <p className="mt-1 text-sm text-content-muted">
            Fulfillment, payment, and return policies from your eBay account.
          </p>
        </div>
        <div className="rounded-lg border border-yellow-300 bg-yellow-50 p-6 text-center dark:border-yellow-900/50 dark:bg-yellow-950/20">
          <div className="mx-auto mb-3 flex h-10 w-10 items-center justify-center rounded-full bg-yellow-100 dark:bg-yellow-900/40">
            <AlertCircle size={20} className="text-yellow-600 dark:text-yellow-400" />
          </div>
          <p className="text-sm font-medium text-yellow-700 dark:text-yellow-400">eBay account not connected</p>
          <p className="mx-auto mt-1 max-w-sm text-xs text-yellow-600 dark:text-yellow-500">
            Connect your eBay seller account in the eBay Account tab to load your business policies.
          </p>
        </div>
      </div>
    );
  }

  const fulfillmentOptions: SelectOption[] = (policies?.fulfillment_policies ?? []).map((p) => ({
    label: p.name,
    value: p.id,
  }));

  const paymentOptions: SelectOption[] = (policies?.payment_policies ?? []).map((p) => ({
    label: p.name,
    value: p.id,
  }));

  const returnOptions: SelectOption[] = (policies?.return_policies ?? []).map((p) => ({ label: p.name, value: p.id }));

  const locationOptions: SelectOption[] = (policies?.inventory_locations ?? []).map((p) => ({
    label: p.description ? `${p.name} (${p.description})` : p.name,
    value: p.id,
  }));

  const fetchedAt = policies?.fetched_at ? new Date(policies.fetched_at * 1000).toLocaleString() : null;

  return (
    <div className="space-y-6">
      <div className="flex items-start justify-between">
        <div>
          <h2 className="text-lg font-semibold text-content-primary">Business Policies</h2>
          <p className="mt-1 text-sm text-content-muted">
            Select the fulfillment, payment, and return policies from your eBay account to use when publishing listings.
          </p>
        </div>
        <div className="flex flex-col items-end gap-1">
          <button
            onClick={handleRefresh}
            disabled={refreshing}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-xs font-medium text-content-secondary transition-colors hover:bg-elevated disabled:opacity-50"
          >
            <RefreshCw size={13} className={refreshing ? "animate-spin" : ""} />
            {refreshing ? "Refreshing..." : "Refresh from eBay"}
          </button>
          {fetchedAt && <span className="text-[10px] text-content-faint">Last fetched: {fetchedAt}</span>}
        </div>
      </div>

      {error && (
        <div className="rounded-lg border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-600 dark:border-red-900 dark:bg-red-950/50 dark:text-red-400">
          {error}
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-4">
        <div>
          <label className="block text-sm font-medium text-content-secondary">Fulfillment Policy</label>
          <p className="mb-1.5 text-xs text-content-faint">Shipping / handling</p>
          {fulfillmentOptions.length > 0 ? (
            <Select
              options={fulfillmentOptions}
              value={s.fulfillment_policy_id ?? ""}
              onChange={(val) => update({ fulfillment_policy_id: val || undefined })}
              placeholder="Select policy..."
              isSearchable={false}
            />
          ) : (
            <p className="rounded-lg border border-dashed border-border px-3 py-2 text-xs text-content-muted">
              No fulfillment policies found
            </p>
          )}
        </div>

        <div>
          <label className="block text-sm font-medium text-content-secondary">Payment Policy</label>
          <p className="mb-1.5 text-xs text-content-faint">Accepted payment methods</p>
          {paymentOptions.length > 0 ? (
            <Select
              options={paymentOptions}
              value={s.payment_policy_id ?? ""}
              onChange={(val) => update({ payment_policy_id: val || undefined })}
              placeholder="Select policy..."
              isSearchable={false}
            />
          ) : (
            <p className="rounded-lg border border-dashed border-border px-3 py-2 text-xs text-content-muted">
              No payment policies found
            </p>
          )}
        </div>

        <div>
          <label className="block text-sm font-medium text-content-secondary">Return Policy</label>
          <p className="mb-1.5 text-xs text-content-faint">Return / refund rules</p>
          {returnOptions.length > 0 ? (
            <Select
              options={returnOptions}
              value={s.return_policy_id ?? ""}
              onChange={(val) => update({ return_policy_id: val || undefined })}
              placeholder="Select policy..."
              isSearchable={false}
            />
          ) : (
            <p className="rounded-lg border border-dashed border-border px-3 py-2 text-xs text-content-muted">
              No return policies found
            </p>
          )}
        </div>

        <div>
          <label className="block text-sm font-medium text-content-secondary">Inventory Location</label>
          <p className="mb-1.5 text-xs text-content-faint">Item country / location</p>
          {locationOptions.length > 0 ? (
            <Select
              options={locationOptions}
              value={s.merchant_location_key ?? ""}
              onChange={(val) => update({ merchant_location_key: val || undefined })}
              placeholder="Select location..."
              isSearchable={false}
            />
          ) : (
            <CreateLocation
              s={s}
              onCreated={(created, key) => {
                setPolicies(created);
                update({ merchant_location_key: key });
              }}
            />
          )}
        </div>
      </div>

      {fulfillmentOptions.length === 0 && paymentOptions.length === 0 && returnOptions.length === 0 && !error && (
        <div className="rounded-lg border border-border bg-inset p-4 text-center">
          <p className="text-sm text-content-muted">
            No business policies found. Create them in your{" "}
            <a
              href="https://www.ebay.com/ship/prf/policies"
              target="_blank"
              rel="noopener noreferrer"
              className="font-medium text-accent hover:underline"
            >
              eBay Seller Hub
            </a>{" "}
            then hit Refresh.
          </p>
        </div>
      )}
    </div>
  );
}
