import ConfidenceBadge from "@/components/ConfidenceBadge";
import { render } from "@testing-library/react";

describe("ConfidenceBadge", () => {
  it("hides label when showLabel=false", () => {
    const { container } = render(<ConfidenceBadge confidence={95} showLabel={false} />);

    expect(container.textContent).toBe("95.0%");
    expect(container.textContent).not.toContain("High");
  });

  describe("boundary values", () => {
    it("85 is High", () => {
      const { container } = render(<ConfidenceBadge confidence={85} />);
      const span = container.querySelector("span")!;
      expect(span.className).toBe("badge-green");
      expect(span.textContent).toContain("High");
    });

    it("65 is Medium", () => {
      const { container } = render(<ConfidenceBadge confidence={65} />);
      const span = container.querySelector("span")!;
      expect(span.className).toBe("badge-yellow");
      expect(span.textContent).toContain("Medium");
    });

    it("64.9 is Low", () => {
      const { container } = render(<ConfidenceBadge confidence={64.9} />);
      const span = container.querySelector("span")!;
      expect(span.className).toBe("badge-red");
      expect(span.textContent).toContain("Low");
    });
  });
});
