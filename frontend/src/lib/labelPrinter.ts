import { useSyncExternalStore } from "react";

const SERVICE = "49535343-fe7d-4ae5-8fa9-9fafd205e455";
const CHARACTERISTICS = ["49535343-1e4d-4bd9-ba61-23c647249616", "49535343-8841-43f4-a8d4-ecbe34729bb3"];
const NAME_PREFIX = "Y813";
const STATUS_COMMAND = new Uint8Array([0x1b, 0x68]);
const CHUNK_BYTES = 244;
const CONNECT_TIMEOUT_MS = 15_000;
const STATUS_TIMEOUT_MS = 5_000;
const COMPLETION_TIMEOUT_MS = 45_000;
const COMPLETION_POLL_MS = 250;
const COMPLETION_QUIET_MS = 1_500;
const PRINTING_BIT = 0x01;
const ATTEMPTS = 4;
const RETRY_BACKOFF_MS = 2_000;
const LOCK_NAME = "y813-label-printer";

export const INTER_LABEL_MS = 4_500;

interface GattCharacteristic extends EventTarget {
  uuid: string;
  value: DataView | null;
  properties: { write: boolean; notify: boolean; indicate: boolean };
  startNotifications(): Promise<GattCharacteristic>;
  writeValueWithResponse(value: Uint8Array): Promise<void>;
}

interface GattServer {
  connected: boolean;
  connect(): Promise<GattServer>;
  disconnect(): void;
  getPrimaryService(service: string): Promise<{ getCharacteristics(): Promise<GattCharacteristic[]> }>;
}

export interface BluetoothDeviceLike extends EventTarget {
  name?: string;
  gatt?: GattServer;
  forget?(): Promise<void>;
}

export interface BluetoothLike {
  getDevices?: () => Promise<BluetoothDeviceLike[]>;
  requestDevice(options: {
    filters: ({ namePrefix: string } | { services: string[] })[];
    optionalServices: string[];
  }): Promise<BluetoothDeviceLike>;
}

export class PrinterFault extends Error {}

class IncompatiblePrinter extends Error {}

export type LabelPrinterState =
  | { kind: "unsupported" }
  | { kind: "disconnected"; error: string | null }
  | { kind: "connecting" }
  | { kind: "ready"; name: string }
  | { kind: "printing"; name: string; printed: number; total: number };

export interface PrintOutcome {
  printed: number;
  warning: string | null;
}

interface Link {
  device: BluetoothDeviceLike;
  write: GattCharacteristic;
  fault: string | null;
  waiter: ((status: number) => void) | null;
}

const CLASSIC_PAIRING_MESSAGE =
  "Your Mac has the label printer paired in System Settings, which Chrome can't use. In System Settings → Bluetooth, click ⓘ next to Y813BT and choose Forget This Device, then connect again.";

export const INCOMPATIBLE_MESSAGE =
  "That Bluetooth device isn't a label printer Card Lister can drive. It prints to Y813BT-compatible TSPL label printers; pick one of those instead.";

export const EMPTY_CHOOSER_MESSAGE =
  "No label printer was chosen. If the list was empty, check that the printer is on and that Google Chrome is allowed in Bluetooth settings, then quit and reopen Chrome.";
export const BLUETOOTH_SETTINGS_URL = "x-apple.systempreferences:com.apple.preference.security?Privacy_Bluetooth";

const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

function withTimeout<T>(promise: Promise<T>, ms: number, message: string): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(message)), ms);
    promise.then(
      (value) => {
        clearTimeout(timer);
        resolve(value);
      },
      (error: unknown) => {
        clearTimeout(timer);
        reject(error instanceof Error || error instanceof DOMException ? error : new Error(String(error)));
      }
    );
  });
}

export function faultFor(status: number): string | null {
  if (status & 0x02) return "The label printer's lid is open.";
  if (status & 0x04) return "The label printer is out of labels.";
  if (status & 0x08) return "The label printer's battery is low. Charge it and try again.";
  return null;
}

function bluetooth(): BluetoothLike | null {
  const candidate = (navigator as Navigator & { bluetooth?: BluetoothLike }).bluetooth;
  return candidate ?? null;
}

let state: LabelPrinterState = bluetooth() ? { kind: "disconnected", error: null } : { kind: "unsupported" };
let device: BluetoothDeviceLike | null = null;
let link: Link | null = null;
const listeners = new Set<() => void>();

function setState(next: LabelPrinterState) {
  state = next;
  listeners.forEach((listener) => listener());
}

