import "@testing-library/jest-dom/vitest";
import "fake-indexeddb/auto";

// Mock window.matchMedia (needed by useTheme and the responsive layouts).
//
// `min-width` queries report as matching so components render their desktop
// layout, which is what the suite asserts against. Everything else — notably
// `prefers-color-scheme: dark` — keeps reporting false, so useTheme's
// system-theme default is unchanged.
Object.defineProperty(window, "matchMedia", {
  writable: true,
  value: vi.fn().mockImplementation((query: string) => ({
    matches: query.includes("min-width"),
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(),
  })),
});

// Mock URL.createObjectURL / revokeObjectURL
URL.createObjectURL = vi.fn(() => "blob:mock-url");
URL.revokeObjectURL = vi.fn();

// Mock createImageBitmap
globalThis.createImageBitmap = vi.fn().mockResolvedValue({
  width: 100,
  height: 150,
  close: vi.fn(),
});

// Mock canvas
HTMLCanvasElement.prototype.getContext = vi.fn().mockReturnValue({
  drawImage: vi.fn(),
  getImageData: vi.fn().mockReturnValue({
    data: new Uint8ClampedArray(4),
  }),
});
HTMLCanvasElement.prototype.toDataURL = vi.fn().mockReturnValue("data:image/jpeg;base64,mock");
HTMLCanvasElement.prototype.toBlob = vi.fn((cb: BlobCallback) => cb(new Blob(["mock"])));
