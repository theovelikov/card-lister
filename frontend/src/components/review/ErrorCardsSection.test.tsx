import type { CardEntry } from "@/types";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ErrorCardsSection } from "./ErrorCardsSection";

function errorCard(id: string, name: string, unreadable: boolean): CardEntry {
  return {
    id,
    file: new File([], "restored"),
    preview: `/uploads/sessions/u/session-1/raw/000000__${name}`,
    sessionId: "session-1",
    status: "error",
    ...(unreadable ? { errorReason: "unreadable" as const } : {}),
  };
}

describe("ErrorCardsSection", () => {
  it("offers remove instead of retry for a scan that couldn't be read", async () => {
    const onRemove = vi.fn();
    render(<ErrorCardsSection cards={[errorCard("bad", "bad.jpg", true)]} sessionId="session-1" onRemove={onRemove} />);

    expect(screen.queryByRole("button", { name: /retry failed/i })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /1 scan couldn't be read/i }));
    expect(screen.getByText("bad.jpg")).toBeInTheDocument();
    expect(screen.getByText("This image couldn't be read")).toBeInTheDocument();
    expect(screen.queryByText(/000000__/)).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Remove bad.jpg" }));
    expect(onRemove).toHaveBeenCalledWith("bad");
  });

  it("keeps retry when some failures may identify on a second try", () => {
    render(
      <ErrorCardsSection
        cards={[errorCard("bad", "bad.jpg", true), errorCard("blurry", "blurry.jpg", false)]}
        sessionId="session-1"
      />
    );

    expect(screen.getByText("2 cards failed identification")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /retry failed/i })).toBeInTheDocument();
  });
});
