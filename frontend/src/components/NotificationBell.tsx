import { useState, useRef, useEffect } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { Bell, Clock, Cpu, Target, X } from "lucide-react";
import { userApi } from "../api/index";

export function NotificationBell() {
  const [open, setOpen] = useState(false);
  const wrapperRef = useRef<HTMLDivElement>(null);
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const { data } = useQuery({
    queryKey: ["notifications"],
    queryFn: userApi.getNotifications,
    refetchInterval: 60000,
  });

  const seenMutation = useMutation({
    mutationFn: userApi.markNotificationsSeen,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["notifications"] }),
  });

  const dismissMutation = useMutation({
    mutationFn: userApi.dismissNotification,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["notifications"] }),
  });

  const notifications = data?.notifications ?? [];
  const unseenCount = data?.unseen_count ?? 0;

  const toggle = () => {
    const next = !open;
    setOpen(next);
    if (next && unseenCount > 0) seenMutation.mutate();
  };

  useEffect(() => {
    if (!open) return;
    const onClickOutside = (e: MouseEvent) => {
      if (wrapperRef.current && !wrapperRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", onClickOutside);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onClickOutside);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <div ref={wrapperRef} style={{ position: "relative" }}>
      <button
        onClick={toggle}
        className="btn btn-ghost"
        style={{ padding: "var(--space-2) var(--space-3)", position: "relative" }}
        title="Notifications"
        aria-label="Notifications"
        aria-expanded={open}
      >
        <Bell size={16} />
        {unseenCount > 0 && <span className="notification-bell-badge">{unseenCount}</span>}
      </button>

      {open && (
        <div className="notification-dropdown" role="dialog" aria-label="Notifications">
          <div className="notif-head">
            <strong>Notifications</strong>
            {notifications.length > 1 && (
              <button
                type="button"
                className="notif-clear"
                onClick={() => dismissMutation.mutate(notifications.map((n) => n.key))}
              >
                Clear all
              </button>
            )}
          </div>
          {notifications.length === 0 ? (
            <p className="notification-dropdown-empty">Nothing new. You are all caught up.</p>
          ) : (
            <ul className="notif-list">
              {notifications.map((n) => {
                const Icon =
                  n.kind === "apply_soon" ? Target : n.kind === "stale_followup" ? Clock : Cpu;
                return (
                  <li key={n.key} className="notif-row">
                    <button
                      type="button"
                      className="notif-main"
                      onClick={() => {
                        setOpen(false);
                        navigate(n.link);
                      }}
                    >
                      <span className={`notif-icon is-${n.kind}`} aria-hidden>
                        <Icon size={16} />
                      </span>
                      <span className="notif-text">{n.message}</span>
                    </button>
                    <button
                      type="button"
                      className="notif-x"
                      title="Dismiss"
                      aria-label={`Dismiss: ${n.message}`}
                      onClick={() => dismissMutation.mutate(n.key)}
                    >
                      <X size={15} />
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
