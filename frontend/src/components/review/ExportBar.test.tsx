import { makeSettings } from "@/__tests__/fixtures/cards";
import { fireEvent, render, screen } from "@testing-library/react";
import { ExportBar } from "./ExportBar";

function renderBar(game: string, onDownloadCsv = vi.fn()) {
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
      ebayConnected={true}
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
