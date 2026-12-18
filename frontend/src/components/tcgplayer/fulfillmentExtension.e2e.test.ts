// @vitest-environment jsdom
// @ts-expect-error jsdom is a test-only dependency without bundled declarations.
import { JSDOM } from "jsdom";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

describe("TCGPlayer fulfillment extension", () => {
  it("selects all before finding actions, captures the sheet, and uses the hover-only #10 packing slip", async () => {
    const dom = new JSDOM(
      `<!doctype html><body>
        <table><thead><tr><th>
          <label id="select-all-label" for="tcg-input-285">Select all table rows</label>
          <input id="tcg-input-285" class="tcg-input-checkbox__input" type="checkbox"
                 aria-labelledby="select-all-label">
        </th></tr></thead><tbody><tr><td><input type="checkbox"></td></tr></tbody></table>
        <div id="selected-count"></div><div id="actions"></div>
      </body>`,
      { url: "https://sellerportal.tcgplayer.com/orders?orderStatuses=ReadyToShip", runScripts: "dangerously" }
    );
    const { window } = dom;
    Object.defineProperty(window.HTMLElement.prototype, "offsetParent", {
      get() {
        return window.document.body;
      },
    });
    Object.defineProperty(window.HTMLElement.prototype, "getClientRects", {
      value() {
        return [{ width: 10, height: 10 }];
      },
    });

    let pullClicked = false;
    let packingHovered = false;
    let packingClicked = false;
    let importedCsv = "";
    let completed = false;
    let handoff: { runId?: string; notBeforeMs?: number; packingRequested?: boolean } | null = null;
    let printHandoff: { runId?: string; pdfBase64?: string } | null = null;
    let checkboxClickedAt = 0;
    const startedAt = Date.now();
    const actions = window.document.getElementById("actions")!;
    const selectAll = window.document.getElementById("tcg-input-285") as HTMLInputElement;
    selectAll.addEventListener("click", () => {
      checkboxClickedAt = Date.now();
      window.document.getElementById("selected-count")!.textContent = "1 item selected";
      actions.innerHTML = `<button id="pull">Pull Sheet</button><button id="packing">Packing Slip</button>`;
      window.document.getElementById("pull")!.addEventListener("click", () => {
        pullClicked = true;
        window.dispatchEvent(
          new window.MessageEvent("message", {
            source: window,
            data: { source: "pcl-pullsheet-capture", csv: "Product Line,Order #\nPokemon,CA001" },
          })
        );
      });
      const packing = window.document.getElementById("packing")!;
      packing.addEventListener("mouseenter", () => {
        packingHovered = true;
        const option = window.document.createElement("button");
        option.textContent = `Print #10 Left Window (Single) 9-1/2" (w) x 4-1/8" (h)`;
        option.addEventListener("click", () => {
          packingClicked = true;
          const pdfBytes = new window.TextEncoder().encode("%PDF-test").buffer;
          window.dispatchEvent(
            new window.MessageEvent("message", {
              source: window,
              data: { source: "pcl-packing-pdf-capture", pdfBytes },
            })
          );
        });
        actions.appendChild(option);
      });
    });

    Object.defineProperty(window, "chrome", {
      value: {
        runtime: {
          lastError: null,
          sendMessage(
            message: {
              type: string;
              csvText?: string;
              runId?: string;
              notBeforeMs?: number;
              packingRequested?: boolean;
              pdfBase64?: string;
            },
            callback: (result: unknown) => void
          ) {
            if (message.type === "FETCH_FULFILLMENT_RUN") callback({ ok: true, armed: true, runId: "run-1" });
            if (message.type === "PUSH_PULLSHEET_CSV") {
              importedCsv = message.csvText || "";
              callback({ ok: true, result: { orders_processed: 1, total_matched: 1 } });
            }
            if (message.type === "CONFIRM_FULFILLMENT_DONE") {
              completed = true;
              callback({ ok: true });
            }
            // The happy path: the slip PDF was captured in-page, so the bytes go
            // straight to the worker, which prints and finishes the run.
            if (message.type === "PRINT_PACKING_SLIP_AND_FINISH") {
              printHandoff = { runId: message.runId, pdfBase64: message.pdfBase64 };
              callback({ ok: true });
            }
            if (message.type === "CLOSE_TAB") callback({ ok: true });
            // Fallback only, when no PDF was captured: the worker watches the
            // Downloads folder instead. Not exercised on this path.
            if (message.type === "FINISH_FULFILLMENT_IN_BACKGROUND") {
              handoff = {
                runId: message.runId,
                notBeforeMs: message.notBeforeMs,
                packingRequested: message.packingRequested,
              };
              callback({ ok: true, printed: true });
            }
          },
        },
      },
    });

    const script = readFileSync(resolve(process.cwd(), "../chrome-extension/src/fulfillment.js"), "utf8");
    window.eval(script);

    await expect.poll(() => printHandoff, { timeout: 8_000 }).not.toBeNull();
    expect(selectAll.checked).toBe(true);
    expect(checkboxClickedAt - startedAt).toBeGreaterThanOrEqual(1_400);
    expect(pullClicked).toBe(true);
    expect(importedCsv).toContain("Product Line,Order #");
    expect(packingHovered).toBe(true);
    expect(packingClicked).toBe(true);
    // The captured bytes — not a Downloads-folder guess — are what gets printed.
    expect(printHandoff!.runId).toBe("run-1");
    expect(Buffer.from(printHandoff!.pdfBase64!, "base64").toString()).toBe("%PDF-test");
    // Capturing in-page means the download-watching fallback is never needed.
    expect(handoff).toBeNull();
    // The page must NOT confirm the run itself — only the worker knows whether
    // the slip actually printed, and a premature confirm claims it did.
    expect(completed).toBe(false);
    dom.window.close();
  }, 12_000);
});
