export const adminNavigation = [
  { to: "/admin", label: "概览", permission: "dashboard.read" },
  { to: "/admin/users", label: "用户", permission: "users.read" },
  { to: "/admin/roles", label: "权限组", permission: "roles.read" },
  { to: "/admin/sources", label: "书源", permission: "books.sources.manage" },
  { to: "/admin/rss-sources", label: "订阅源", permission: "rss.manage" },
  { to: "/admin/media-sources", label: "媒体源", permission: "media.sources.manage" },
  { to: "/admin/plugins", label: "组件", permission: "plugins.manage", superuser: true },
] as const;

export function adminHome(can: (key: string) => boolean, isSuperuser = false): string | null {
  return (
    adminNavigation.find((item) => can(item.permission) && (!("superuser" in item) || isSuperuser))
      ?.to ?? null
  );
}
