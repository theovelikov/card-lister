import { renderHook } from "@testing-library/react";

const WRITE_UUID = "49535343-8841-43f4-a8d4-ecbe34729bb3";
const NOTIFY_UUID = "49535343-1e4d-4bd9-ba61-23c647249616";

interface FakeOptions {
  statuses?: number[];
  failChunkAt?: number;
  silent?: boolean;
}

function fakePrinter({ statuses = [], failChunkAt, silent = false }: FakeOptions = {}) {
  const notify = Object.assign(new EventTarget(), {
    uuid: NOTIFY_UUID,
    value: null as DataView | null,
    properties: { write: false, notify: true, indicate: false },
    startNotifications: async () => notify,
  });
  const payload: { bytes: Uint8Array; at: number }[] = [];
  let statusWrites = 0;
  let chunkWrites = 0;
  const write = Object.assign(new EventTarget(), {
    uuid: WRITE_UUID,
    value: null,
    properties: { write: true, notify: false, indicate: false },
    startNotifications: async () => write,
    writeValueWithResponse: async (value: Uint8Array) => {
      if (value.length === 2 && value[0] === 0x1b && value[1] === 0x68) {
        if (silent) return;
        const status = statuses[statusWrites] ?? 0;
        statusWrites++;
        setTimeout(() => {
          notify.value = new DataView(Uint8Array.of(status).buffer);
          notify.dispatchEvent(new Event("characteristicvaluechanged"));
        }, 10);
        return;
      }
      chunkWrites++;
      if (chunkWrites === failChunkAt) throw new Error("GATT operation failed");
      payload.push({ bytes: value.slice(), at: Date.now() });
    },
  });
  const device = new EventTarget() as EventTarget & {
    name: string;
    gatt: {
      connected: boolean;
      connect: () => Promise<unknown>;
      disconnect: () => void;
      getPrimaryService: () => Promise<{ getCharacteristics: () => Promise<unknown[]> }>;
    };
  };
  device.name = "Y813BT-946B";
  device.gatt = {
    connected: false,
    connect: async () => {
      device.gatt.connected = true;
      return device.gatt;
    },
    disconnect: () => {
      device.gatt.connected = false;
    },
    getPrimaryService: async () => ({ getCharacteristics: async () => [notify, write] }),
  };
  return { device, payload };
}

async function loadPrinter(device: EventTarget) {
  vi.resetModules();
  Object.defineProperty(navigator, "bluetooth", {
    configurable: true,
    value: { getDevices: async () => [device], requestDevice: vi.fn() },
  });
  return import("@/lib/labelPrinter");
}

function job(size: number, fill: number): Uint8Array {
  return new Uint8Array(size).fill(fill);
}

async function settle<T>(promise: Promise<T>): Promise<T> {
  const result = promise.then(
    (value) => ({ ok: true as const, value }),
    (error: unknown) => ({ ok: false as const, error })
  );
  await vi.runAllTimersAsync();
  const outcome = await result;
  if (!outcome.ok) throw outcome.error;
  return outcome.value;
}

