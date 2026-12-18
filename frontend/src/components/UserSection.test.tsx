import { AppInfoHarness } from "@/__tests__/AppInfoHarness";
import { jsonResponse, makeAppInfo, mockApi } from "@/__tests__/mockApi";
import { AuthProvider } from "@/hooks/useAuth";
import { act, render, screen } from "@testing-library/react";
import { OverlayPicker } from "./OverlayPicker";
import { UserSection } from "./UserSection";

afterEach(() => {
  vi.unstubAllGlobals();
});

async function renderFooter(devMode: boolean) {
  mockApi({ "GET /api/app/info": () => jsonResponse(makeAppInfo({ dev_mode: devMode })) });
  render(
    <AppInfoHarness>
      <AuthProvider>
        <UserSection />
        <OverlayPicker />
      </AuthProvider>
    </AppInfoHarness>
  );
  await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
}

describe("sidebar footer", () => {
  it("shows no placeholder user or bare None when developer mode is off", async () => {
    await renderFooter(false);
    expect(screen.queryByText("Developer")).not.toBeInTheDocument();
    expect(screen.queryByText("None")).not.toBeInTheDocument();
    expect(screen.getByText("Background")).toBeInTheDocument();
  });

  it("keeps the developer footer unchanged in developer mode", async () => {
    await renderFooter(true);
    expect(screen.getByText("Developer")).toBeInTheDocument();
    expect(screen.getByText("None")).toBeInTheDocument();
  });
});
