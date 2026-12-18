import { PullSheetPanel } from "@/components/inventory/PullSheetPanel";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

const printHtml = vi.fn();

vi.mock("@/lib/browserPrint", () => ({
  printHtml: (...args: unknown[]) => printHtml(...args),
}));

const HTML = "<html><body>Pull Sheet</body></html>";

describe("PullSheetPanel", () => {
  beforeEach(() => vi.clearAllMocks());

  it("previews the same HTML it prints", () => {
    const { container } = render(<PullSheetPanel html={HTML} onClose={vi.fn()} />);

    expect(container.querySelector("iframe")?.getAttribute("srcdoc")).toBe(HTML);
  });

  it("prints through the browser and then closes", async () => {
    printHtml.mockResolvedValue(undefined);
    const onClose = vi.fn();
    render(<PullSheetPanel html={HTML} onClose={onClose} />);

    await userEvent.click(screen.getByRole("button", { name: /print/i }));

    expect(printHtml).toHaveBeenCalledWith(HTML);
    await waitFor(() => expect(onClose).toHaveBeenCalled(), { timeout: 2000 });
  });

  it("keeps the panel open with the reason when printing fails", async () => {
    printHtml.mockRejectedValue(new Error("Empty document — nothing to print."));
    const onClose = vi.fn();
    render(<PullSheetPanel html={HTML} onClose={onClose} />);

    await userEvent.click(screen.getByRole("button", { name: /print/i }));

    await screen.findByText("Empty document — nothing to print.");
    expect(onClose).not.toHaveBeenCalled();
  });
});
