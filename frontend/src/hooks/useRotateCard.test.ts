import { makeCardEntry } from "@/__tests__/fixtures/cards";
import { act, renderHook } from "@testing-library/react";
import { useRotateCard } from "./useRotateCard";

vi.mock("@/lib/sessionStorage", () => ({
  rotateStoredPreview: vi.fn(),
  storeCardFullPreview: vi.fn(),
  isServerHostedScan: (preview?: string | null) => !!preview?.startsWith("/uploads/"),
}));

vi.mock("@/lib/imageUtils", () => ({
  rotateImage: vi.fn(),
}));

import { rotateImage } from "@/lib/imageUtils";
import { rotateStoredPreview, storeCardFullPreview } from "@/lib/sessionStorage";

const mockRotateStored = vi.mocked(rotateStoredPreview);
const mockStoreFullPreview = vi.mocked(storeCardFullPreview);
const mockRotateImage = vi.mocked(rotateImage);

beforeEach(() => {
  vi.clearAllMocks();
  mockRotateImage.mockResolvedValue({
    file: new File([""], "rotated.jpg", { type: "image/jpeg" }),
    url: "blob:rotated",
  });
  mockStoreFullPreview.mockResolvedValue(undefined);
});

describe("server-hosted scans", () => {
  const scanPath = "/uploads/watcher/w1/Box7-16/img_0019.png";

  it("rotates on the server and leaves the full-res path in place", async () => {
    mockRotateStored.mockResolvedValue(`${scanPath}?v=42`);
    const card = makeCardEntry({ id: "c1", preview: scanPath });
    const dispatch = vi.fn();
    const onRotated = vi.fn();

    const { result } = renderHook(() => useRotateCard({ cards: [card], dispatch, onRotated }));
    await act(() => result.current("c1", "front"));

    expect(mockRotateStored).toHaveBeenCalledWith(scanPath);
    // Rotating in the browser is what downsized the preview to a thumbnail
    expect(mockRotateImage).not.toHaveBeenCalled();
    expect(dispatch).not.toHaveBeenCalled();
    // Display url is cache-busted; the stored preview keeps pointing at the original
    expect(onRotated).toHaveBeenCalledWith("c1", "front", `${scanPath}?v=42`, scanPath);
  });

  it("ignores a source override so it never rotates a cached copy instead", async () => {
    mockRotateStored.mockResolvedValue(`${scanPath}?v=1`);
    const card = makeCardEntry({ id: "c1", preview: scanPath });

    const { result } = renderHook(() =>
      useRotateCard({
        cards: [card],
        dispatch: vi.fn(),
        getSourceOverride: () => "blob:local-copy",
      })
    );
    await act(() => result.current("c1", "front"));

    expect(mockRotateStored).toHaveBeenCalledWith(scanPath);
  });

  it("leaves the card untouched when the server rotation fails", async () => {
    mockRotateStored.mockRejectedValue(new Error("boom"));
    const dispatch = vi.fn();
    const onRotated = vi.fn();

    const { result } = renderHook(() =>
      useRotateCard({ cards: [makeCardEntry({ id: "c1", preview: scanPath })], dispatch, onRotated })
    );
    await act(() => result.current("c1", "front"));

    expect(dispatch).not.toHaveBeenCalled();
    expect(onRotated).not.toHaveBeenCalled();
  });

  it("rotates the back scan by its own path", async () => {
    const backPath = "/uploads/watcher/w1/Box7-16/img_0020.png";
    mockRotateStored.mockResolvedValue(`${backPath}?v=7`);
    const card = makeCardEntry({ id: "c1", preview: "/uploads/a.png", backPreview: backPath });

    const { result } = renderHook(() => useRotateCard({ cards: [card], dispatch: vi.fn() }));
    await act(() => result.current("c1", "back"));

    expect(mockRotateStored).toHaveBeenCalledWith(backPath);
  });
});

describe("browser-held scans", () => {
  it("still rotates locally and updates the card", async () => {
    const card = makeCardEntry({ id: "c1", preview: "blob:original" });
    const dispatch = vi.fn();
    const onRotated = vi.fn();

    const { result } = renderHook(() => useRotateCard({ cards: [card], dispatch, onRotated }));
    await act(() => result.current("c1", "front"));

    expect(mockRotateStored).not.toHaveBeenCalled();
    expect(dispatch).toHaveBeenCalledWith(
      expect.objectContaining({
        type: "UPDATE_CARD",
        id: "c1",
        updates: expect.objectContaining({ preview: "blob:rotated" }),
      })
    );
    expect(onRotated).toHaveBeenCalledWith("c1", "front", "blob:rotated", "blob:rotated");
  });

  // The next rescan reads the full-res copy in preference to the preview, so a
  // rotation that only moved the preview would re-identify the old orientation.
  it("writes the rotated image through to the full-res store", async () => {
    const card = makeCardEntry({ id: "c1", preview: "blob:original", backPreview: "blob:back" });
    const { result } = renderHook(() => useRotateCard({ cards: [card], dispatch: vi.fn() }));

    await act(() => result.current("c1", "front"));
    expect(mockStoreFullPreview).toHaveBeenCalledWith("c1", expect.any(File));

    await act(() => result.current("c1", "back"));
    expect(mockStoreFullPreview).toHaveBeenLastCalledWith("c1_back", expect.any(File));
  });
});
