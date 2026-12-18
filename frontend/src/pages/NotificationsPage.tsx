import { Toast } from "@/components/inventory/Toast";
import { refreshNotificationCount } from "@/hooks/useNotificationCount";
import { useToast } from "@/hooks/useToast";
import {
  getNotifications,
  getVapidPublicKey,
  markAllNotificationsRead,
  markNotificationRead,
  sendTestNotification,
  subscribeToPush,
} from "@/lib/api";
import type { AppNotification, NotificationLevel, PushSubscriptionPayload } from "@/types";
import { AlertCircle, AlertTriangle, Bell, BellRing, Check, CheckCheck, Info, Loader2, Smartphone } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

declare global {
  interface Navigator {
    standalone?: boolean;
  }
}

const LEVEL_STYLE: Record<NotificationLevel, { icon: typeof Bell; accent: string; surface: string }> = {
  info: { icon: Info, accent: "text-blue-400", surface: "bg-blue-500/10" },
  warning: { icon: AlertTriangle, accent: "text-amber-400", surface: "bg-amber-500/10" },
  error: { icon: AlertCircle, accent: "text-red-400", surface: "bg-red-500/10" },
  success: { icon: Check, accent: "text-green-400", surface: "bg-green-500/10" },
};

function relativeTime(iso: string): string {
  const seconds = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 1000));
  if (seconds < 60) return "just now";
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86_400) return `${Math.floor(seconds / 3600)}h ago`;
  if (seconds < 604_800) return `${Math.floor(seconds / 86_400)}d ago`;
  return new Date(iso).toLocaleDateString([], { month: "short", day: "numeric" });
}

