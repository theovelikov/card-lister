import { AppInfoHarness } from "@/__tests__/AppInfoHarness";
import { jsonResponse, makeAppInfo, mockApi } from "@/__tests__/mockApi";
import type { CardDbStatus } from "@/types";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SetupFlow } from "./SetupFlow";

const MB = 1_000_000;

function status(state: CardDbStatus["state"], done: number, error: string | null = null): CardDbStatus {
  return { state, bytes_done: done * MB, bytes_total: 100 * MB, error };
}

function setup(statusQueue: CardDbStatus[]) {
  const installs: CardDbStatus[] = [status("downloading", 0), status("downloading", 0)];
  const fetchMock = mockApi({
    "GET /api/app/info": () =>
      jsonResponse(makeAppInfo({ card_db: { installed: false, card_count: 0, version: null, size_bytes: 0 } })),
    "GET /api/app/card-db/status": () => jsonResponse(statusQueue.shift() ?? status("idle", 0)),
    "POST /api/app/card-db/install": () => jsonResponse(installs.shift()),
  });
  const onDismiss = vi.fn();
  const onFinish = vi.fn();
  render(
    <AppInfoHarness>
      <SetupFlow onDismiss={onDismiss} onFinish={onFinish} />
    </AppInfoHarness>
  );
  return { fetchMock, onDismiss, onFinish };
}

function installCalls(fetchMock: ReturnType<typeof mockApi>) {
  return fetchMock.mock.calls.filter(([, init]) => init?.method === "POST").length;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("SetupFlow", () => {
  it("shows the data folder and promises local storage on the welcome step", async () => {
    setup([]);
    expect(await screen.findByText("/Users/me/Documents/Card Lister")).toBeInTheDocument();
    expect(screen.getByText("Everything stays on your computer")).toBeInTheDocument();
  });

  it("shows download progress in MB, then lets the user retry after an error", async () => {
    const user = userEvent.setup();
    const { fetchMock } = setup([
      status("idle", 0),
      status("downloading", 25),
      status("error", 40, "Checksum did not match"),
      status("downloading", 60),
      status("done", 100),
    ]);

    await user.click(await screen.findByRole("button", { name: /get started/i }));
    await user.click(screen.getByRole("button", { name: /download card database/i }));

    expect(await screen.findByText("25.0 MB of 100.0 MB", {}, { timeout: 2500 })).toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "25");

    expect(await screen.findByText("Checksum did not match", {}, { timeout: 2500 })).toBeInTheDocument();
    expect(installCalls(fetchMock)).toBe(1);

    await user.click(screen.getByRole("button", { name: /try again/i }));
    expect(installCalls(fetchMock)).toBe(2);

    expect(await screen.findByText("60.0 MB of 100.0 MB", {}, { timeout: 2500 })).toBeInTheDocument();
    expect(await screen.findByText("Card database installed.", {}, { timeout: 2500 })).toBeInTheDocument();
    expect(screen.queryByText("Checksum did not match")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /next/i })).toBeEnabled();
  }, 10_000);

  it("shows per-OS install steps when Tesseract is missing", async () => {
    const user = userEvent.setup();
    mockApi({
      "GET /api/app/info": () =>
        jsonResponse(
          makeAppInfo({
            card_db: { installed: false, card_count: 0, version: null, size_bytes: 0 },
            tesseract: { available: false, version: null, path: null },
          })
        ),
      "GET /api/app/card-db/status": () => jsonResponse(status("done", 100)),
    });
    render(
      <AppInfoHarness>
        <SetupFlow onDismiss={vi.fn()} onFinish={vi.fn()} />
      </AppInfoHarness>
    );
    await user.click(await screen.findByRole("button", { name: /get started/i }));
    await user.click(await screen.findByRole("button", { name: /next/i }));
    expect(screen.getByText("brew install tesseract")).toBeInTheDocument();
    expect(screen.getByText("sudo apt install tesseract-ocr")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /re-check/i })).toBeInTheDocument();
  });

  it("offers one-click eBay sign-in on the last step when the broker is available", async () => {
    const user = userEvent.setup();
    mockApi({
      "GET /api/app/info": () =>
        jsonResponse(
          makeAppInfo({ ebay: { configured: false, connected: false, broker_available: true, mode: "broker" } })
        ),
      "GET /api/app/card-db/status": () => jsonResponse(status("done", 100)),
      "GET /api/auth/ebay/login": () => jsonResponse({ auth_url: "https://broker.example/ebay/login?port=1&state=s" }),
    });
    render(
      <AppInfoHarness>
        <SetupFlow onDismiss={vi.fn()} onFinish={vi.fn()} />
      </AppInfoHarness>
    );
    await user.click(await screen.findByRole("button", { name: /get started/i }));
    await user.click(await screen.findByRole("button", { name: /next/i }));
    await user.click(await screen.findByRole("button", { name: /next/i }));
    expect(await screen.findByRole("link", { name: /sign in with ebay/i }, { timeout: 4000 })).toHaveAttribute(
      "href",
      "https://broker.example/ebay/login?port=1&state=s"
    );
    expect(screen.queryByText("Client ID (App ID)")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /advanced: use your own ebay developer keys/i })).toBeInTheDocument();
  });

  it("can be skipped from any step", async () => {
    const user = userEvent.setup();
    const { onDismiss } = setup([]);
    await user.click(await screen.findByRole("button", { name: /skip setup for now/i }));
    expect(onDismiss).toHaveBeenCalled();
  });
});
