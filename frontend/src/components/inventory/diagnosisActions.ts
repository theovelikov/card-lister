import type { RowAction } from "@/types";
import { RefreshCw, Tag, TrendingDown, Wrench, Zap } from "lucide-react";

export const ACTION_META: Record<Exclude<RowAction, "none">, { label: string; icon: typeof Zap }> = {
  reindex: { label: "Re-index", icon: Zap },
  relist: { label: "Relist", icon: RefreshCw },
  optimize: { label: "Optimize", icon: Wrench },
  drop_price: { label: "Drop price", icon: TrendingDown },
  send_offer: { label: "Send offer", icon: Tag },
};
