import { AppInfoHarness } from "@/__tests__/AppInfoHarness";
import { jsonResponse, makeAppInfo, mockApi } from "@/__tests__/mockApi";
import { LimitedModeBanner } from "@/components/setup/LimitedModeBanner";
import { SetupFlow } from "@/components/setup/SetupFlow";
import type { AppInfo, CardDbStatus } from "@/types";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useSetupGate } from "./useSetupGate";

const MB = 1_000_000;
const NOT_INSTALLED: AppInfo["card_db"] = { installed: false, card_count: 0, version: null, size_bytes: 0 };

function status(state: CardDbStatus["state"], done = 0): CardDbStatus {
  return { state, bytes_done: done * MB, bytes_total: 100 * MB, error: null };
}

function Gate() {
  const setup = useSetupGate();
  return (
    <>
      {setup.showSetup && <SetupFlow onDismiss={setup.dismiss} onFinish={setup.finish} />}
      {setup.showBanner && <LimitedModeBanner onResume={setup.resume} />}
    </>
  );
}

function renderGate() {
  render(
    <AppInfoHarness>
      <Gate />
    </AppInfoHarness>
  );
}

function infoCalls(fetchMock: ReturnType<typeof mockApi>) {
  return fetchMock.mock.calls.filter(([url]) => url.startsWith("/api/app/info")).length;
}

beforeEach(() => {
  localStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("setup gate", () => {
  it("stays on the eBay step and keeps polling after the card database lands", async () => {
    const user = userEvent.setup();
    const state = { installed: false, connected: false };
    const fetchMock = mockApi({
      "GET /api/app/info": () =>
        jsonResponse(
          makeAppInfo({
            card_db: { ...NOT_INSTALLED, installed: state.installed },
            ebay: { configured: true, connected: state.connected, broker_available: true, mode: "broker" },
          })
        ),
      "GET /api/app/card-db/status": () => jsonResponse(status("done", 100)),
      "GET /api/auth/ebay/login": () => jsonResponse({ auth_url: "https://broker.example/ebay/login" }),
      "GET /api/auth/ebay/status": () => jsonResponse({ connected: true, username: "cardseller", sandbox: false }),
    });
    renderGate();

    await user.click(await screen.findByRole("button", { name: /get started/i }));
    await user.click(await screen.findByRole("button", { name: /next/i }));
    await user.click(await screen.findByRole("button", { name: /next/i }));
    const signIn = await screen.findByRole("link", { name: /sign in with ebay/i });
    signIn.addEventListener("click", (e) => e.preventDefault());
    state.installed = true;
    const before = infoCalls(fetchMock);
    await user.click(signIn);

    await waitFor(() => expect(infoCalls(fetchMock)).toBeGreaterThanOrEqual(before + 2), { timeout: 5000 });
    expect(screen.getByText("Card Lister setup")).toBeInTheDocument();

    state.connected = true;
    expect(await screen.findByText("Connected as cardseller", {}, { timeout: 3000 })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /finish/i })).toBeInTheDocument();
  }, 12_000);

  it("refreshes app info on skip so a finished install leaves no limited-mode banner", async () => {
    const user = userEvent.setup();
    let installed = false;
    mockApi({
      "GET /api/app/info": () => jsonResponse(makeAppInfo({ card_db: { ...NOT_INSTALLED, installed } })),
      "GET /api/app/card-db/status": () => jsonResponse(status("done", 100)),
    });
    renderGate();

    await screen.findByRole("button", { name: /get started/i });
    installed = true;
    await user.click(screen.getByRole("button", { name: /skip setup for now/i }));

    await waitFor(() => expect(screen.queryByText("Card Lister setup")).not.toBeInTheDocument());
    expect(screen.queryByText(/limited mode/i)).not.toBeInTheDocument();
  });

  it("clears the banner when a background download finishes after skipping", async () => {
    const user = userEvent.setup();
    let installed = false;
    const statuses = [status("downloading", 10), status("downloading", 10), status("downloading", 50)];
    mockApi({
      "GET /api/app/info": () => jsonResponse(makeAppInfo({ card_db: { ...NOT_INSTALLED, installed } })),
      "GET /api/app/card-db/status": () => {
        const next = statuses.shift();
        if (next) return jsonResponse(next);
        installed = true;
        return jsonResponse(status("done", 100));
      },
    });
    renderGate();

    await user.click(await screen.findByRole("button", { name: /skip setup for now/i }));
    expect(await screen.findByText(/still downloading/i)).toBeInTheDocument();

    await waitFor(() => expect(screen.queryByText(/limited mode/i)).not.toBeInTheDocument(), { timeout: 4000 });
  }, 8000);
});
