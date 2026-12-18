import { AppInfoHarness } from "@/__tests__/AppInfoHarness";
import { jsonResponse, makeAppInfo, mockApi } from "@/__tests__/mockApi";
import type { AppInfo, EbayAuthStatus } from "@/types";
import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import EbayAccountTab from "./EbayAccountTab";

const LOGIN_URL = "https://broker.example/ebay/login?port=47615&state=abc";
const KEYS = { client_id: "", has_secret: false, ru_name: "", source: "none" };

function ebayInfo(ebay: Partial<AppInfo["ebay"]>): AppInfo {
  return makeAppInfo({ ebay: { configured: false, connected: false, broker_available: false, mode: "none", ...ebay } });
}

function renderTab(infos: AppInfo[], statuses: EbayAuthStatus[], extra: Parameters<typeof mockApi>[0] = {}) {
  const fetchMock = mockApi({
    "GET /api/app/info": () => jsonResponse(infos.length > 1 ? infos.shift() : infos[0]),
    "GET /api/auth/ebay/status": () => jsonResponse(statuses.length > 1 ? statuses.shift() : statuses[0]),
    "GET /api/auth/ebay/login": () => jsonResponse({ auth_url: LOGIN_URL }),
    "GET /api/app/ebay-keys": () => jsonResponse(KEYS),
    "POST /api/auth/ebay/exchange-code": () => jsonResponse({ connected: true, sandbox: false }),
    ...extra,
  });
  render(
    <AppInfoHarness>
      <EbayAccountTab />
    </AppInfoHarness>
  );
  return fetchMock;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("eBay account tab", () => {
  it("leads with Sign in with eBay when the broker is available and tucks own keys away", async () => {
    const user = userEvent.setup();
    renderTab([ebayInfo({ broker_available: true, mode: "broker" })], [{ connected: false, sandbox: true }]);

    const signIn = await screen.findByRole("link", { name: /sign in with ebay/i }, { timeout: 4000 });
    expect(signIn).toHaveAttribute("href", LOGIN_URL);
    expect(signIn).toHaveAttribute("target", "_blank");
    expect(screen.queryByText("Client ID (App ID)")).not.toBeInTheDocument();
    expect(screen.queryByRole("switch")).not.toBeInTheDocument();

    const advanced = screen.getByRole("button", { name: /advanced: use your own ebay developer keys/i });
    expect(advanced).toHaveAttribute("aria-expanded", "false");
    await user.click(advanced);
    expect(await screen.findByText("Client ID (App ID)")).toBeInTheDocument();
  });

  it("polls after the sign-in click and shows who is connected", async () => {
    const fetchMock = renderTab(
      [
        ebayInfo({ broker_available: true, mode: "broker" }),
        ebayInfo({ broker_available: true, mode: "broker" }),
        ebayInfo({ broker_available: true, mode: "broker", connected: true }),
      ],
      [
        { connected: false, sandbox: true },
        { connected: true, sandbox: false, username: "card_seller_1", has_refresh_token: true },
      ]
    );

    const signIn = await screen.findByRole("link", { name: /sign in with ebay/i }, { timeout: 4000 });
    fireEvent.click(signIn);
    expect(await screen.findByText(/finish signing in to ebay in your browser/i)).toBeInTheDocument();
    expect(await screen.findByText("Connected as card_seller_1", {}, { timeout: 6000 })).toBeInTheDocument();
    const logins = fetchMock.mock.calls.filter(([url]) => url.endsWith("/auth/ebay/login"));
    expect(logins.length).toBe(2);
  }, 10_000);

  it("accepts the pasted sign-in address when the redirect back fails", async () => {
    const user = userEvent.setup();
    const fetchMock = renderTab(
      [ebayInfo({ broker_available: true, mode: "broker" })],
      [
        { connected: false, sandbox: true },
        { connected: true, sandbox: false, username: "card_seller_1" },
      ]
    );
    const address = "http://127.0.0.1:47615/api/auth/ebay/broker-callback?code=v%5E1.1&state=abc";
    await user.click(await screen.findByRole("button", { name: /didn't come back/i }, { timeout: 4000 }));
    await user.type(screen.getByRole("textbox", { name: /sign-in address/i }), address);
    await user.click(screen.getByRole("button", { name: /^connect$/i }));
    expect(await screen.findByText("Connected as card_seller_1")).toBeInTheDocument();
    const exchange = fetchMock.mock.calls.find(([url]) => url.endsWith("/auth/ebay/exchange-code"));
    expect(exchange?.[1]?.body).toBe(JSON.stringify({ code: address }));
  });

  it("keeps the developer-keys form as the main path without a broker", async () => {
    renderTab([ebayInfo({})], [{ connected: false, sandbox: true }]);

    expect(await screen.findByText("Client ID (App ID)", {}, { timeout: 4000 })).toBeInTheDocument();
    expect(screen.getByText(/export your cards as a CSV file/i)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /sign in with ebay/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /advanced: use your own/i })).not.toBeInTheDocument();
  });

  it("needs a client secret before a first save", async () => {
    const user = userEvent.setup();
    renderTab([ebayInfo({})], [{ connected: false, sandbox: true }]);

    await user.type(await screen.findByPlaceholderText(/CardList-PRD/), "Me-CardList-PRD-1");
    await user.type(screen.getByPlaceholderText(/abcdef/), "Me-Me-CardLi-abcdef");
    const save = screen.getByRole("button", { name: /save keys/i });
    expect(save).toBeDisabled();

    await user.type(screen.getByPlaceholderText("Your Cert ID"), "PRD-secret");
    expect(save).toBeEnabled();
  });

  it("re-reads the eBay environment after saving production keys", async () => {
    const user = userEvent.setup();
    const saved = {
      client_id: "Me-CardList-PRD-1",
      has_secret: true,
      ru_name: "Me-Me-CardLi-abcdef",
      source: "settings",
    };
    const fetchMock = renderTab(
      [ebayInfo({}), ebayInfo({ configured: true, mode: "own_keys" })],
      [
        { connected: false, sandbox: true },
        { connected: false, sandbox: false },
      ],
      { "PUT /api/app/ebay-keys": () => jsonResponse(saved) }
    );

    expect(await screen.findByRole("switch", {}, { timeout: 4000 })).toHaveAttribute("aria-checked", "true");
    await user.type(await screen.findByPlaceholderText(/CardList-PRD/), saved.client_id);
    await user.type(screen.getByPlaceholderText("Your Cert ID"), "PRD-secret");
    await user.type(screen.getByPlaceholderText(/abcdef/), saved.ru_name);
    await user.click(screen.getByRole("button", { name: /save keys/i }));

    expect(await screen.findByText(/your real eBay store/i)).toBeInTheDocument();
    expect(screen.queryByRole("switch")).not.toBeInTheDocument();
    const statusCalls = fetchMock.mock.calls.filter(([url]) => url.endsWith("/auth/ebay/status"));
    expect(statusCalls.length).toBe(2);
  });

  it("hides the Sandbox switch from public users on Production", async () => {
    renderTab([ebayInfo({ configured: true, mode: "own_keys" })], [{ connected: false, sandbox: false }]);

    expect(await screen.findByText(/your real eBay store/i, {}, { timeout: 4000 })).toBeInTheDocument();
    expect(screen.queryByRole("switch")).not.toBeInTheDocument();
  });

  it("keeps the Sandbox switch in Developer mode", async () => {
    renderTab(
      [
        makeAppInfo({
          dev_mode: true,
          ebay: { configured: true, connected: false, broker_available: false, mode: "own_keys" },
        }),
      ],
      [{ connected: false, sandbox: false }]
    );

    expect(await screen.findByRole("switch", {}, { timeout: 4000 })).toHaveAttribute("aria-checked", "false");
  });

  it("asks to sign in again when eBay rejected the saved login", async () => {
    renderTab(
      [ebayInfo({ configured: true, mode: "own_keys" })],
      [
        {
          connected: false,
          needs_sign_in: true,
          message: "Your eBay sign-in has expired or was revoked. Sign in to eBay again in Settings → eBay Account.",
          sandbox: false,
        },
      ]
    );

    expect(await screen.findByRole("alert", {}, { timeout: 4000 })).toHaveTextContent(/sign in to eBay again/i);
    expect(screen.queryByText(/connected as/i)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /open ebay authorization/i })).toBeInTheDocument();
  });
});
