import { AppInfoHarness } from "@/__tests__/AppInfoHarness";
import { jsonResponse, makeAppInfo, mockApi } from "@/__tests__/mockApi";
import type { CardEntry, SessionProgress } from "@/types";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import IngestProgressPanel from "./IngestProgressPanel";

const progress: SessionProgress = {
  status: "identifying",
  total: 4,
  identified: 3,
  errored: 0,
  pending: 1,
  updatedAt: "2026-12-18T16:50:00Z",
};

const stuck: CardEntry = {
  id: "card-snorlax",
  file: new File([], "restored"),
  preview: "/uploads/sessions/u/session-1/raw/000003__snorlax_phone.heic",
  sessionId: "session-1",
  status: "pending",
};

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("IngestProgressPanel", () => {
  it("says identification keeps running while the desktop app is open", async () => {
    mockApi({ "GET /api/app/info": () => jsonResponse(makeAppInfo({ desktop: true })) });
    render(
      <AppInfoHarness>
        <IngestProgressPanel progress={progress} pendingCards={[stuck]} isIngesting />
      </AppInfoHarness>
    );
    expect(await screen.findByText(/keeps running while Card Lister is open/i)).toBeInTheDocument();
    expect(screen.queryByText(/safe to close this tab/i)).not.toBeInTheDocument();
  });

  it("skips one stuck scan", async () => {
    const onSkip = vi.fn().mockResolvedValue(undefined);
    render(<IngestProgressPanel progress={progress} pendingCards={[stuck]} isIngesting onSkip={onSkip} />);

    await userEvent.click(screen.getByRole("button", { name: "Skip snorlax_phone.heic" }));

    expect(onSkip).toHaveBeenCalledWith(["card-snorlax"]);
  });

  it("stops the whole drop only after confirming", async () => {
    const onSkip = vi.fn().mockResolvedValue(undefined);
    render(<IngestProgressPanel progress={progress} pendingCards={[stuck]} isIngesting onSkip={onSkip} />);

    await userEvent.click(screen.getByRole("button", { name: /stop identifying/i }));
    expect(onSkip).not.toHaveBeenCalled();
    expect(screen.getByText(/drop 1 unfinished scan\? finished cards stay/i)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Drop them" }));
    expect(onSkip).toHaveBeenCalledWith([]);
  });

  it("shows why a skip failed", async () => {
    const onSkip = vi.fn().mockRejectedValue(new Error("Session not found"));
    render(<IngestProgressPanel progress={progress} pendingCards={[stuck]} isIngesting onSkip={onSkip} />);

    await userEvent.click(screen.getByRole("button", { name: "Skip snorlax_phone.heic" }));

    expect(await screen.findByText("Session not found")).toBeInTheDocument();
  });
});
