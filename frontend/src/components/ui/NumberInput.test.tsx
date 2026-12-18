import NumberInput from "@/components/ui/NumberInput";
import { fireEvent, render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

describe("NumberInput", () => {
  it("displays current numeric value", () => {
    const { getByDisplayValue } = render(<NumberInput value={42} onChange={vi.fn()} />);

    expect(getByDisplayValue("42")).toBeInTheDocument();
  });

  it("typing a number calls onChange", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    const { getByRole } = render(<NumberInput value="" onChange={onChange} />);

    const input = getByRole("textbox");
    await user.click(input);
    await user.type(input, "5");

    expect(onChange).toHaveBeenCalledWith(5);
  });

  it("clamps to max on blur", async () => {
    const onChange = vi.fn();
    const { getByRole } = render(<NumberInput value={200} onChange={onChange} min={0} max={100} />);

    const input = getByRole("textbox");
    fireEvent.change(input, { target: { value: "200" } });
    fireEvent.blur(input);

    expect(onChange).toHaveBeenCalledWith(100);
  });

  it("ArrowUp nudges value by step", () => {
    const onChange = vi.fn();
    const { getByRole } = render(<NumberInput value={10} onChange={onChange} step={5} />);

    const input = getByRole("textbox");
    fireEvent.keyDown(input, { key: "ArrowUp" });

    expect(onChange).toHaveBeenCalledWith(15);
  });

  it("Enter commits value and blurs", () => {
    const onChange = vi.fn();
    const { getByRole } = render(<NumberInput value={10} onChange={onChange} min={0} max={100} />);

    const input = getByRole("textbox") as HTMLInputElement;
    input.focus();

    fireEvent.change(input, { target: { value: "42" } });
    fireEvent.keyDown(input, { key: "Enter" });

    expect(onChange).toHaveBeenCalledWith(42);
    expect(document.activeElement).not.toBe(input);
  });

  it("empty input calls onChange with undefined", () => {
    const onChange = vi.fn();
    const { getByRole } = render(<NumberInput value={10} onChange={onChange} />);

    const input = getByRole("textbox");
    fireEvent.change(input, { target: { value: "" } });

    expect(onChange).toHaveBeenCalledWith(undefined);
  });

  it("rejects non-numeric input", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    const { getByRole } = render(<NumberInput value="" onChange={onChange} />);

    const input = getByRole("textbox");
    await user.click(input);
    await user.type(input, "abc");

    // Letters should not trigger onChange with a number
    const numericCalls = onChange.mock.calls.filter((args) => typeof args[0] === "number");
    expect(numericCalls).toHaveLength(0);
  });

  it("handles undefined value", () => {
    const { getByRole } = render(<NumberInput value={undefined} onChange={vi.fn()} />);

    const input = getByRole("textbox") as HTMLInputElement;
    expect(input.value).toBe("");
  });

  it("ArrowDown respects min clamp", () => {
    const onChange = vi.fn();
    const { getByRole } = render(<NumberInput value={0} onChange={onChange} step={1} min={0} />);

    const input = getByRole("textbox");
    fireEvent.keyDown(input, { key: "ArrowDown" });

    expect(onChange).toHaveBeenCalledWith(0);
  });
});
