import { describe, expect, it } from "vitest";
import { scanFileName } from "./scanName";

describe("scanFileName", () => {
  it("drops the upload index the server adds to every stored scan", () => {
    expect(scanFileName("/uploads/sessions/u/session-1/raw/000000__bad.jpg")).toBe("bad.jpg");
    expect(scanFileName("/uploads/sessions/u/session-1/000123__IMG_0042.HEIC?v=17")).toBe("IMG_0042.HEIC");
  });

  it("keeps names that never had an index", () => {
    expect(scanFileName("/uploads/watcher/w0/box/Scan%201.png")).toBe("Scan 1.png");
  });

  it("has no name for in-memory previews", () => {
    expect(scanFileName("blob:http://localhost/abc")).toBeNull();
    expect(scanFileName(undefined)).toBeNull();
  });
});
