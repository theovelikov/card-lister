import { AppInfoHarness } from "@/__tests__/AppInfoHarness";
import { jsonResponse, makeAppInfo, mockApi } from "@/__tests__/mockApi";
import MorePage from "@/pages/MorePage";
import { act, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { SidebarNav } from "./SidebarNav";

vi.mock("@/components/UserSection", () => ({ UserSection: () => null }));
vi.mock("@/components/ThemePicker", () => ({ ThemePicker: () => null }));
vi.mock("@/pages/optionalPages", () => ({ RestockPage: () => null }));

function renderWithInfo(ui: ReactNode) {
  return render(<AppInfoHarness>{ui}</AppInfoHarness>);
}

async function settle() {
  await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("developer mode navigation", () => {
  it("hides Restock from the sidebar when developer mode is off", async () => {
    mockApi({ "GET /api/app/info": () => jsonResponse(makeAppInfo({ dev_mode: false })) });
    renderWithInfo(<SidebarNav sidebarOpen />);
    await settle();
    expect(screen.getByText("Upload")).toBeInTheDocument();
    expect(screen.queryByText("Restock")).not.toBeInTheDocument();
    expect(screen.getByText("Card Kingdom")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Lookup" })).toHaveAttribute("href", "/lookup");
  });

  it("shows Restock in the sidebar when developer mode is on", async () => {
    mockApi({ "GET /api/app/info": () => jsonResponse(makeAppInfo({ dev_mode: true })) });
    renderWithInfo(<SidebarNav sidebarOpen />);
    expect(await screen.findByText("Restock")).toBeInTheDocument();
  });

  it("treats a backend without /api/app/info as developer mode so nothing disappears", async () => {
    mockApi({});
    renderWithInfo(<SidebarNav sidebarOpen />);
    expect(await screen.findByText("Restock")).toBeInTheDocument();
  });

  it("hides Listing credits and ShipCover claims on the More page when developer mode is off", async () => {
    mockApi({ "GET /api/app/info": () => jsonResponse(makeAppInfo({ dev_mode: false })) });
    renderWithInfo(<MorePage />);
    await settle();
    expect(screen.getByText("Listing health")).toBeInTheDocument();
    expect(screen.queryByText("Listing credits")).not.toBeInTheDocument();
    expect(screen.queryByText("ShipCover claims")).not.toBeInTheDocument();
  });

  it("shows Listing credits and ShipCover claims on the More page when developer mode is on", async () => {
    mockApi({ "GET /api/app/info": () => jsonResponse(makeAppInfo({ dev_mode: true })) });
    renderWithInfo(<MorePage />);
    expect(await screen.findByText("Listing credits")).toBeInTheDocument();
    expect(screen.getByText("ShipCover claims")).toBeInTheDocument();
  });
  it("hides Notifications and never polls them when developer mode is off", async () => {
    const fetchMock = mockApi({ "GET /api/app/info": () => jsonResponse(makeAppInfo({ dev_mode: false })) });
    renderWithInfo(
      <>
        <SidebarNav sidebarOpen />
        <MorePage />
      </>
    );
    await settle();
    expect(screen.queryByText("Notifications")).not.toBeInTheDocument();
    const paths = fetchMock.mock.calls.map(([url]) => String(url));
    expect(paths.some((url) => url.includes("/api/notifications"))).toBe(false);
  });

  it("shows Notifications with its unread badge in developer mode", async () => {
    mockApi({
      "GET /api/app/info": () => jsonResponse(makeAppInfo({ dev_mode: true })),
      "GET /api/notifications": () => jsonResponse({ notifications: [], unread_count: 3 }),
    });
    renderWithInfo(<SidebarNav sidebarOpen />);
    expect(await screen.findByText("Notifications")).toBeInTheDocument();
    expect(await screen.findByText("3")).toBeInTheDocument();
  });
});
