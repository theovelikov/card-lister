import { AppInfoHarness } from "@/__tests__/AppInfoHarness";
import { jsonResponse, makeAppInfo, mockApi } from "@/__tests__/mockApi";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import AppTab from "./AppTab";

function renderTab(restore: () => Response, restoreError: string | null = null) {
  const fetchMock = mockApi({
    "GET /api/app/info": () => jsonResponse(makeAppInfo({ restore_error: restoreError })),
    "GET /api/app/card-db/status": () => jsonResponse({ state: "idle", bytes_done: 0, bytes_total: 0, error: null }),
    "POST /api/app/restore": restore,
  });
  render(
    <AppInfoHarness>
      <AppTab />
    </AppInfoHarness>
  );
  return fetchMock;
}

function restoreCalls(fetchMock: ReturnType<typeof mockApi>) {
  return fetchMock.mock.calls.filter(([url]) => url.endsWith("/app/restore"));
}

const backup = new File(["zip"], "card-lister-backup-2026-12-18.cardlister");

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("App settings tab", () => {
  it("shows the data folder and a backup download link", async () => {
    renderTab(() => jsonResponse({ ok: true, restart_required: true }));
    expect(await screen.findByText("/Users/me/Documents/Card Lister")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /back up everything/i })).toHaveAttribute("href", "/api/app/backup");
  });

  it("shows a failed restore swap in red", async () => {
    renderTab(() => jsonResponse({ ok: true, restart_required: true }), "Restoring your backup failed (in use).");
    expect(await screen.findByRole("alert")).toHaveTextContent("Restoring your backup failed (in use).");
  });

  it("shows no restore notice when the last restore went fine", async () => {
    renderTab(() => jsonResponse({ ok: true, restart_required: true }));
    await screen.findByText("/Users/me/Documents/Card Lister");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("asks for confirmation before restoring and then says to restart", async () => {
    const user = userEvent.setup();
    const fetchMock = renderTab(() => jsonResponse({ ok: true, restart_required: true }));
    await screen.findByText("/Users/me/Documents/Card Lister");

    await user.upload(screen.getByTestId("restore-file"), backup);
    expect(screen.getByRole("dialog", { name: /restore from backup/i })).toBeInTheDocument();
    expect(restoreCalls(fetchMock)).toHaveLength(0);

    await user.click(screen.getByRole("button", { name: /replace and restore/i }));
    expect(await screen.findByText(/restart card lister to finish/i)).toBeInTheDocument();

    const calls = restoreCalls(fetchMock);
    expect(calls).toHaveLength(1);
    const body = calls[0][1]?.body;
    expect(body).toBeInstanceOf(FormData);
    if (body instanceof FormData) expect(body.get("file")).toBeInstanceOf(File);
  });

  it("does nothing when the restore is cancelled", async () => {
    const user = userEvent.setup();
    const fetchMock = renderTab(() => jsonResponse({ ok: true, restart_required: true }));
    await screen.findByText("/Users/me/Documents/Card Lister");

    await user.upload(screen.getByTestId("restore-file"), backup);
    await user.click(screen.getByRole("button", { name: /cancel/i }));

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(restoreCalls(fetchMock)).toHaveLength(0);
  });

  it("shows the server's reason when a backup is rejected", async () => {
    const user = userEvent.setup();
    renderTab(() => jsonResponse({ detail: "Not a Card Lister backup" }, 400));
    await screen.findByText("/Users/me/Documents/Card Lister");

    await user.upload(screen.getByTestId("restore-file"), backup);
    await user.click(screen.getByRole("button", { name: /replace and restore/i }));

    expect(await screen.findByText(/Not a Card Lister backup/)).toBeInTheDocument();
    expect(screen.queryByText(/restart card lister to finish/i)).not.toBeInTheDocument();
  });
});
