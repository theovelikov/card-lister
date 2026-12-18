import { useAppInfo } from "@/hooks/useAppInfo";
import { useAuth } from "@/hooks/useAuth";
import { IS_LOCAL_DEV } from "@/lib/mode";
import { LogOut, User } from "lucide-react";

export function UserSection({ collapsed }: { collapsed?: boolean }) {
  const { user, signOut } = useAuth();
  const { devMode } = useAppInfo();

  if (!user || (IS_LOCAL_DEV && !devMode)) return null;

  return (
    <button
      onClick={signOut}
      className={`flex min-h-11 items-center gap-2 rounded-lg p-1.5 transition-colors hover:bg-overlay/[0.04] md:min-h-0 ${collapsed ? "justify-center" : ""}`}
      title={collapsed ? `${user.displayName ?? user.email} — Sign out` : "Sign out"}
    >
      {user.avatarUrl ? (
        <img src={user.avatarUrl} alt="" className="h-5 w-5 flex-shrink-0 rounded-full object-cover" />
      ) : (
        <User size={14} className="flex-shrink-0 text-content-muted" />
      )}
      {!collapsed && (
        <span className="flex-1 truncate text-left text-xs text-content-secondary">
          {user.displayName ?? user.email}
        </span>
      )}
      {!collapsed && <LogOut size={12} className="flex-shrink-0 text-content-muted" />}
    </button>
  );
}
