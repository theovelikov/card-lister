import { loadSetting, saveSetting } from "@/lib/localStorage";

describe("localStorage helpers", () => {
  beforeEach(() => {
    localStorage.clear();
  });

  describe("loadSetting", () => {
    it("returns stored value when present", () => {
      localStorage.setItem("pokemon-lister-ui-theme", JSON.stringify("dark"));
      expect(loadSetting("theme", "light")).toBe("dark");
    });

    it("returns fallback when key is missing", () => {
      expect(loadSetting("nonexistent", "default-value")).toBe("default-value");
    });

    it("returns fallback when stored value is corrupt JSON", () => {
      localStorage.setItem("pokemon-lister-ui-broken", "{bad json");
      expect(loadSetting("broken", 42)).toBe(42);
    });

    it("handles stored objects", () => {
      const obj = { a: 1, b: "two" };
      localStorage.setItem("pokemon-lister-ui-obj", JSON.stringify(obj));
      expect(loadSetting("obj", {})).toEqual(obj);
    });
  });

  describe("saveSetting", () => {
    it("stores JSON string with correct prefix", () => {
      saveSetting("color", "blue");
      const raw = localStorage.getItem("pokemon-lister-ui-color");
      expect(raw).toBe(JSON.stringify("blue"));
    });
  });
});
