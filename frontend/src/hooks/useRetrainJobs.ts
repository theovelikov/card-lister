import { getRetrainStatus, type EstimatorJobs } from "@/lib/api";
import { useCallback, useEffect, useRef, useState } from "react";

// Cross-component signal that a retrain was just started, so surfaces that are
// already mounted (e.g. the review header behind the training modal) begin
// polling immediately instead of waiting for their next natural refresh.
const STARTED_EVENT = "estimator-retrain-started";

export function notifyRetrainStarted() {
  window.dispatchEvent(new Event(STARTED_EVENT));
}

// Live retrain job state (status / progress / stage), polled from the cheap
// status endpoint once a second while any job is running. Fetches once on
// mount and again on the started event; goes quiet when both jobs are idle.
export function useRetrainJobs(): EstimatorJobs | null {
  const [jobs, setJobs] = useState<EstimatorJobs | null>(null);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const poll = useCallback(async () => {
    try {
      const r = await getRetrainStatus();
      setJobs(r.jobs);
    } catch {
      // Transient poll failures are fine; the next tick retries.
    }
  }, []);

  useEffect(() => {
    poll();
    window.addEventListener(STARTED_EVENT, poll);
    return () => {
      window.removeEventListener(STARTED_EVENT, poll);
      if (timerRef.current) {
        clearInterval(timerRef.current);
        timerRef.current = null;
      }
    };
  }, [poll]);

  const running = jobs != null && (jobs.condition.status === "running" || jobs.finish.status === "running");
  useEffect(() => {
    if (running && !timerRef.current) {
      timerRef.current = setInterval(poll, 1000);
    } else if (!running && timerRef.current) {
      clearInterval(timerRef.current);
      timerRef.current = null;
    }
  }, [running, poll]);

  return jobs;
}
