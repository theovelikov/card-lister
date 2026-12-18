import ErrorBoundary from "@/components/ErrorBoundary";
import { act, fireEvent, render } from "@testing-library/react";

function GoodComponent() {
  return <div>All good</div>;
}

describe("ErrorBoundary", () => {
  let consoleSpy: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    consoleSpy = vi.spyOn(console, "error").mockImplementation(() => {});
  });

  afterEach(() => {
    consoleSpy.mockRestore();
  });

  it("dismiss button hides error banner", () => {
    const { getByText, getByLabelText, queryByText } = render(
      <ErrorBoundary>
        <GoodComponent />
      </ErrorBoundary>
    );

    // Trigger an error via window event
    act(() => {
      window.dispatchEvent(
        new ErrorEvent("error", {
          error: new Error("Dismissable error"),
          message: "Dismissable error",
        })
      );
    });

    expect(getByText(/Dismissable error/)).toBeInTheDocument();

    fireEvent.click(getByLabelText("Dismiss error"));

    expect(queryByText(/Dismissable error/)).not.toBeInTheDocument();
    expect(queryByText(/Something went wrong/)).not.toBeInTheDocument();
    // Children remain after dismiss
    expect(getByText("All good")).toBeInTheDocument();
  });

  it("displays error from unhandled promise rejection", () => {
    const { getByText } = render(
      <ErrorBoundary>
        <GoodComponent />
      </ErrorBoundary>
    );

    act(() => {
      const event = new Event("unhandledrejection") as PromiseRejectionEvent;
      Object.defineProperty(event, "reason", {
        value: new Error("Promise rejection"),
      });
      window.dispatchEvent(event);
    });

    expect(getByText(/Promise rejection/)).toBeInTheDocument();
  });

  it("cleans up window event listeners on unmount", () => {
    const addSpy = vi.spyOn(window, "addEventListener");
    const removeSpy = vi.spyOn(window, "removeEventListener");

    const { unmount } = render(
      <ErrorBoundary>
        <GoodComponent />
      </ErrorBoundary>
    );

    expect(addSpy).toHaveBeenCalledWith("error", expect.any(Function));
    expect(addSpy).toHaveBeenCalledWith("unhandledrejection", expect.any(Function));

    unmount();

    expect(removeSpy).toHaveBeenCalledWith("error", expect.any(Function));
    expect(removeSpy).toHaveBeenCalledWith("unhandledrejection", expect.any(Function));

    addSpy.mockRestore();
    removeSpy.mockRestore();
  });
});
