import { defineStore } from "pinia";
import { api } from "@/api/client";
import type { UserPublic } from "@/api/client";
import { readStorage, writeStorage } from "@/utils/storage";
import {
  applyCapabilities,
  beginCapabilitiesRefresh,
  permissionAvailable,
} from "@/services/pluginAvailability";
import { hasPermission } from "@/utils/permissions";

let userRevision = 0;

function readUser(): UserPublic | null {
  try {
    const user = JSON.parse(readStorage("viewer_user") ?? "null");
    if (
      !user ||
      typeof user.username !== "string" ||
      typeof user.is_superuser !== "boolean" ||
      !Array.isArray(user.permissions) ||
      !user.permissions.every((p: unknown) => typeof p === "string")
    )
      return null;
    return user;
  } catch {
    return null;
  }
}

export const useAuth = defineStore("auth", {
  state: () => ({
    token: readStorage("viewer_token") ?? "",
    user: readUser(),
  }),
  getters: {
    isLoggedIn: (s) => !!s.token,
    isSuperuser: (s) => !!s.user?.is_superuser,
    perms: (s) => new Set(s.user?.permissions ?? []),
  },
  actions: {
    can(key: string): boolean {
      if (!permissionAvailable(key)) return false;
      const u = this.user;
      if (!u) return false;
      return u.is_superuser || hasPermission(u.permissions, key);
    },
    setUser(user: UserPublic) {
      userRevision++;
      this.user = user;
      writeStorage("viewer_user", JSON.stringify(user));
    },
    setToken(token: string) {
      this.token = token;
      writeStorage("viewer_token", token);
    },
    async login(username: string, password: string) {
      const data = await api.login(username, password);
      this.token = data.token;
      this.setUser(data.user);
      writeStorage("viewer_token", data.token);
    },
    async register(username: string, password: string, displayName = "") {
      const data = await api.register(username, password, displayName);
      this.token = data.token;
      this.setUser(data.user);
      writeStorage("viewer_token", data.token);
    },
    async refreshMe() {
      const token = this.token;
      if (!token) return;
      const revision = ++userRevision;
      try {
        const user = await api.me();
        if (this.token === token && revision === userRevision) this.setUser(user);
      } catch {
        /* 401 handled by interceptor */
      }
    },
    async refreshCapabilities() {
      const ticket = beginCapabilitiesRefresh();
      try {
        applyCapabilities(await api.health(), ticket);
      } catch {
        /* Keep the last confirmed capabilities during an outage. */
      }
    },
    logout() {
      userRevision++;
      this.token = "";
      this.user = null;
      writeStorage("viewer_token", null);
      writeStorage("viewer_user", null);
    },
  },
});
