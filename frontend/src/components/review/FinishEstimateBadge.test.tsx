import type { FinishEstimate } from "@/types";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { FinishEstimateBadge } from "./FinishEstimateBadge";

const estimate: FinishEstimate = {
  finish: "Normal",
  confidence: 88,
  candidates: ["Normal"],
  scores: {},
  metrics: { body_foil: 0.1, artwork_foil: 0.2 } as FinishEstimate["metrics"],
  flags: [],
  version: 1,
};

describe("FinishEstimateBadge", () => {
  it("renders the amber chip when the suggested finish is available", () => {
    render(
      <FinishEstimateBadge
        estimate={estimate}
        currentFinish="Holo"
        availableFinishes={["Normal", "Holo", "Reverse Holo"]}
      />
    );
    expect(screen.getByText("scan: Normal")).toBeInTheDocument();
  });

  it("renders nothing when the matched card does not offer the suggested finish", () => {
    const { container } = render(
      <FinishEstimateBadge estimate={estimate} currentFinish="Holo" availableFinishes={["Holo"]} />
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("still shows the auto badge when the estimate matches the current finish", () => {
    render(
      <FinishEstimateBadge
        estimate={{ ...estimate, finish: "Holo" }}
        currentFinish="Holo"
        availableFinishes={["Holo"]}
      />
    );
    expect(screen.getByText("auto")).toBeInTheDocument();
  });
});
