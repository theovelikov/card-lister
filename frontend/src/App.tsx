import { IS_LOCAL_DEV } from "@/lib/mode";
import { ChevronLeft, Database, Loader2, PanelLeftClose, PanelLeftOpen } from "lucide-react";
import { lazy, Suspense, useState } from "react";
import { Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import BackgroundOverlay from "./components/BackgroundOverlay";
import ErrorBoundary from "./components/ErrorBoundary";
import { GlobalDropOverlay } from "./components/GlobalDropOverlay";
import { GlobalIdentificationPill } from "./components/GlobalIdentificationPill";
import { MobileTabBar } from "./components/mobile/MobileTabBar";
import { NavigationBlockerDialog } from "./components/NavigationBlockerDialog";
import { OverlayPicker } from "./components/OverlayPicker";
import ProtectedRoute from "./components/ProtectedRoute";
import { SetupFlow } from "./components/setup/SetupFlow";
import { SidebarLogo } from "./components/SidebarLogo";
import { SidebarNav } from "./components/SidebarNav";
import SubscriptionGate from "./components/SubscriptionGate";
import { ThemePicker } from "./components/ThemePicker";
import { UserSection } from "./components/UserSection";
import { AppInfoProvider, useAppInfo } from "./hooks/useAppInfo";
import { AppProvider, useAppState } from "./hooks/useAppState";
import { useAuth } from "./hooks/useAuth";
import { BackgroundOverlayProvider } from "./hooks/useBackgroundOverlay";
import { NavigationGuardProvider } from "./hooks/useNavigationGuard";
import { usePersistentState } from "./hooks/usePersistentState";
import { APP_VERSION } from "./lib/constants";
import LoginPage from "./pages/LoginPage";
import { RestockPage } from "./pages/optionalPages";
import UploadPage from "./pages/UploadPage";

// Everything below is split out of the entry chunk. Loading all routes up
// front meant a phone downloaded ~444 kB gzipped before first paint — most of
// it recharts, which only the Inventory route uses. UploadPage ("/") and
// LoginPage stay eager because one of them is always the first screen.
const CardkingdomQueuePage = lazy(() => import("./pages/CardkingdomQueuePage"));
const ChannelsPage = lazy(() => import("./pages/ChannelsPage"));
const GraderPage = lazy(() => import("./pages/GraderPage"));
const HistoryPage = lazy(() => import("./pages/HistoryPage"));
const InventoryPage = lazy(() => import("./pages/InventoryPage"));
const LandingPage = lazy(() => import("./pages/LandingPage"));
const LookupPage = lazy(() => import("./pages/LookupPage"));
const MorePage = lazy(() => import("./pages/MorePage"));
const NotificationsPage = lazy(() => import("./pages/NotificationsPage"));
const PrintLabelPage = lazy(() => import("./pages/PrintLabelPage"));
const ShipPage = lazy(() => import("./pages/ShipPage"));
const ReviewPage = lazy(() => import("./pages/ReviewPage"));
const SettingsPage = lazy(() => import("./pages/SettingsPage"));
const SubscribePage = lazy(() => import("./pages/SubscribePage"));
const TcgplayerInventoryPage = lazy(() => import("./pages/TcgplayerInventoryPage"));
const BusinessPoliciesTab = lazy(() => import("./pages/settings/BusinessPoliciesTab"));
const EbayAccountTab = lazy(() => import("./pages/settings/EbayAccountTab"));
const ListingsTab = lazy(() => import("./pages/settings/ListingsTab"));
const AppTab = lazy(() => import("./pages/settings/AppTab"));
const PricingTab = lazy(() => import("./pages/settings/PricingTab"));
const StorageTab = lazy(() => import("./pages/settings/StorageTab"));

const SIDEBAR_KEY = "pokemon-lister-sidebar";

function LoadingScreen() {
  return (
    <div className="flex h-full items-center justify-center">
      <div className="flex flex-col items-center gap-3">
        <Loader2 size={28} className="animate-spin text-accent" />
        <p className="text-sm text-content-muted">Loading session...</p>
      </div>
    </div>
  );
}

function SessionRedirect() {
  const { state, isRestoringSession } = useAppState();
  if (isRestoringSession) return <LoadingScreen />;
  if (state.activeSessionId) {
    return <Navigate to={`/review/${state.activeSessionId}`} replace />;
  }
  return <Navigate to="/sessions" replace />;
}

function AppRoutes() {
  const { isRestoringSession } = useAppState();
  const { loaded, devMode } = useAppInfo();

  if (isRestoringSession || !loaded) {
    return <LoadingScreen />;
  }

  return (
    <Suspense fallback={<LoadingScreen />}>
      <Routes>
        <Route path="/" element={<UploadPage />} />
        <Route path="/review/:sessionId" element={<ReviewPage />} />
        <Route path="/review" element={<SessionRedirect />} />
        <Route path="/export" element={<SessionRedirect />} />
        <Route path="/sessions" element={<HistoryPage />} />
        {/* Old path — keeps existing bookmarks and phone links working. */}
        <Route path="/history" element={<Navigate to="/sessions" replace />} />
        <Route path="/inventory" element={<InventoryPage />} />
        <Route path="/tcgplayer" element={<TcgplayerInventoryPage />} />
        <Route path="/channels" element={<ChannelsPage />} />
        <Route path="/cardkingdom" element={<CardkingdomQueuePage />} />
        <Route path="/print-label" element={<PrintLabelPage />} />
        <Route path="/ship" element={<ShipPage />} />
        <Route path="/lookup" element={<LookupPage />} />
        <Route path="/grader" element={<GraderPage />} />
        {devMode && RestockPage && <Route path="/restock" element={<RestockPage />} />}
        <Route path="/more" element={<MorePage />} />
        <Route path="/notifications" element={<NotificationsPage />} />
        <Route path="/settings" element={<SettingsPage />}>
          <Route index element={<Navigate to="listings" replace />} />
          <Route path="listings" element={<ListingsTab />} />
          <Route path="pricing" element={<PricingTab />} />
          <Route path="policies" element={<BusinessPoliciesTab />} />
          <Route path="storage" element={<StorageTab />} />
          <Route path="ebay" element={<EbayAccountTab />} />
          <Route path="app" element={<AppTab />} />
        </Route>
      </Routes>
    </Suspense>
  );
}

function SidebarContent({ sidebarOpen, toggleSidebar }: { sidebarOpen: boolean; toggleSidebar: () => void }) {
  return (
    <>
      <div className={`flex items-center py-4 ${sidebarOpen ? "gap-3 px-5" : "flex-col gap-2 px-0"}`}>
        {!sidebarOpen && (
          <button
            onClick={toggleSidebar}
            className="rounded-md p-1 text-content-muted transition-colors hover:bg-overlay/[0.06] hover:text-content-secondary"
            title="Expand sidebar"
          >
            <PanelLeftOpen size={14} />
          </button>
        )}
        <SidebarLogo />
        {sidebarOpen && (
          <>
            <div className="min-w-0 flex-1">
              <h1 className="whitespace-nowrap text-sm font-semibold leading-tight text-content-primary">
                Card Lister
              </h1>
              <p className="whitespace-nowrap text-[11px] text-content-muted">Pokémon & Magic</p>
            </div>
            <button
              onClick={toggleSidebar}
              className="hidden rounded-md p-1 text-content-muted transition-colors hover:bg-overlay/[0.06] hover:text-content-secondary md:block"
              title="Collapse sidebar"
            >
              <PanelLeftClose size={14} />
            </button>
          </>
        )}
      </div>

      <SidebarNav sidebarOpen={sidebarOpen} />

      <div className={`border-t border-overlay/[0.06] py-3 ${sidebarOpen ? "px-3" : "px-1.5"}`}>
        <div className={`flex flex-col gap-1 ${sidebarOpen ? "" : "items-center"}`}>
          <UserSection collapsed={!sidebarOpen} />
          {sidebarOpen && (
            <div className="flex items-center justify-between">
              <OverlayPicker />
              <p className="text-xs text-content-faint">v{APP_VERSION}</p>
            </div>
          )}
          <ThemePicker collapsed={!sidebarOpen} />
        </div>
      </div>
    </>
  );
}

/** Label for the phone's back link on pushed routes. */
const ROUTE_TITLES: Record<string, string> = {
  "/": "New Scan",
  "/sessions": "Sessions",
  "/inventory": "Inventory",
  "/tcgplayer": "TCGplayer",
  "/channels": "Channels",
  "/cardkingdom": "Card Kingdom",
  "/print-label": "Print Label",
  "/settings": "Settings",
  "/notifications": "Notifications",
  "/grader": "Virtual Grader",
};

function routeTitle(pathname: string) {
  if (pathname.startsWith("/settings")) return "Settings";
  return ROUTE_TITLES[pathname] ?? "Card Lister";
}

/** Tab roots have no "up" — everything else gets a back chevron. */
const TAB_ROOTS = new Set(["/ship", "/lookup", "/more"]);

function isTabRoot(pathname: string) {
  return TAB_ROOTS.has(pathname) || pathname === "/review" || pathname.startsWith("/review/");
}

function LimitedModeBanner({ onResume }: { onResume: () => void }) {
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 border-b border-amber-500/20 bg-amber-500/[0.08] px-4 py-2 text-sm">
      <Database size={15} className="shrink-0 text-amber-500" />
      <span className="flex-1 text-content-primary">
        Limited mode — the card database isn't installed, so scans can't be recognized yet.
      </span>
      <button onClick={onResume} className="btn-secondary py-1 text-xs">
        Resume setup
      </button>
    </div>
  );
}

