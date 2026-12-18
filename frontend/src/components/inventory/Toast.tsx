import type { ToastType } from "@/hooks/useToast";
import { AlertTriangle, Check, Info } from "lucide-react";

const TONE: Record<ToastType, string> = {
  success: "border-green-300 bg-green-50 text-green-700 dark:border-green-800 dark:bg-green-950/90 dark:text-green-400",
  error: "border-red-300 bg-red-50 text-red-700 dark:border-red-800 dark:bg-red-950/90 dark:text-red-400",
  info: "border-amber-300 bg-amber-50 text-amber-700 dark:border-amber-800 dark:bg-amber-950/90 dark:text-amber-400",
};

export function Toast({ toast }: { toast: { message: string; type: ToastType } | null }) {
  return (
    <div
      className={`fixed bottom-6 right-6 z-50 flex items-center gap-2 rounded-lg border px-4 py-2.5 text-sm shadow-elevated backdrop-blur transition-all duration-300 ${
        toast ? "translate-y-0 opacity-100" : "pointer-events-none translate-y-2 opacity-0"
      } ${toast ? TONE[toast.type] : TONE.success}`}
    >
      {toast?.type === "success" ? (
        <Check size={14} />
      ) : toast?.type === "info" ? (
        <Info size={14} />
      ) : (
        <AlertTriangle size={14} />
      )}
      {toast?.message}
    </div>
  );
}