describe("label printer over Web Bluetooth", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("sends every label in acknowledged chunks and leaves the feed gap between labels", async () => {
    const { device, payload } = fakePrinter({ statuses: [0, 0x01, 0] });
    const printer = await loadPrinter(device);
    const first = job(600, 1);
    const second = job(300, 2);

    const outcome = await settle(printer.printLabelJobs([first, second]));

    expect(outcome).toEqual({ printed: 2, warning: null });
    expect(payload.every((chunk) => chunk.bytes.length <= 244)).toBe(true);
    const sent = payload.flatMap((chunk) => Array.from(chunk.bytes));
    expect(sent).toEqual([...first, ...second]);
    const lastOfFirst = payload.filter((chunk) => chunk.bytes[0] === 1).at(-1)!;
    const firstOfSecond = payload.find((chunk) => chunk.bytes[0] === 2)!;
    expect(firstOfSecond.at - lastOfFirst.at).toBeGreaterThanOrEqual(printer.INTER_LABEL_MS);
  });

  it("refuses to print when the printer reports it is out of labels", async () => {
    const { device, payload } = fakePrinter({ statuses: [0x04, 0x04, 0x04, 0x04] });
    const printer = await loadPrinter(device);

    await expect(settle(printer.printLabelJobs([job(100, 1)]))).rejects.toThrow("out of labels");
    expect(payload).toHaveLength(0);
  });

  it("after a dropped write, resends only the labels that never went out", async () => {
    const { device, payload } = fakePrinter({ failChunkAt: 4 });
    const printer = await loadPrinter(device);
    const first = job(244 * 2, 1);
    const second = job(244 * 2, 2);

    const outcome = await settle(printer.printLabelJobs([first, second]));

    expect(outcome.printed).toBe(2);
    expect(payload.filter((chunk) => chunk.bytes[0] === 1)).toHaveLength(2);
    const resent = payload.slice(-2).flatMap((chunk) => Array.from(chunk.bytes));
    expect(resent).toEqual([...second]);
  });

  it("drops a Mac classic pairing Chrome can't use and asks for the printer again", async () => {
    const { device: printer } = fakePrinter({ statuses: [0] });
    const classic = Object.assign(new EventTarget(), {
      name: "Y813BT-946B",
      gatt: {
        connected: false,
        connect: () => Promise.reject(new DOMException("Unsupported device.", "NetworkError")),
        disconnect: () => undefined,
        getPrimaryService: () => Promise.reject(new Error("unreachable")),
      },
      forget: vi.fn(async () => undefined),
    });
    vi.resetModules();
    const requestDevice = vi.fn().mockResolvedValueOnce(classic).mockResolvedValueOnce(printer);
    Object.defineProperty(navigator, "bluetooth", {
      configurable: true,
      value: { getDevices: async () => [], requestDevice },
    });
    const labelPrinter = await import("@/lib/labelPrinter");

    await expect(settle(labelPrinter.connectLabelPrinter())).rejects.toThrow("Forget This Device");
    expect(classic.forget).toHaveBeenCalledOnce();

    await settle(labelPrinter.connectLabelPrinter());
    expect(requestDevice).toHaveBeenCalledTimes(2);
  });

  it("on page load, a remembered classic pairing shows the fix and is dropped", async () => {
    const classic = Object.assign(new EventTarget(), {
      name: "Y813BT-946B",
      gatt: {
        connected: false,
        connect: () => Promise.reject(new DOMException("Unsupported device.", "NetworkError")),
        disconnect: () => undefined,
        getPrimaryService: () => Promise.reject(new Error("unreachable")),
      },
      forget: vi.fn(async () => undefined),
    });
    const labelPrinter = await loadPrinter(classic);

    await settle(labelPrinter.reconnectRememberedPrinter());

    expect(classic.forget).toHaveBeenCalledOnce();
    const { result } = renderHook(() => labelPrinter.useLabelPrinter());
    expect(result.current).toEqual({ kind: "disconnected", error: expect.stringContaining("Forget This Device") });
  });
  it("offers any printer on the label-printer Bluetooth service, not just Y813 names", async () => {
    const { device: printer } = fakePrinter({ statuses: [0] });
    printer.name = "LabelBox-22";
    vi.resetModules();
    const requestDevice = vi.fn().mockResolvedValue(printer);
    Object.defineProperty(navigator, "bluetooth", {
      configurable: true,
      value: { getDevices: async () => [], requestDevice },
    });
    const labelPrinter = await import("@/lib/labelPrinter");

    await settle(labelPrinter.connectLabelPrinter());

    expect(requestDevice).toHaveBeenCalledWith({
      filters: [{ namePrefix: "Y813" }, { services: ["49535343-fe7d-4ae5-8fa9-9fafd205e455"] }],
      optionalServices: ["49535343-fe7d-4ae5-8fa9-9fafd205e455"],
    });
    const { result } = renderHook(() => labelPrinter.useLabelPrinter());
    expect(result.current).toEqual({ kind: "ready", name: "LabelBox-22" });
  });

  it("says a device without the label printer service is not compatible, and forgets it", async () => {
    const speaker = Object.assign(new EventTarget(), {
      name: "Speaker",
      gatt: {
        connected: false,
        connect: async () => speaker.gatt,
        disconnect: vi.fn(),
        getPrimaryService: () => Promise.reject(new DOMException("No Services matching UUID", "NotFoundError")),
      },
      forget: vi.fn(async () => undefined),
    });
    vi.resetModules();
    Object.defineProperty(navigator, "bluetooth", {
      configurable: true,
      value: { getDevices: async () => [], requestDevice: vi.fn().mockResolvedValue(speaker) },
    });
    const labelPrinter = await import("@/lib/labelPrinter");

    await expect(settle(labelPrinter.connectLabelPrinter())).rejects.toThrow(labelPrinter.INCOMPATIBLE_MESSAGE);
    expect(speaker.forget).toHaveBeenCalledOnce();
  });

  it("treats a non-Y813 device that never answers the status check as incompatible", async () => {
    const { device: silent } = fakePrinter({ silent: true });
    silent.name = "OtherPrinter";
    const forget = vi.fn(async () => undefined);
    Object.assign(silent, { forget });
    vi.resetModules();
    Object.defineProperty(navigator, "bluetooth", {
      configurable: true,
      value: { getDevices: async () => [], requestDevice: vi.fn().mockResolvedValue(silent) },
    });
    const labelPrinter = await import("@/lib/labelPrinter");

    await expect(settle(labelPrinter.connectLabelPrinter())).rejects.toThrow(labelPrinter.INCOMPATIBLE_MESSAGE);
    expect(forget).toHaveBeenCalledOnce();
  });
});
