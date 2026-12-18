import { describe, expect, it } from "vitest";
import { DEFAULT_SETTINGS, withSettingsDefaults } from "./ebay";

describe("withSettingsDefaults", () => {
  it("moves the old Pokemon-only default title onto the {brand} token", () => {
    const saved = { title_template: "Pokemon {name} {card_number} {set_name} {rarity} {finish} {condition} TCG" };
    expect(withSettingsDefaults(saved).title_template).toBe(
      "{brand} {name} {card_number} {set_name} {rarity} {finish} {condition} TCG"
    );
  });

  it("keeps a custom title and upgrades the old {number} token", () => {
    expect(withSettingsDefaults({ title_template: "Pokemon {name} {number} Fast" }).title_template).toBe(
      "Pokemon {name} {card_number} Fast"
    );
  });

  it("fills missing fields from the defaults", () => {
    expect(withSettingsDefaults({ floor_price: 3 })).toEqual({ ...DEFAULT_SETTINGS, floor_price: 3 });
  });
});