function deviceName(): string {
  return device?.name || "Label printer";
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function useLabelPrinter(): LabelPrinterState {
  return useSyncExternalStore(subscribe, () => state);
}

function onDisconnected() {
  link = null;
  if (state.kind !== "printing") setState({ kind: "disconnected", error: null });
}

async function findDevice(interactive: boolean): Promise<BluetoothDeviceLike | null> {
  const api = bluetooth();
  if (!api) throw new Error("This browser can't use Bluetooth. Print from Chrome on the Mac.");
  if (device) return device;
  const known = (await api.getDevices?.()) ?? [];
  const remembered = known.find((candidate) => candidate.name?.startsWith(NAME_PREFIX)) ?? known[0];
  if (remembered) return remembered;
  if (!interactive) return null;
  return api.requestDevice({
    filters: [{ namePrefix: NAME_PREFIX }, { services: [SERVICE] }],
    optionalServices: [SERVICE],
  });
}

async function openLink(target: BluetoothDeviceLike): Promise<Link> {
  if (!target.gatt) throw new Error("The label printer has no Bluetooth service.");
  const server = await withTimeout(
    target.gatt.connect(),
    CONNECT_TIMEOUT_MS,
    "The label printer didn't answer. Turn it off and on, then try again."
  );
  const service = await server.getPrimaryService(SERVICE).catch(() => {
    throw new IncompatiblePrinter(INCOMPATIBLE_MESSAGE);
  });
  const exact = (await service.getCharacteristics()).filter((c) => CHARACTERISTICS.includes(c.uuid.toLowerCase()));
  const write = exact.find((c) => c.properties.write);
  const notify = exact.find((c) => c.properties.notify || c.properties.indicate);
  if (!write || !notify || write === notify) throw new IncompatiblePrinter(INCOMPATIBLE_MESSAGE);

  const opened: Link = { device: target, write, fault: null, waiter: null };
  notify.addEventListener("characteristicvaluechanged", () => {
    const status = notify.value?.getUint8(0);
    if (status === undefined) return;
    const waiter = opened.waiter;
    if (waiter) {
      opened.waiter = null;
      waiter(status);
      return;
    }
    opened.fault = faultFor(status) ?? opened.fault;
  });
  await notify.startNotifications();
  return opened;
}

async function ensureLink(interactive: boolean): Promise<Link> {
  if (link?.device.gatt?.connected) return link;
  const found = await findDevice(interactive);
  if (!found) throw new Error("Connect the label printer first.");
  if (found !== device) {
    device?.removeEventListener("gattserverdisconnected", onDisconnected);
    found.addEventListener("gattserverdisconnected", onDisconnected);
    device = found;
  }
  link = await openLink(found);
  return link;
}

export async function connectLabelPrinter(): Promise<void> {
  if (state.kind === "printing") return;
  setState({ kind: "connecting" });
  let failure: string | null;
  try {
    const opened = await ensureLink(true);
    failure = faultFor(await probeStatus(opened));
  } catch (error) {
    failure = describe(error);
    if (isClassicPairing(error) || error instanceof IncompatiblePrinter) await forgetDevice();
  }
  setState(link ? { kind: "ready", name: deviceName() } : { kind: "disconnected", error: failure });
  if (failure) throw new Error(failure);
}

function probeStatus(target: Link): Promise<number> {
  return readStatus(target).catch((error: unknown) => {
    if (target.device.name?.startsWith(NAME_PREFIX)) throw error;
    throw new IncompatiblePrinter(INCOMPATIBLE_MESSAGE);
  });
}

export async function ensureLabelPrinter(): Promise<void> {
  if (link?.device.gatt?.connected) return;
  await connectLabelPrinter();
}

export async function reconnectRememberedPrinter(): Promise<void> {
  if (state.kind !== "disconnected") return;
  try {
    const found = await findDevice(false);
    if (!found) return;
    setState({ kind: "connecting" });
    await ensureLink(false);
    setState({ kind: "ready", name: deviceName() });
  } catch (error) {
    const classic = isClassicPairing(error);
    if (classic) await forgetDevice();
    setState({ kind: "disconnected", error: classic ? CLASSIC_PAIRING_MESSAGE : null });
  }
}

function isClassicPairing(error: unknown): boolean {
  return error instanceof DOMException && error.name === "NetworkError" && error.message === "Unsupported device.";
}

async function forgetDevice() {
  const forgotten = device;
  if (!forgotten) return;
  forgotten.removeEventListener("gattserverdisconnected", onDisconnected);
  device = null;
  link = null;
  forgotten.gatt?.disconnect();
  await forgotten.forget?.().catch(() => undefined);
}

function describe(error: unknown): string {
  if (isClassicPairing(error)) return CLASSIC_PAIRING_MESSAGE;
  if (error instanceof DOMException && error.name === "NotFoundError") return EMPTY_CHOOSER_MESSAGE;
  if (error instanceof DOMException && error.name === "SecurityError")
    return "Click a print button to connect the label printer.";
  if (error instanceof Error) return error.message;
  return String(error);
}

function readStatus(target: Link, timeoutMs = STATUS_TIMEOUT_MS): Promise<number> {
  const reply = new Promise<number>((resolve) => {
    target.waiter = resolve;
  });
  return withTimeout(
    target.write.writeValueWithResponse(STATUS_COMMAND).then(() => reply),
    timeoutMs,
    "The label printer stopped answering."
  ).finally(() => {
    target.waiter = null;
  });
}

function throwIfFault(target: Link) {
  if (target.fault) throw new PrinterFault(target.fault);
}

async function writeJob(target: Link, job: Uint8Array) {
  for (let offset = 0; offset < job.length; offset += CHUNK_BYTES) {
    throwIfFault(target);
    await target.write.writeValueWithResponse(job.subarray(offset, offset + CHUNK_BYTES));
  }
}

async function waitWatchingFaults(target: Link, ms: number) {
  const until = Date.now() + ms;
  while (Date.now() < until) {
    throwIfFault(target);
    await sleep(Math.min(250, until - Date.now()));
  }
  throwIfFault(target);
}

async function confirmLastLabel(target: Link) {
  const started = Date.now();
  let sawPrinting = false;
  for (;;) {
    const elapsed = Date.now() - started;
    if (elapsed >= COMPLETION_TIMEOUT_MS) throw new Error("The label printer didn't confirm the last label printed.");
    await sleep(COMPLETION_POLL_MS);
    const status = await readStatus(target);
    const fault = faultFor(status);
    if (fault) throw new PrinterFault(fault);
    if (status & PRINTING_BIT) {
      sawPrinting = true;
      continue;
    }
    if (sawPrinting || Date.now() - started >= COMPLETION_QUIET_MS) return;
  }
}

async function runBatch(target: Link, jobs: Uint8Array[], start: number, onWritten: (printed: number) => void) {
  target.fault = null;
  const fault = faultFor(await readStatus(target));
  if (fault) throw new PrinterFault(fault);
  for (let index = start; index < jobs.length; index++) {
    await writeJob(target, jobs[index]);
    onWritten(index + 1);
    if (index + 1 < jobs.length) await waitWatchingFaults(target, INTER_LABEL_MS);
  }
  await confirmLastLabel(target);
}

async function withPrinterLock(task: () => Promise<PrintOutcome>): Promise<PrintOutcome> {
  const locks = (navigator as Navigator & { locks?: LockManager }).locks;
  if (!locks) return task();
  return await locks.request(LOCK_NAME, task);
}

export async function printLabelJobs(
  jobs: Uint8Array[],
  onProgress?: (printed: number, total: number) => void
): Promise<PrintOutcome> {
  if (!jobs.length) throw new Error("There was nothing to print.");
  return withPrinterLock(async () => {
    const total = jobs.length;
    let printed = 0;
    const report = (count: number) => {
      printed = count;
      setState({ kind: "printing", name: deviceName(), printed, total });
      onProgress?.(printed, total);
    };
    report(0);
    let lastError: unknown = null;
    try {
      for (let attempt = 0; attempt < ATTEMPTS; attempt++) {
        try {
          const target = await ensureLink(false);
          await runBatch(target, jobs, printed, report);
          return { printed: total, warning: null };
        } catch (error) {
          lastError = error;
          if (printed >= total) {
            return {
              printed: total,
              warning: `All ${total} labels were sent, but then: ${describe(error)} Check the last label.`,
            };
          }
          if (error instanceof PrinterFault) break;
          link?.device.gatt?.disconnect();
          link = null;
          if (attempt + 1 < ATTEMPTS) await sleep(RETRY_BACKOFF_MS * (attempt + 1));
        }
      }
      const prefix = printed ? `Printed ${printed} of ${total} labels, then stopped: ` : "";
      throw new Error(`${prefix}${describe(lastError)}`);
    } finally {
      setState(
        link?.device.gatt?.connected ? { kind: "ready", name: deviceName() } : { kind: "disconnected", error: null }
      );
    }
  });
}

export function decodeJobs(base64Jobs: string[]): Uint8Array[] {
  return base64Jobs.map((job) => Uint8Array.from(atob(job), (char) => char.charCodeAt(0)));
}
