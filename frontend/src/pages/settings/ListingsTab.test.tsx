import { DEFAULT_SETTINGS, type EbayExportSettings } from "@/types";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { MemoryRouter, Outlet, Route, Routes } from "react-router-dom";
import ListingsTab from "./ListingsTab";

function Harness({ initial, onUpdate }: { initial: EbayExportSettings; onUpdate: (s: EbayExportSettings) => void }) {
  const [s, setS] = useState(initial);
  const update = (u: Partial<EbayExportSettings>) => {
    const next = { ...s, ...u };
    setS(next);
    onUpdate(next);
  };
  return (
    <MemoryRouter>
      <Routes>
        <Route element={<Outlet context={{ s, update }} />}>
          <Route path="/" element={<ListingsTab />} />
        </Route>
      </Routes>
    </MemoryRouter>
  );
}

describe("Listings settings tab", () => {
  it("edits the item location and ZIP that new eBay listings ship from", async () => {
    const user = userEvent.setup();
    const onUpdate = vi.fn();
    render(<Harness initial={DEFAULT_SETTINGS} onUpdate={onUpdate} />);

    await user.type(screen.getByLabelText(/city, state/i), "Springfield, IL");
    await user.type(screen.getByLabelText(/zip \/ postal code/i), "62701");

    expect(onUpdate).toHaveBeenLastCalledWith(
      expect.objectContaining({ item_location: "Springfield, IL", item_postal_code: "62701" })
    );
  });

  it("shows a saved location", () => {
    render(
      <Harness
        initial={{ ...DEFAULT_SETTINGS, item_location: "Austin, TX", item_postal_code: "73301" }}
        onUpdate={vi.fn()}
      />
    );
    expect(screen.getByLabelText(/city, state/i)).toHaveValue("Austin, TX");
    expect(screen.getByLabelText(/zip \/ postal code/i)).toHaveValue("73301");
  });
});