function base64Url(bytes: ArrayBuffer): string {
  const binary = Array.from(new Uint8Array(bytes), (byte) => String.fromCharCode(byte)).join("");
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function applicationServerKey(value: string): Uint8Array<ArrayBuffer> {
  const padded = value
    .replace(/-/g, "+")
    .replace(/_/g, "/")
    .padEnd(Math.ceil(value.length / 4) * 4, "=");
  const decoded = atob(padded);
  return Uint8Array.from(decoded, (character) => character.charCodeAt(0));
}

function pushPayload(subscription: PushSubscription): PushSubscriptionPayload {
  const p256dh = subscription.getKey("p256dh");
  const auth = subscription.getKey("auth");
  if (!p256dh || !auth) throw new Error("The browser returned an incomplete push subscription");
  return { endpoint: subscription.endpoint, keys: { p256dh: base64Url(p256dh), auth: base64Url(auth) } };
}

function permissionLabel(permission: NotificationPermission | "unsupported", subscribed: boolean): string {
  if (permission === "unsupported") return "Not supported by this browser";
  if (permission === "denied") return "Blocked in device settings";
  if (permission === "granted" && subscribed) return "Enabled on this device";
  if (permission === "granted") return "Permission granted, setup incomplete";
  return "Not enabled";
}

export default function NotificationsPage() {
  const { toast, showToast } = useToast();
  const [items, setItems] = useState<AppNotification[]>([]);
  const [unreadCount, setUnreadCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [pushBusy, setPushBusy] = useState(false);
  const [testBusy, setTestBusy] = useState(false);
  const [subscribed, setSubscribed] = useState(false);
  const supported = "Notification" in window && "serviceWorker" in navigator && "PushManager" in window;
  const [permission, setPermission] = useState<NotificationPermission | "unsupported">(
    supported ? Notification.permission : "unsupported"
  );
  const isIos = /iPad|iPhone|iPod/.test(navigator.userAgent);
  const isStandalone = window.matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;

  const load = useCallback(async () => {
    try {
      const result = await getNotifications();
      setItems(result.notifications);
      setUnreadCount(result.unread_count);
    } catch {
      showToast("Couldn't load notifications", "error");
    } finally {
      setLoading(false);
    }
  }, [showToast]);

  useEffect(() => {
    void load();
    if (supported) {
      navigator.serviceWorker.ready
        .then((registration) => registration.pushManager.getSubscription())
        .then((subscription) => setSubscribed(subscription !== null))
        .catch(() => setSubscribed(false));
    }
  }, [load, supported]);

  const enablePush = async () => {
    setPushBusy(true);
    try {
      const nextPermission = await Notification.requestPermission();
      setPermission(nextPermission);
      if (nextPermission !== "granted") return;

      const registration = await navigator.serviceWorker.ready;
      const existing = await registration.pushManager.getSubscription();
      const subscription =
        existing ??
        (await registration.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: applicationServerKey(await getVapidPublicKey()),
        }));
      await subscribeToPush(pushPayload(subscription));
      setSubscribed(true);
      showToast("Notifications enabled on this device", "success");
    } catch {
      showToast("Couldn't enable notifications", "error");
    } finally {
      setPushBusy(false);
    }
  };

  const markRead = async (item: AppNotification) => {
    if (item.read_at) return;
    try {
      await markNotificationRead(item.id);
      const readAt = new Date().toISOString();
      setItems((current) => current.map((row) => (row.id === item.id ? { ...row, read_at: readAt } : row)));
      setUnreadCount((count) => Math.max(0, count - 1));
      void refreshNotificationCount();
    } catch {
      showToast("Couldn't mark notification read", "error");
    }
  };

  const markAllRead = async () => {
    try {
      await markAllNotificationsRead();
      const readAt = new Date().toISOString();
      setItems((current) => current.map((row) => ({ ...row, read_at: row.read_at ?? readAt })));
      setUnreadCount(0);
      void refreshNotificationCount();
    } catch {
      showToast("Couldn't mark notifications read", "error");
    }
  };

  const sendTest = async () => {
    setTestBusy(true);
    try {
      await sendTestNotification();
      showToast("Test notification sent", "success");
      await load();
      void refreshNotificationCount();
    } catch {
      showToast("Couldn't send test notification", "error");
    } finally {
      setTestBusy(false);
    }
  };

  return (
    <div className="mx-auto max-w-3xl px-3 pb-8 pt-2 md:px-6 md:py-6">
      <div className="mb-4 flex items-end justify-between gap-3">
        <div>
          <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-content-tertiary">Activity</p>
          <h1 className="mt-1 text-2xl font-bold tracking-tight text-content-primary">Notifications</h1>
        </div>
        {unreadCount > 0 && (
          <button
            onClick={() => void markAllRead()}
            className="flex items-center gap-1.5 rounded-lg px-2.5 py-2 text-xs font-semibold text-accent hover:bg-overlay/[0.05]"
          >
            <CheckCheck size={15} />
            Mark all read
          </button>
        )}
      </div>

      <section className="mb-6 overflow-hidden rounded-2xl border border-overlay/[0.08] bg-surface shadow-panel">
        <div className="flex items-start gap-3 p-4">
          <div className="rounded-xl bg-accent/10 p-2.5 text-accent">
            <BellRing size={21} />
          </div>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-semibold text-content-primary">Push notifications</h2>
                <p className="mt-0.5 text-xs text-content-muted">{permissionLabel(permission, subscribed)}</p>
              </div>
              <span className={`h-2.5 w-2.5 rounded-full ${subscribed ? "bg-green-400" : "bg-content-faint"}`} />
            </div>
            {isIos && !isStandalone && (
              <div className="mt-3 flex gap-2 rounded-lg bg-amber-500/10 px-3 py-2.5 text-xs leading-relaxed text-amber-500">
                <Smartphone size={16} className="mt-0.5 flex-shrink-0" />
                Add this app to your Home Screen first. iPhone only allows web push from the installed app.
              </div>
            )}
            <div className="mt-4 flex flex-wrap gap-2">
              <button
                onClick={() => void enablePush()}
                disabled={!supported || permission === "denied" || pushBusy || (isIos && !isStandalone)}
                className="btn-primary flex items-center gap-2 disabled:cursor-not-allowed disabled:opacity-45"
              >
                {pushBusy ? <Loader2 size={15} className="animate-spin" /> : <Bell size={15} />}
                {subscribed ? "Refresh device subscription" : "Enable notifications on this device"}
              </button>
              <button
                onClick={() => void sendTest()}
                disabled={!subscribed || testBusy}
                className="btn-secondary flex items-center gap-2 disabled:cursor-not-allowed disabled:opacity-45"
              >
                {testBusy && <Loader2 size={15} className="animate-spin" />}
                Send test
              </button>
            </div>
          </div>
        </div>
      </section>

      <section
        aria-label="Notification history"
        className="overflow-hidden rounded-2xl border border-overlay/[0.08] bg-surface shadow-panel"
      >
        {loading ? (
          <div className="flex min-h-40 items-center justify-center">
            <Loader2 size={22} className="animate-spin text-content-muted" />
          </div>
        ) : items.length === 0 ? (
          <div className="flex min-h-48 flex-col items-center justify-center px-6 text-center">
            <Bell size={26} className="mb-3 text-content-faint" />
            <p className="text-sm font-medium text-content-secondary">No notifications yet</p>
            <p className="mt-1 text-xs text-content-muted">Job alerts and device tests will appear here.</p>
          </div>
        ) : (
          items.map((item, index) => {
            const style = LEVEL_STYLE[item.level] ?? LEVEL_STYLE.info;
            const Icon = style.icon;
            return (
              <button
                key={item.id}
                onClick={() => void markRead(item)}
                className={`relative flex w-full items-start gap-3 px-4 py-4 text-left transition-colors hover:bg-overlay/[0.025] ${index ? "border-t border-overlay/[0.06]" : ""} ${item.read_at ? "" : "bg-accent/[0.035]"}`}
              >
                {!item.read_at && <span className="absolute left-0 top-0 h-full w-0.5 bg-accent" />}
                <span className={`mt-0.5 rounded-lg p-2 ${style.surface} ${style.accent}`}>
                  <Icon size={16} />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="flex items-start justify-between gap-3">
                    <span className={`text-sm text-content-primary ${item.read_at ? "font-medium" : "font-semibold"}`}>
                      {item.title}
                    </span>
                    <time className="flex-shrink-0 text-[11px] text-content-faint" dateTime={item.created_at}>
                      {relativeTime(item.created_at)}
                    </time>
                  </span>
                  <span className="mt-1 block text-sm leading-relaxed text-content-muted">{item.body}</span>
                  {!item.read_at && <span className="mt-2 block text-[11px] font-semibold text-accent">Mark read</span>}
                </span>
              </button>
            );
          })
        )}
      </section>
      <Toast toast={toast} />
    </div>
  );
}
