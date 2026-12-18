import { clearDecodedImageCache, markDecoded } from "@/lib/decodedImageCache";
import { act, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ComparisonImagePanel, ScanImagePanel } from "./ScanImagePanel";

// A host outside cardImageSrc's proxy allowlist, so the urls reach the DOM
// unrewritten and the assertions can compare them literally.
const LARGE = "https://cdn.example.test/charizard-large.png";
const SMALL = "https://cdn.example.test/charizard-small.png";
const OTHER_LARGE = "https://cdn.example.test/blastoise-large.png";
const OTHER_SMALL = "https://cdn.example.test/blastoise-small.png";

function panel(overrides: Partial<React.ComponentProps<typeof ComparisonImagePanel>> = {}) {
  return (
    <ComparisonImagePanel
      imageUrl={LARGE}
      lowResUrl={SMALL}
      cardKey="card-1:match"
      altText="Charizard"
      isShowingBack={false}
      hasBack={false}
      onRotateBack={() => {}}
      onToggleBack={() => {}}
      {...overrides}
    />
  );
}

const srcs = (container: HTMLElement) => Array.from(container.querySelectorAll("img")).map((img) => img.src);

describe("ComparisonImagePanel", () => {
  beforeEach(() => {
    clearDecodedImageCache();
    // jsdom has no HTMLImageElement.decode.
    HTMLImageElement.prototype.decode = vi.fn().mockResolvedValue(undefined);
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  // The point of the whole prefetch path: arriving on a card whose full-res
  // image is already decoded must stack it in the very first frame, so there is
  // no visible blur-up and no spinner over a picture that is already on screen.
  // The small base stays — it is what paints instantly if the large ever isn't
  // ready — but it is covered before anyone sees it.
  it("stacks the full-res image immediately when it is already decoded", () => {
    markDecoded(LARGE, new Image());

    const { container } = render(panel());

    expect(srcs(container)).toEqual([SMALL, LARGE]);
    expect(container.querySelector(".animate-spin")).toBeNull();
  });

  // Cold cards (first open, or a card jumped to) keep the progressive path:
  // small first so something is on screen, then the upgrade.
  it("falls back to small, then upgrades, when the full-res is cold", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });

    const { container } = render(panel());
    expect(srcs(container)).toEqual([SMALL]);

    await act(async () => {
      vi.advanceTimersByTime(60);
    });

    expect(srcs(container)).toEqual([SMALL, LARGE]);
  });

  // The upgrade registers the url, so coming back to this card takes the
  // instant path above instead of blurring up a second time.
  it("remembers a card it already upgraded", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });

    const first = render(panel());
    await act(async () => {
      vi.advanceTimersByTime(60);
    });
    first.unmount();

    const { container } = render(panel());
    expect(srcs(container)).toEqual([SMALL, LARGE]);
  });

  // The back scan is a single local image with no small variant, so there is
  // nothing to upgrade from and the debounce must not fire.
  it("shows the only variant directly when there is no low-res one", () => {
    const { container } = render(
      panel({ lowResUrl: undefined, altText: "Scan (back)", isShowingBack: true, hasBack: true })
    );

    expect(srcs(container)).toEqual([LARGE]);
  });
});

// PAIR_INVARIANT — the two panels are judged against each other, so a stale
// frame on either side is a wrong answer, not a slow one.
describe("the scan/comparison pair", () => {
  beforeEach(() => {
    clearDecodedImageCache();
    HTMLImageElement.prototype.decode = vi.fn().mockResolvedValue(undefined);
  });

  it("mounts a fresh <img> per card so neither side can keep painting the last one", () => {
    const { container, rerender } = render(panel());
    const before = container.querySelector("img");

    rerender(panel({ cardKey: "card-2:match", imageUrl: OTHER_LARGE, lowResUrl: OTHER_SMALL, altText: "Blastoise" }));
    const after = container.querySelector("img");

    // A reused element would still be showing card 1 until card 2 loads.
    expect(after).not.toBe(before);
    expect(srcs(container)).toEqual([OTHER_SMALL]);
  });

  it("keys the scan panel on the card as well", () => {
    const { container, rerender } = render(
      <ScanImagePanel imageUrl={SMALL} cardKey="card-1" onLoad={() => {}} onRotate={() => {}} />
    );
    const before = container.querySelector("img");

    rerender(<ScanImagePanel imageUrl={OTHER_SMALL} cardKey="card-2" onLoad={() => {}} onRotate={() => {}} />);

    expect(container.querySelector("img")).not.toBe(before);
    expect(srcs(container)).toEqual([OTHER_SMALL]);
  });

  // Within one card the element must persist — that is what makes the
  // thumbnail→full-res upgrade swap seamlessly instead of blinking.
  it("reuses the scan <img> when only the url upgrades", () => {
    const { container, rerender } = render(
      <ScanImagePanel imageUrl={SMALL} cardKey="card-1" onLoad={() => {}} onRotate={() => {}} />
    );
    const before = container.querySelector("img");

    rerender(<ScanImagePanel imageUrl={LARGE} cardKey="card-1" onLoad={() => {}} onRotate={() => {}} />);

    expect(container.querySelector("img")).toBe(before);
    expect(srcs(container)).toEqual([LARGE]);
  });
});
