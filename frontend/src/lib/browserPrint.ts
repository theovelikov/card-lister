const IMAGE_WAIT_MS = 10_000;

function imagesSettled(doc: Document): Promise<void> {
  const pending = Array.from(doc.images).filter((image) => !image.complete);
  const loads = pending.map(
    (image) =>
      new Promise<void>((resolve) => {
        image.addEventListener("load", () => resolve(), { once: true });
        image.addEventListener("error", () => resolve(), { once: true });
      })
  );
  const cap = new Promise<void>((resolve) => setTimeout(resolve, IMAGE_WAIT_MS));
  return Promise.race([Promise.all(loads).then(() => undefined), cap]);
}

let previousFrame: HTMLIFrameElement | null = null;

export async function printHtml(html: string): Promise<void> {
  if (!html.trim()) throw new Error("Empty document — nothing to print.");
  previousFrame?.remove();
  const frame = document.createElement("iframe");
  previousFrame = frame;
  frame.setAttribute("aria-hidden", "true");
  frame.style.cssText = "position:fixed;right:0;bottom:0;width:0;height:0;border:0;";
  const loaded = new Promise<void>((resolve) => frame.addEventListener("load", () => resolve(), { once: true }));
  frame.srcdoc = html;
  document.body.appendChild(frame);
  try {
    await loaded;
    const view = frame.contentWindow;
    if (!view) throw new Error("The browser couldn't open the document for printing.");
    await imagesSettled(view.document);
    view.addEventListener("afterprint", () => frame.remove(), { once: true });
    view.focus();
    view.print();
  } catch (error) {
    frame.remove();
    throw error;
  }
}
