import { useSessionIngestStatus } from "@/hooks/useSessionIngestStatus";
import type { Session, SessionProgress } from "@/types";
import { act, renderHook } from "@testing-library/react";

const dispatch = vi.fn();
vi.mock("@/hooks/useAppState", () => ({
  useAppState: () => ({ dispatch }),
}));

const getIngestProgress = vi.fn();
const getSession = vi.fn();
vi.mock("@/lib/sessionStorage", () => ({
  getIngestProgress: (...args: unknown[]) => getIngestProgress(...args),
  getSession: (...args: unknown[]) => getSession(...args),
  deserializeCards: vi.fn(async (cards: unknown[]) => cards),
}));

function progress(over: Partial<SessionProgress> = {}): SessionProgress {
  return { status: "identifying", total: 4, identified: 0, errored: 0, pending: 4, ...over };
}

function session(over: Partial<Session> = {}): Session {
  return { id: "s1", cards: [], status: "identifying", ...over } as Session;
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.useFakeTimers();
  getSession.mockResolvedValue(session());
});

afterEach(() => {
  vi.useRealTimers();
});

/** Let the poll's awaits settle between fake-timer ticks. */
async function tick(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

describe("useSessionIngestStatus", () => {
  it("does not poll at all when disabled", async () => {
    renderHook(() => useSessionIngestStatus("s1", false));
    await tick(5000);
    expect(getIngestProgress).not.toHaveBeenCalled();
  });

  it("stops polling once the session is no longer identifying", async () => {
    getIngestProgress.mockResolvedValue(progress({ status: "ready", identified: 4, pending: 0 }));
    getSession.mockResolvedValue(session({ status: "ready" }));

    const { rerender } = renderHook(({ on }) => useSessionIngestStatus("s1", on), {
      initialProps: { on: true },
    });
    await tick(0);

    // The caller stops polling off the merged status, exactly as ReviewPage does.
    rerender({ on: false });
    const callsAfterSettle = getIngestProgress.mock.calls.length;
    await tick(6000);
    expect(getIngestProgress.mock.calls.length).toBe(callsAfterSettle);
  });

  it("merges the final state even when the counts never moved", async () => {
    // The last slice can land between two polls, so the poll that observes
    // "ready" may see identical counts. Skipping that merge would leave the
    // client stuck as identifying — with saving suppressed.
    getIngestProgress.mockResolvedValueOnce(progress({ identified: 4, pending: 0 }));
    getIngestProgress.mockResolvedValue(progress({ status: "ready", identified: 4, pending: 0 }));

    renderHook(() => useSessionIngestStatus("s1", true));
    await tick(0);
    dispatch.mockClear();
    // The blob read that follows the settled status carries "ready" too — both
    // come off the same row.
    getSession.mockResolvedValue(session({ status: "ready" }));

    await tick(1600);

    expect(dispatch).toHaveBeenCalledWith(expect.objectContaining({ type: "MERGE_SESSION_CARDS", status: "ready" }));
  });

  it("does not refetch the session blob while the counts are unchanged", async () => {
    getIngestProgress.mockResolvedValue(progress({ identified: 2, pending: 2 }));

    renderHook(() => useSessionIngestStatus("s1", true));
    await tick(0);
    expect(getSession).toHaveBeenCalledTimes(1);

    await tick(9000);
    expect(getIngestProgress.mock.calls.length).toBeGreaterThan(3);
    expect(getSession).toHaveBeenCalledTimes(1);
  });
});
