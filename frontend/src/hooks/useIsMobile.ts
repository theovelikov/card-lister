import { useMediaQuery } from "./useMediaQuery";

/** True below Tailwind's `md` breakpoint — i.e. phone layout. */
export function useIsMobile(): boolean {
  return !useMediaQuery("(min-width: 768px)");
}
