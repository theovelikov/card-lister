import { AppInfoHarness } from "@/__tests__/AppInfoHarness";
import emptyDashboard from "@/__tests__/fixtures/emptyPerformanceDashboard.json";
import { jsonResponse, makeAppInfo, mockApi } from "@/__tests__/mockApi";
import { render, screen } from "@testing-library/react";
import { PerformanceView } from "./PerformanceView";

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

function renderOverview(devMode: boolean) {
  mockApi({
    "GET /api/app/info": () => jsonResponse(makeAppInfo({ dev_mode: devMode })),
    "GET /api/inventory/analytics/cached": () => jsonResponse(emptyDashboard),
    "GET /api/inventory/analytics": () => jsonResponse(emptyDashboard),
  });
  render(
    <AppInfoHarness>
      <PerformanceView visible />
    </AppInfoHarness>
  );
}

describe("PerformanceView overview", () => {
  it("leaves out the owner's sales-slump write-up when developer mode is off", async () => {
    renderOverview(false);
    expect(await screen.findByText("Traffic over time")).toBeInTheDocument();
    expect(screen.queryByText(/Why sales swing/)).not.toBeInTheDocument();
  });

  it("shows the sales-slump write-up in developer mode", async () => {
    renderOverview(true);
    expect(await screen.findByText(/Why sales swing/)).toBeInTheDocument();
  });
});
