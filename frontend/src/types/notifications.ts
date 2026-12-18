export type NotificationLevel = "info" | "warning" | "error" | "success";

export interface AppNotification {
  id: number;
  key: string;
  level: NotificationLevel;
  title: string;
  body: string;
  created_at: string;
  read_at: string | null;
}

export interface NotificationsResponse {
  notifications: AppNotification[];
  unread_count: number;
}

export interface PushSubscriptionPayload {
  endpoint: string;
  keys: {
    p256dh: string;
    auth: string;
  };
}
