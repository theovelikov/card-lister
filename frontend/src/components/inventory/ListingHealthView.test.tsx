import { AppInfoHarness } from "@/__tests__/AppInfoHarness";
import { jsonResponse, makeAppInfo, mockApi } from "@/__tests__/mockApi";
import { act, render, screen } from "@testing-library/react";
import { ListingHealthView } from "./ListingHealthView";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("ListingHealthView sub-tabs", () => {
  it("offers Aspect Audit before any audit has run", async () => {
    mockApi({
      "GET /api/app/info": () => jsonResponse(makeAppInfo({ dev_mode: false })),
      "GET /api/inventory/aspect-audit/cached": () =>
        jsonResponse({ total_checked: 0, total_mismatched: 0, scanned_at: null, items: [] }),
    });
    render(
      <AppInfoHarness>
        <ListingHealthView />
      </AppInfoHarness>
    );
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(screen.getByRole("button", { name: "Aspect Audit" })).toBeInTheDocument();
  });
});