function useSetupGate() {
  const { info, loaded, refresh } = useAppInfo();
  const [dismissed, setDismissed] = usePersistentState("setup-dismissed", false);
  const navigate = useNavigate();
  const needsSetup = loaded && !info.card_db.installed;

  const finish = async () => {
    setDismissed(true);
    await refresh();
    navigate("/");
  };

  return {
    showSetup: needsSetup && !dismissed,
    showBanner: needsSetup && dismissed,
    dismiss: () => setDismissed(true),
    resume: () => setDismissed(false),
    finish: () => void finish(),
  };
}

function AuthenticatedApp() {
  const [sidebarOpen, setSidebarOpen] = useState(() => {
    const stored = localStorage.getItem(SIDEBAR_KEY);
    return stored !== "collapsed";
  });
  const location = useLocation();
  const navigate = useNavigate();
  const showBack = !isTabRoot(location.pathname);
  const setup = useSetupGate();

  const toggleSidebar = () => {
    setSidebarOpen((prev) => {
      localStorage.setItem(SIDEBAR_KEY, prev ? "collapsed" : "expanded");
      return !prev;
    });
  };

  return (
    <AppProvider>
      <NavigationGuardProvider>
        <BackgroundOverlayProvider>
          <>
            <GlobalDropOverlay />
            {setup.showSetup && <SetupFlow onDismiss={setup.dismiss} onFinish={setup.finish} />}
            {/* The phone has no app-level top bar at all: the tab bar already
                  says where you are, so a persistent title row was 111px of
                  chrome repeating what the thumb could already see. The only
                  padding left up here is the status bar's own safe area, so
                  scrolling content never runs under the clock. */}
            <div className="app-shell flex flex-col pt-[env(safe-area-inset-top)] md:flex-row md:pt-0">
              {/* Desktop sidebar */}
              <nav
                className={`hidden flex-col overflow-hidden border-r border-overlay/[0.06] bg-surface backdrop-blur-xl transition-[width] duration-200 ease-out dark:bg-overlay/[0.03] md:flex ${
                  sidebarOpen ? "w-56" : "w-[52px]"
                }`}
              >
                <SidebarContent sidebarOpen={sidebarOpen} toggleSidebar={toggleSidebar} />
              </nav>

              <main className="relative flex-1 overflow-auto overscroll-contain bg-page">
                <BackgroundOverlay />
                <GlobalIdentificationPill />
                <div className="relative z-10 min-h-full">
                  {setup.showBanner && <LimitedModeBanner onResume={setup.resume} />}
                  {/* Up-navigation for pushed routes, in the content rather
                        than in fixed chrome — it scrolls away once you're
                        reading, and doubles as the page title a phone would
                        otherwise never see. */}
                  {showBack && (
                    <div className="px-2 pt-2 md:hidden">
                      <button
                        onClick={() => navigate(-1)}
                        className="-ml-1 flex h-8 items-center gap-0.5 rounded-lg pl-0.5 pr-2 text-[15px] font-semibold text-content-secondary active:bg-overlay/[0.08]"
                      >
                        <ChevronLeft size={20} />
                        {routeTitle(location.pathname)}
                      </button>
                    </div>
                  )}
                  <ErrorBoundary>
                    <AppRoutes />
                  </ErrorBoundary>
                </div>
              </main>

              <MobileTabBar />
            </div>
          </>
        </BackgroundOverlayProvider>
        <NavigationBlockerDialog />
      </NavigationGuardProvider>
    </AppProvider>
  );
}

export default function App() {
  const { isAuthenticated, isLoading } = useAuth();

  if (isLoading) {
    return (
      <div className="flex h-dvh items-center justify-center bg-page">
        <Loader2 size={28} className="animate-spin text-accent" />
      </div>
    );
  }

  return (
    <Suspense fallback={<LoadingScreen />}>
      <Routes>
        {/* Public routes */}
        <Route path="/login" element={isAuthenticated ? <Navigate to="/" replace /> : <LoginPage />} />

        {/* Landing page for unauthenticated non-local-dev users */}
        {!IS_LOCAL_DEV && !isAuthenticated && <Route path="/" element={<LandingPage />} />}

        {/* Protected routes */}
        <Route element={<ProtectedRoute />}>
          <Route path="/subscribe" element={<SubscribePage />} />
          <Route element={<SubscriptionGate />}>
            <Route
              path="/*"
              element={
                <AppInfoProvider>
                  <AuthenticatedApp />
                </AppInfoProvider>
              }
            />
          </Route>
        </Route>
      </Routes>
    </Suspense>
  );
}
