import { useEffect, useRef, type MouseEvent, type PointerEvent } from "react";

const HOLD_DELAY_MS = 350;
const REPEAT_MS = 50;

/**
 * Button props that run `action` once on press and then repeatedly while the
 * button is held (mouse or touch). Keyboard activation (Enter/Space) runs it
 * once per press via the click that follows.
 */
export function useHoldRepeat(action: () => void) {
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const stop = () => {
    clearTimeout(timer.current);
    clearInterval(timer.current);
    timer.current = undefined;
  };

  useEffect(() => stop, []);

  return {
    onPointerDown: (e: PointerEvent<HTMLButtonElement>) => {
      if (e.pointerType === "mouse" && e.button !== 0) return;
      stop();
      action();
      timer.current = setTimeout(() => {
        timer.current = setInterval(action, REPEAT_MS);
      }, HOLD_DELAY_MS);
    },
    onPointerUp: stop,
    onPointerLeave: stop,
    onPointerCancel: stop,
    // A pointer press already acted; `detail` is 0 only for keyboard-made clicks.
    onClick: (e: MouseEvent<HTMLButtonElement>) => {
      if (e.detail === 0) action();
    },
    onContextMenu: (e: MouseEvent<HTMLButtonElement>) => e.preventDefault(),
  };
}
