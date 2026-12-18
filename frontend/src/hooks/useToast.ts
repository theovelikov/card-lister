import { useCallback, useRef, useState } from "react";

export type ToastType = "success" | "error" | "info";

export interface Toast {
  message: string;
  type: ToastType;
}

export function useToast(timeoutMs = 4000) {
  const [toast, setToast] = useState<Toast | null>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout>>(undefined);

  const showToast = useCallback(
    (message: string, type: ToastType) => {
      setToast({ message, type });
      if (timerRef.current) clearTimeout(timerRef.current);
      timerRef.current = setTimeout(() => setToast(null), timeoutMs);
    },
    [timeoutMs]
  );

  return { toast, showToast } as const;
}
