import { useCardkingdomQueue } from "@/hooks/useCardkingdomQueue";
import { act, renderHook, waitFor } from "@testing-library/react";

const getCardkingdomQueue = vi.fn();

vi.mock("@/lib/api", () => ({
  getCardkingdomQueue: (...args: unknown[]) => getCardkingdomQueue(...args),
}));

function queueOf(entryIds: string[][]) {
  return {
    count: entryIds.length,
    total_quantity: entryIds.length,
    items: entryIds.map((ids, i) => ({ queue_key: `slot:MTG1#${i}`, item: { entryIds: ids } })),
  };
}

describe("useCardkingdomQueue", () => {
  beforeEach(() => vi.clearAllMocks());

  it("reports the scans the server says are queued", async () => {
    getCardkingdomQueue.mockResolvedValue(queueOf([["entry-a"], ["entry-b", "entry-c"]]));

    const { result } = renderHook(() => useCardkingdomQueue(true));

    await waitFor(() => expect(result.current.queuedEntryIds.size).toBe(3));
    expect(result.current.queuedEntryIds.has("entry-c")).toBe(true);
  });

  it("picks up a card taken back off the queue", async () => {
    getCardkingdomQueue.mockResolvedValue(queueOf([["entry-a"]]));
    const { result } = renderHook(() => useCardkingdomQueue(true));
    await waitFor(() => expect(result.current.queuedEntryIds.size).toBe(1));

    getCardkingdomQueue.mockResolvedValue(queueOf([]));
    await act(() => result.current.refreshCardkingdomQueue());

    expect(result.current.queuedEntryIds.size).toBe(0);
  });

  it("doesn't ask for the buylist queue on non-Magic sessions", async () => {
    const { result } = renderHook(() => useCardkingdomQueue(false));

    await waitFor(() => expect(result.current.queuedEntryIds.size).toBe(0));
    expect(getCardkingdomQueue).not.toHaveBeenCalled();
  });

  it("marks nothing when the queue can't be read", async () => {
    getCardkingdomQueue.mockRejectedValue(new Error("offline"));

    const { result } = renderHook(() => useCardkingdomQueue(true));

    await waitFor(() => expect(getCardkingdomQueue).toHaveBeenCalled());
    expect(result.current.queuedEntryIds.size).toBe(0);
  });
});
