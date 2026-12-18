import { getCardDbStatus, installCardDb } from "@/lib/api/app";
import { apiErrorMessage } from "@/lib/grader/format";
import type { CardDbStatus } from "@/types";
import { useCallback, useEffect, useRef, useState } from "react";

const POLL_MS = 1000;

export function isCardDbBusy(status: CardDbStatus | null): boolean {
  if (!status) return false;
  return status.state === "downloading" || status.state === "verifying" || status.state === "installing";
}

export function formatMegabytes(bytes: number): string {
  return `${(bytes / 1_000_000).toFixed(1)} MB`;
}

export function useCardDbInstall(onDone?: () => void) {
  const [status, setStatus] = useState<CardDbStatus | null>(null);
  const [requestError, setRequestError] = useState<string | null>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const onDoneRef = useRef(onDone);
  onDoneRef.current = onDone;

  const stop = useCallback(() => {
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = null;
  }, []);

  const poll = useCallback(async () => {
    try {
      const next = await getCardDbStatus();
      setStatus(next);
      if (next.state === "done") {
        onDoneRef.current?.();
        return;
      }
      if (next.state === "error") return;
    } catch (e) {
      setRequestError(apiErrorMessage(e));
      return;
    }
    timerRef.current = setTimeout(() => void poll(), POLL_MS);
  }, []);

  const start = useCallback(async () => {
    stop();
    setRequestError(null);
    try {
      setStatus(await installCardDb());
    } catch (e) {
      setRequestError(apiErrorMessage(e));
      return;
    }
    timerRef.current = setTimeout(() => void poll(), POLL_MS);
  }, [poll, stop]);

  useEffect(() => {
    let cancelled = false;
    getCardDbStatus()
      .then((current) => {
        if (cancelled) return;
        setStatus(current);
        if (isCardDbBusy(current)) timerRef.current = setTimeout(() => void poll(), POLL_MS);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
      stop();
    };
  }, [poll, stop]);

  const error = requestError ?? (status?.state === "error" ? (status.error ?? "The download failed.") : null);

  return { status, error, busy: isCardDbBusy(status), start };
}
