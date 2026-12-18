import { jsonResponse, mockApi } from "@/__tests__/mockApi";
import { DEFAULT_SETTINGS, type EbayBusinessPolicies, type EbayExportSettings } from "@/types";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { MemoryRouter, Outlet, Route, Routes } from "react-router-dom";
import BusinessPoliciesTab from "./BusinessPoliciesTab";

const POLICY = { id: "p1", name: "Standard", description: "" };
const NO_LOCATIONS: EbayBusinessPolicies = {
  fulfillment_policies: [POLICY],
  payment_policies: [POLICY],
  return_policies: [POLICY],
  inventory_locations: [],
  fetched_at: null,
};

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
          <Route path="/" element={<BusinessPoliciesTab />} />
        </Route>
      </Routes>
    </MemoryRouter>
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("Business policies tab", () => {
  it("creates an eBay location from the item location and picks it", async () => {
    const user = userEvent.setup();
    const onUpdate = vi.fn();
    const fetchMock = mockApi({
      "GET /api/auth/ebay/policies": () => jsonResponse(NO_LOCATIONS),
      "POST /api/auth/ebay/locations/default": () =>
        jsonResponse({
          ...NO_LOCATIONS,
          inventory_locations: [{ id: "cardlister-default", name: "Card Lister", description: "Springfield, IL" }],
          merchant_location_key: "cardlister-default",
        }),
    });
    render(
      <Harness
        initial={{ ...DEFAULT_SETTINGS, item_location: "Springfield, IL", item_postal_code: "62701" }}
        onUpdate={onUpdate}
      />
    );

    await user.click(await screen.findByRole("button", { name: /create location for springfield, il 62701/i }));

    expect(onUpdate).toHaveBeenLastCalledWith(expect.objectContaining({ merchant_location_key: "cardlister-default" }));
    expect(await screen.findByText("Card Lister (Springfield, IL)")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /create location/i })).not.toBeInTheDocument();
    const create = fetchMock.mock.calls.find(([url]) => url.endsWith("/auth/ebay/locations/default"));
    expect(create?.[1]?.body).toBe(JSON.stringify({ item_location: "Springfield, IL", item_postal_code: "62701" }));
  });

  it("asks for a ZIP code before it can create a location", async () => {
    mockApi({ "GET /api/auth/ebay/policies": () => jsonResponse(NO_LOCATIONS) });
    render(<Harness initial={DEFAULT_SETTINGS} onUpdate={vi.fn()} />);

    expect(await screen.findByText(/add your city and zip code/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /listings → item location/i })).toHaveAttribute(
      "href",
      "/settings/listings"
    );
    expect(screen.queryByRole("button", { name: /create location/i })).not.toBeInTheDocument();
  });

  it("shows eBay's reason when the location can't be created", async () => {
    const user = userEvent.setup();
    mockApi({
      "GET /api/auth/ebay/policies": () => jsonResponse(NO_LOCATIONS),
      "POST /api/auth/ebay/locations/default": () =>
        jsonResponse({ detail: "eBay could not create your inventory location: Invalid postal code" }, 502),
    });
    render(<Harness initial={{ ...DEFAULT_SETTINGS, item_postal_code: "00000" }} onUpdate={vi.fn()} />);

    await user.click(await screen.findByRole("button", { name: /create location for 00000/i }));

    expect(await screen.findByText(/invalid postal code/i)).toBeInTheDocument();
  });

  it("shows the connect panel when eBay is not signed in", async () => {
    mockApi({
      "GET /api/auth/ebay/policies": () => jsonResponse({ detail: "Not connected to eBay" }, 401),
    });
    render(<Harness initial={DEFAULT_SETTINGS} onUpdate={vi.fn()} />);

    expect(await screen.findByText("eBay account not connected")).toBeInTheDocument();
    expect(screen.queryByText("Not connected to eBay")).not.toBeInTheDocument();
  });
});
