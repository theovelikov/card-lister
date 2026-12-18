import { importInventoryFromCache, previewOrphanRepairs, queueOrphanRelists, repairOrphanedInventory } from "@/lib/api";
import type {
  AvailableMismatch,
  DiscrepancySummary,
  DuplicateSlot,
  FalseEnded,
  MixedIdentityListing,
  OversoldOrder,
  RepairProposal,
  RepairResult,
  SyncGap,
  UnmatchedOrphan,
} from "@/types";
import { useState } from "react";

interface UseLocalInventoryRepairOptions {
  showToast: (message: string, type: "success" | "error") => void;
  onDataChanged: () => Promise<void>;
}

export function useLocalInventoryRepair({ showToast, onDataChanged }: UseLocalInventoryRepairOptions) {
  const [importing, setImporting] = useState(false);
  const [repairing, setRepairing] = useState(false);
  const [repairAction, setRepairAction] = useState<"idle" | "confirming" | "queueing-relist">("idle");
  const [repairPreview, setRepairPreview] = useState<RepairProposal[] | null>(null);
  const [unmatchedOrphans, setUnmatchedOrphans] = useState<UnmatchedOrphan[]>([]);
  const [availableMismatches, setAvailableMismatches] = useState<AvailableMismatch[]>([]);
  const [falseEnded, setFalseEnded] = useState<FalseEnded[]>([]);
  const [duplicateSlots, setDuplicateSlots] = useState<DuplicateSlot[]>([]);
  const [oversoldOrders, setOversoldOrders] = useState<OversoldOrder[]>([]);
  const [syncGaps, setSyncGaps] = useState<SyncGap[]>([]);
  const [mixedIdentity, setMixedIdentity] = useState<MixedIdentityListing[]>([]);
  const [discrepancySummary, setDiscrepancySummary] = useState<DiscrepancySummary | null>(null);
  const [repairResult, setRepairResult] = useState<RepairResult | null>(null);

  const handleImport = async () => {
    setImporting(true);
    try {
      const result = await importInventoryFromCache();
      showToast(
        `Imported ${result.imported} items (${result.skipped} skipped, ${result.filtered} non-singles filtered)`,
        "success"
      );
      await onDataChanged();
    } catch (e) {
      showToast(e instanceof Error ? e.message : "Import failed", "error");
    } finally {
      setImporting(false);
    }
  };

  const handleRepairPreview = async () => {
    setRepairing(true);
    setRepairResult(null);
    setRepairPreview(null);
    setUnmatchedOrphans([]);
    setAvailableMismatches([]);
    setFalseEnded([]);
    setDuplicateSlots([]);
    setOversoldOrders([]);
    setSyncGaps([]);
    setMixedIdentity([]);
    setDiscrepancySummary(null);
    try {
      const result = await previewOrphanRepairs();
      const proposals = result.proposals as RepairProposal[];
      const unmatched = (result.unmatched ?? []) as UnmatchedOrphan[];
      const availMm = (result.available_mismatches ?? []) as AvailableMismatch[];
      const fe = (result.false_ended ?? []) as FalseEnded[];
      const dupSlots = (result.duplicate_slots ?? []) as DuplicateSlot[];
      const oversold = (result.oversold_orders ?? []) as OversoldOrder[];
      const gaps = (result.sync_gaps ?? []) as SyncGap[];
      const mixed = (result.mixed_identity ?? []) as MixedIdentityListing[];
      const summary = result.summary as DiscrepancySummary | undefined;
      if (
        proposals.length === 0 &&
        unmatched.length === 0 &&
        availMm.length === 0 &&
        fe.length === 0 &&
        dupSlots.length === 0 &&
        oversold.length === 0 &&
        mixed.length === 0
      ) {
        showToast("All quantities match — inventory is in sync with eBay", "success");
      } else {
        setRepairPreview(proposals);
        setUnmatchedOrphans(unmatched);
        setAvailableMismatches(availMm);
        setFalseEnded(fe);
        setDuplicateSlots(dupSlots);
        setOversoldOrders(oversold);
        setSyncGaps(gaps);
        setMixedIdentity(mixed);
        if (summary) setDiscrepancySummary(summary);
      }
    } catch (e) {
      showToast(e instanceof Error ? e.message : "Preview failed", "error");
    } finally {
      setRepairing(false);
    }
  };

  const handleRepairConfirm = async (types: string[]) => {
    setRepairAction("confirming");
    setRepairPreview(null);
    setUnmatchedOrphans([]);
    setRepairing(true);
    try {
      const result = (await repairOrphanedInventory(types)) as RepairResult;
      setRepairResult(result);
      const qtyRevised = (result.available_fixes ?? []).filter((f) => f.status === "revised").length;
      if (result.repaired > 0 || result.false_ended_fixed > 0 || qtyRevised > 0) {
        const parts: string[] = [];
        if (result.repaired > 0) parts.push(`${result.repaired} orphan(s)`);
        if (qtyRevised > 0) parts.push(`${qtyRevised} qty mismatch(es)`);
        if (result.false_ended_fixed > 0) parts.push(`${result.false_ended_fixed} false-ended row(s)`);
        showToast(`Repaired ${parts.join(", ")}`, "success");
        await onDataChanged();
      } else {
        showToast("No repairs needed", "success");
      }
      // Success: close the modal so it doesn't linger over stale preview data
      // while the result banner shows behind it. Errors keep it open (below).
      closeRepairPreview();
    } catch (e) {
      showToast(e instanceof Error ? e.message : "Repair failed", "error");
    } finally {
      setRepairing(false);
      setRepairAction("idle");
    }
  };

  const handleQueueRelist = async (ebayItemIds: string[]) => {
    setRepairAction("queueing-relist");
    try {
      const result = await queueOrphanRelists(ebayItemIds);
      const parts = [`${result.queued.toLocaleString()} queued`];
      if (result.already_queued > 0) parts.push(`${result.already_queued.toLocaleString()} already queued`);
      if (result.skipped > 0) parts.push(`${result.skipped.toLocaleString()} skipped`);
      showToast(`Relist queue updated: ${parts.join(", ")}`, "success");
      closeRepairPreview();
    } catch (e) {
      showToast(e instanceof Error ? e.message : "Could not queue ended listings", "error");
    } finally {
      setRepairAction("idle");
    }
  };

  const closeRepairPreview = () => {
    setRepairPreview(null);
    setUnmatchedOrphans([]);
    setAvailableMismatches([]);
    setFalseEnded([]);
    setDuplicateSlots([]);
    setOversoldOrders([]);
    setSyncGaps([]);
    setMixedIdentity([]);
    setDiscrepancySummary(null);
  };

  const dismissRepairResult = () => setRepairResult(null);

  const hasRepairPreview =
    repairPreview !== null ||
    unmatchedOrphans.length > 0 ||
    availableMismatches.length > 0 ||
    falseEnded.length > 0 ||
    duplicateSlots.length > 0 ||
    oversoldOrders.length > 0 ||
    syncGaps.length > 0 ||
    mixedIdentity.length > 0;

  return {
    importing,
    repairing,
    repairAction,
    repairPreview: repairPreview ?? [],
    unmatchedOrphans,
    availableMismatches,
    falseEnded,
    duplicateSlots,
    oversoldOrders,
    syncGaps,
    mixedIdentity,
    discrepancySummary,
    repairResult,
    hasRepairPreview,
    handleImport,
    handleRepairPreview,
    handleRepairConfirm,
    handleQueueRelist,
    closeRepairPreview,
    dismissRepairResult,
  };
}
