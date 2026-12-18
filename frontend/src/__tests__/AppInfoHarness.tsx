import { AppInfoProvider } from "@/hooks/useAppInfo";
import { BackgroundOverlayProvider } from "@/hooks/useBackgroundOverlay";
import { NavigationGuardProvider } from "@/hooks/useNavigationGuard";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router-dom";

export function AppInfoHarness({ children }: { children: ReactNode }) {
  return (
    <MemoryRouter>
      <NavigationGuardProvider>
        <BackgroundOverlayProvider>
          <AppInfoProvider>{children}</AppInfoProvider>
        </BackgroundOverlayProvider>
      </NavigationGuardProvider>
    </MemoryRouter>
  );
}
