import { AppInfoHarness } from "@/__tests__/AppInfoHarness";
import { jsonResponse, makeAppInfo, mockApi } from "@/__tests__/mockApi";
import { act, render, screen } from "@testing-library/react";
import { RepairPreviewModal } from "./RepairPreviewModal";

afterEach(() => {
  vi.unstubAllGlobals();
});

async function renderModal(devMode: boolean) {
  mockApi({ "GET /api/app/info": () => jsonResponse(makeAppInfo({ dev_mode: devMode })) });
  render(
    <AppInfoHarness>
      <RepairPreviewModal
        repairPreview={[]}
        unmatchedOrphans={[{ ebay_item_id: "111", title: "Pikachu 025/165", available_rows: 1, db_row_ids: [7] }]}
        availableMismatches={[]}
        falseEnded={[]}
        duplicateSlots={[]}
        oversoldOrders={[]}
        syncGaps={[]}
        mixedIdentity={[]}
        summary={null}
        repairAction="idle"
        onConfirm={() => {}}
        onQueueRelist={() => {}}
        onClose={() => {}}
      />
    </AppInfoHarness>
  );
  await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
}

describe("RepairPreviewModal relist queue", () => {
  it("hides the relist queue actions when developer mode is off", async () => {
    await renderModal(false);
    expect(screen.getByText("Pikachu 025/165")).toBeInTheDocument();
    expect(screen.queryByText("Queue relist")).not.toBeInTheDocument();
    expect(screen.queryByText(/Queue for safe relist/)).not.toBeInTheDocument();
  });

  it("offers the relist queue in developer mode", async () => {
    await renderModal(true);
    expect(screen.getByText("Queue relist")).toBeInTheDocument();
    expect(screen.getByText("Queue for safe relist (1)")).toBeInTheDocument();
  });
});
