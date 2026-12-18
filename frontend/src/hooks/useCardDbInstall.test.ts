import { jsonResponse, mockApi } from "@/__tests__/mockApi";
import type { CardDbStatus } from "@/types";
import { act, renderHook } from "@testing-library/react";
import { MAX_POLL_FAILURES, useCardDbInstall } from "./useCardDbInstall";

const downloading: CardDbStatus = { state: "downloading", bytes_done: 10, bytes_total: 100, error: null };
const done: CardDbStatus = { state: "done", bytes_done: 100, bytes_total: 100, error: null };

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("useCardDbInstall", () => {
  it("retries a failed status check with backoff and recovers", async () => {
    const replies: Array<() => Response> = [
      () => jsonResponse(downloading),
      () => jsonResponse({ detail: "busy" }, 503),
      () => jsonResponse({ detail: "busy" }, 503),
      () => jsonResponse(done),
    ];
    mockApi({ "GET /api/app/card-db/status": () => (replies.shift() ?? (() => jsonResponse(done)))() });
    const onDone = vi.fn();
    const { result } = renderHook(() => useCardDbInstall(onDone));

    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(result.current.busy).toBe(true);

    await act(() => vi.advanceTimersByTimeAsync(1000 + 2000 + 4000));
    expect(result.current.error).toBeNull();
    expect(result.current.status?.state).toBe("done");
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it("gives up after repeated failures, shows an error and lets the user retry", async () => {
    let failing = true;
    const fetchMock = mockApi({
      "GET /api/app/card-db/status": () => {
        if (failing && fetchMock.mock.calls.length > 1) return jsonResponse({ detail: "offline" }, 503);
        return jsonResponse(downloading);
      },
      "POST /api/app/card-db/install": () => jsonResponse(downloading),
    });
    const { result } = renderHook(() => useCardDbInstall());

    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(result.current.busy).toBe(true);

    for (let i = 0; i < MAX_POLL_FAILURES; i += 1) {
      await act(() => vi.advanceTimersByTimeAsync(20_000));
    }
    expect(result.current.busy).toBe(false);
    expect(result.current.error).toMatch(/lost contact/i);

    failing = false;
    await act(() => result.current.start());
    expect(result.current.error).toBeNull();
    expect(result.current.busy).toBe(true);
  });
});
