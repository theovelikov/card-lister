import DropZone from "@/components/DropZone";
import { fireEvent, render } from "@testing-library/react";

function createImageFile(name: string) {
  return new File(["pixel"], name, { type: "image/jpeg" });
}

function createTextFile(name: string) {
  return new File(["text"], name, { type: "text/plain" });
}

function makeDataTransfer(files: File[]) {
  return {
    files,
    items: files.map((f) => ({ kind: "file", type: f.type })),
    types: ["Files"],
  };
}

describe("DropZone", () => {
  it("filters out non-image files from drop", () => {
    const onFiles = vi.fn();
    const { getByText } = render(<DropZone onFiles={onFiles} />);

    const dropZone = getByText("Drag & drop card scans here").closest("div[class]")!;
    const imageFile = createImageFile("card.jpg");
    const textFile = createTextFile("notes.txt");

    fireEvent.drop(dropZone, {
      dataTransfer: makeDataTransfer([imageFile, textFile]),
    });

    expect(onFiles).toHaveBeenCalledWith([imageFile]);
  });

  it("keeps only scan formats the server stores", () => {
    const onFiles = vi.fn();
    const { getByText } = render(<DropZone onFiles={onFiles} />);

    const dropZone = getByText("Drag & drop card scans here").closest("div[class]")!;
    const kept = [createImageFile("a.JPG"), createImageFile("b.heic"), createImageFile("c.tiff")];
    const svg = new File(["<svg/>"], "card.svg", { type: "image/svg+xml" });
    const gif = new File(["gif"], "card.gif", { type: "image/gif" });

    fireEvent.drop(dropZone, { dataTransfer: makeDataTransfer([...kept, svg, gif]) });

    expect(onFiles).toHaveBeenCalledWith(kept);
  });

  it("does not call onFiles when only non-image files are dropped", () => {
    const onFiles = vi.fn();
    const { getByText } = render(<DropZone onFiles={onFiles} />);

    const dropZone = getByText("Drag & drop card scans here").closest("div[class]")!;

    fireEvent.drop(dropZone, {
      dataTransfer: makeDataTransfer([createTextFile("notes.txt")]),
    });

    expect(onFiles).not.toHaveBeenCalled();
  });

  it("shows limit warning when >500 files are dropped", () => {
    const onFiles = vi.fn();
    const { getByText } = render(<DropZone onFiles={onFiles} />);

    const dropZone = getByText("Drag & drop card scans here").closest("div[class]")!;
    const files = Array.from({ length: 501 }, (_, i) => createImageFile(`card-${i}.jpg`));

    fireEvent.drop(dropZone, { dataTransfer: makeDataTransfer(files) });

    expect(getByText(/Only the first 500 files were kept/)).toBeInTheDocument();
    expect(onFiles).toHaveBeenCalledTimes(1);
    expect(onFiles.mock.calls[0][0]).toHaveLength(500);
  });

  it("shows odd warning for odd count in front-back mode", () => {
    const onFiles = vi.fn();
    const { getByText } = render(<DropZone onFiles={onFiles} mode="front-back" />);

    const dropZone = getByText("Drag & drop card scans here").closest("div[class]")!;
    const files = [createImageFile("front1.jpg"), createImageFile("back1.jpg"), createImageFile("front2.jpg")];

    fireEvent.drop(dropZone, { dataTransfer: makeDataTransfer(files) });

    expect(getByText(/Odd number of files uploaded/)).toBeInTheDocument();
  });

  it("keeps the drag highlight while moving over child elements", () => {
    const { getByText, queryByText } = render(<DropZone onFiles={vi.fn()} />);

    const dropZone = getByText("Drag & drop card scans here").closest("div[class]")!;
    const dataTransfer = makeDataTransfer([createImageFile("card.jpg")]);

    fireEvent.dragEnter(dropZone, { dataTransfer });
    expect(getByText("Drop your card scans here")).toBeInTheDocument();

    // Crossing into a child fires enter-then-leave on the container; the
    // highlight must survive it.
    const child = getByText("Drop your card scans here");
    fireEvent.dragEnter(child, { dataTransfer });
    fireEvent.dragLeave(dropZone, { dataTransfer });
    expect(getByText("Drop your card scans here")).toBeInTheDocument();

    // Leaving the zone entirely clears it.
    fireEvent.dragLeave(child, { dataTransfer });
    expect(queryByText("Drop your card scans here")).not.toBeInTheDocument();
  });

  it("re-arms the drag highlight after a drop", () => {
    const { getByText, queryByText } = render(<DropZone onFiles={vi.fn()} />);

    const dropZone = getByText("Drag & drop card scans here").closest("div[class]")!;
    const dataTransfer = makeDataTransfer([createImageFile("card.jpg")]);

    fireEvent.dragEnter(dropZone, { dataTransfer });
    fireEvent.drop(dropZone, { dataTransfer });
    expect(queryByText("Drop your card scans here")).not.toBeInTheDocument();

    // The depth counter must reset on drop, or the next drag needs extra leaves.
    fireEvent.dragEnter(dropZone, { dataTransfer });
    expect(getByText("Drop your card scans here")).toBeInTheDocument();
    fireEvent.dragLeave(dropZone, { dataTransfer });
    expect(queryByText("Drop your card scans here")).not.toBeInTheDocument();
  });

  it("does not call onFiles when disabled", () => {
    const onFiles = vi.fn();
    const { getByText } = render(<DropZone onFiles={onFiles} disabled />);

    const dropZone = getByText("Drag & drop card scans here").closest("div[class]")!;
    const file = createImageFile("card.jpg");

    fireEvent.drop(dropZone, { dataTransfer: makeDataTransfer([file]) });

    expect(onFiles).not.toHaveBeenCalled();
  });

  it("click triggers file input", () => {
    const onFiles = vi.fn();
    const { getByText, container } = render(<DropZone onFiles={onFiles} />);

    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    const clickSpy = vi.spyOn(input, "click");

    const dropZone = getByText("Drag & drop card scans here").closest("div[class]")!;
    fireEvent.click(dropZone);

    expect(clickSpy).toHaveBeenCalled();
    clickSpy.mockRestore();
  });
});
