import { useClickOutside } from "@/hooks/useClickOutside";
import { fireEvent, render } from "@testing-library/react";
import { useRef } from "react";

function TestComponent({ onClickOutside }: { onClickOutside: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  useClickOutside(ref, onClickOutside);

  return (
    <div>
      <div ref={ref} data-testid="inside">
        Inside
      </div>
      <div data-testid="outside">Outside</div>
    </div>
  );
}

describe("useClickOutside", () => {
  it("calls callback when clicking outside the ref element", () => {
    const callback = vi.fn();
    const { getByTestId } = render(<TestComponent onClickOutside={callback} />);

    fireEvent.mouseDown(getByTestId("outside"));

    expect(callback).toHaveBeenCalledTimes(1);
  });

  it("does not call callback when clicking inside the ref element", () => {
    const callback = vi.fn();
    const { getByTestId } = render(<TestComponent onClickOutside={callback} />);

    fireEvent.mouseDown(getByTestId("inside"));

    expect(callback).not.toHaveBeenCalled();
  });

  it("handles ref being null gracefully", () => {
    function NullRefComponent({ onClickOutside }: { onClickOutside: () => void }) {
      const ref = useRef<HTMLDivElement>(null);
      // Never assign ref to a DOM element, so ref.current stays null
      useClickOutside(ref, onClickOutside);
      return <div data-testid="target">No ref attached</div>;
    }

    const callback = vi.fn();
    const { getByTestId } = render(<NullRefComponent onClickOutside={callback} />);

    // Should not throw when clicking
    fireEvent.mouseDown(getByTestId("target"));
    expect(callback).not.toHaveBeenCalled();
  });

  it("cleans up event listener on unmount", () => {
    const callback = vi.fn();
    const addSpy = vi.spyOn(document, "addEventListener");
    const removeSpy = vi.spyOn(document, "removeEventListener");

    const { unmount } = render(<TestComponent onClickOutside={callback} />);

    expect(addSpy).toHaveBeenCalledWith("mousedown", expect.any(Function));

    unmount();

    expect(removeSpy).toHaveBeenCalledWith("mousedown", expect.any(Function));

    addSpy.mockRestore();
    removeSpy.mockRestore();
  });
});
