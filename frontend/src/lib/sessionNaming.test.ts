import { autoSessionName } from "@/lib/sessionNaming";

describe("autoSessionName", () => {
  it("names a chaos-sorted session after the storage run it fills", () => {
    expect(autoSessionName({ label: "MTG1", startNumber: 1 }, true, 139)).toBe("MTG1 #1-139");
    expect(autoSessionName({ label: "MTG1", startNumber: 140 }, true, 60)).toBe("MTG1 #140-199");
  });

  it("drops the range for a single card, and before the count is known", () => {
    expect(autoSessionName({ label: "Box8", startNumber: 12 }, true, 1)).toBe("Box8 #12");
    expect(autoSessionName({ label: "Box8", startNumber: 12 }, true)).toBe("Box8 #12");
  });

  it("falls back to the date when there is no location to name it after", () => {
    const dated = /^[A-Za-z]{3,} \d{1,2} \d{1,2}:\d{2}/;
    expect(autoSessionName(null, true, 10)).toMatch(dated);
    // Chaos sort off means no storage slots get assigned, so the run isn't real.
    expect(autoSessionName({ label: "MTG1", startNumber: 1 }, false, 10)).toMatch(dated);
  });
});
