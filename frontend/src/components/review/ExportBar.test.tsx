import { makeSettings } from "@/__tests__/fixtures/cards";
import { fireEvent, render, screen } from "@testing-library/react";
import { ExportBar } from "./ExportBar";

function renderBar(game: string, onDownloadCsv = vi.fn(), ebayConnected: boolean | null = true) {
  render(
    <ExportBar
      listingsCount={2}
      game={game}
      selectedCount={0}
      totalMarketValue={10}
      totalListedValue={12}
      isExporting={false}
      exportingPlatform={null}
      isPublishing={false}
      ebayConnected={ebayConnected}
      exportError={null}
      publishSummary={null}
      imageUploadErrors={[]}
      settings={makeSettings()}
      useCatalogImages={false}
      onDownloadCsv={onDownloadCsv}
      onPublish={vi.fn()}
      onUseCatalogImagesChange={vi.fn()}
      onDismissError={vi.fn()}
      onDismissSummary={vi.fn()}
      onDismissImageErrors={vi.fn()}
      onNavigateSettings={vi.fn()}
    />
  );
  return onDownloadCsv;
}

describe("ExportBar game-specific CSV action", () => {
  it("offers Card Kingdom only for Magic sessions", () => {
    const onDownload = renderBar("mtg");
    fireEvent.click(screen.getByRole("button", { name: "Card Kingdom buylist" }));

    expect(onDownload).toHaveBeenCalledWith("cardkingdom");
    expect(screen.queryByRole("button", { name: "TCG CSV" })).not.toBeInTheDocument();
  });

  it("keeps TCGplayer export for Pokemon sessions", () => {
    const onDownload = renderBar("pokemon");
    fireEvent.click(screen.getByRole("button", { name: "TCG CSV" }));

    expect(onDownload).toHaveBeenCalledWith("tcgplayer");
    expect(screen.queryByRole("button", { name: "Card Kingdom buylist" })).not.toBeInTheDocument();
  });
});

describe("ExportBar without an eBay account", () => {
  it("still downloads TCGplayer and eBay CSVs but sends publishing to Connect eBay", () => {
    const onDownload = renderBar("pokemon", vi.fn(), false);

    fireEvent.click(screen.getByRole("button", { name: "TCG CSV" }));
    fireEvent.click(screen.getByRole("button", { name: "eBay CSV" }));

    expect(onDownload).toHaveBeenNthCalledWith(1, "tcgplayer");
    expect(onDownload).toHaveBeenNthCalledWith(2, "ebay");
    expect(screen.getByRole("button", { name: "Connect eBay" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Publish to eBay" })).not.toBeInTheDocument();
  });
});
