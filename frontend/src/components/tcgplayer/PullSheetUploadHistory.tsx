import { getTcgplayerPullSheetResult, getTcgplayerPullSheetUploads } from "@/lib/api";
import { printHtml as printDocument } from "@/lib/browserPrint";
import type { PullSheetUpload } from "@/types";
import { ChevronDown, ChevronRight, Clock, Loader2, Printer } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { buildTcgPullSheetHtml } from "./buildTcgPullSheetHtml";

function formatDate(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

export function PullSheetUploadHistory({ refreshKey }: { refreshKey: number }) {
  const [uploads, setUploads] = useState<PullSheetUpload[]>([]);
  const [loading, setLoading] = useState(true);
  const [expandedId, setExpandedId] = useState<number | null>(null);

  const load = useCallback(async () => {
    try {
      const data = await getTcgplayerPullSheetUploads();
      setUploads(data);
    } catch {
      // silent — history is non-critical
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load, refreshKey]);

  if (loading) {
    return (
      <div className="flex items-center justify-center py-8">
        <Loader2 size={18} className="animate-spin text-content-muted" />
      </div>
    );
  }

  if (uploads.length === 0) {
    return <p className="py-6 text-center text-xs text-content-muted">No pull sheets imported yet</p>;
  }

  return (
    <div>
      <h2 className="mb-3 flex items-center gap-2 text-sm font-medium text-content-secondary">
        <Clock size={14} />
        Upload History
      </h2>
      <div className="space-y-2">
        {uploads.map((upload) => (
          <UploadRow
            key={upload.id}
            upload={upload}
            expanded={expandedId === upload.id}
            onToggle={() => setExpandedId(expandedId === upload.id ? null : upload.id)}
          />
        ))}
      </div>
    </div>
  );
}

function UploadRow({
  upload,
  expanded,
  onToggle,
}: {
  upload: PullSheetUpload;
  expanded: boolean;
  onToggle: () => void;
}) {
  const [printLoading, setPrintLoading] = useState(false);
  const [printHtml, setPrintHtml] = useState<string | null>(null);

  const handlePrint = useCallback(
    async (e: React.MouseEvent) => {
      e.stopPropagation();
      if (printHtml) {
        setPrintHtml(null);
        return;
      }
      setPrintLoading(true);
      try {
        const result = await getTcgplayerPullSheetResult(upload.id);
        setPrintHtml(buildTcgPullSheetHtml(result));
      } catch {
        // result not available for older uploads
      } finally {
        setPrintLoading(false);
      }
    },
    [upload.id, printHtml]
  );

  const triggerPrint = useCallback(async () => {
    if (!printHtml || printLoading) return;
    setPrintLoading(true);
    try {
      await printDocument(printHtml);
    } finally {
      setPrintLoading(false);
    }
  }, [printHtml, printLoading]);

  return (
    <div className="rounded-lg border border-overlay/[0.06] bg-surface">
      <div className="flex w-full items-center gap-1 pr-2 transition-colors hover:bg-overlay/[0.02]">
        <button onClick={onToggle} className="flex min-w-0 flex-1 items-center gap-3 px-4 py-3 text-left">
          {expanded ? (
            <ChevronDown size={14} className="flex-shrink-0 text-content-muted" />
          ) : (
            <ChevronRight size={14} className="flex-shrink-0 text-content-muted" />
          )}
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-x-3">
              <span className="truncate text-xs font-medium text-content-primary">{upload.filename}</span>
              <span className="text-[10px] text-content-muted">{formatDate(upload.imported_at)}</span>
            </div>
            <div className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[10px] text-content-muted">
              <span>{upload.card_count} cards</span>
              <span className="text-green-400">{upload.total_matched} matched</span>
              {upload.total_unmatched > 0 && (
                <span className="text-orange-400">{upload.total_unmatched} unmatched</span>
              )}
              <span>{upload.order_ids.length} orders</span>
            </div>
          </div>
        </button>
        <button
          onClick={handlePrint}
          className={`inline-flex min-h-11 flex-shrink-0 items-center gap-1 rounded-md px-2.5 text-[11px] font-medium transition-colors md:min-h-0 md:py-1 ${
            printHtml
              ? "bg-purple-500/15 text-purple-400"
              : "bg-overlay/[0.04] text-content-muted hover:bg-overlay/[0.08] hover:text-content-secondary"
          }`}
        >
          {printLoading ? <Loader2 size={12} className="animate-spin" /> : <Printer size={12} />}
          Print
        </button>
      </div>
      {printHtml && (
        <div className="border-t border-overlay/[0.06]">
          <div className="flex items-center justify-between bg-overlay/[0.02] px-4 py-2">
            <span className="text-[10px] font-medium text-content-muted">Pull Sheet Preview</span>
            <button
              onClick={triggerPrint}
              className="inline-flex items-center gap-1 rounded-md bg-purple-500/15 px-2 py-0.5 text-[10px] font-medium text-purple-400 transition-colors hover:bg-purple-500/25"
            >
              <Printer size={10} />
              Send to Printer
            </button>
          </div>
          <iframe srcDoc={printHtml} className="w-full border-0" style={{ height: "500px" }} title="Pull Sheet" />
        </div>
      )}
      {expanded && upload.order_ids.length > 0 && (
        <div className="border-t border-overlay/[0.04] px-4 py-3">
          <p className="mb-2 text-[10px] font-medium uppercase tracking-wider text-content-muted">Orders</p>
          <div className="flex flex-wrap gap-1.5">
            {upload.order_ids.map((oid) => (
              <span
                key={oid}
                className="rounded bg-overlay/[0.04] px-2 py-0.5 font-mono text-[11px] text-content-secondary"
              >
                {oid}
              </span>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
