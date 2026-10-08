import { defineStore } from "pinia";
import { api } from "@/api/client";
import type { UserPublic } from "@/api/client";
import { readStorage, writeStorage } from "@/utils/storage";

function readUser(): UserPublic | null {
  try {
    const user = JSON.parse(readStorage("viewer_user") ?? "null");
    if (!user || typeof user.username !== "string" || typeof user.is_superuser !== "boolean"
      || !Array.isArray(user.permissions) || !user.permissions.every((p: unknown) => typeof p === "string")) return null;
    return user;
  } catch { return null; }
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
      const u = this.user;
      if (!u) return false;
      if (u.is_superuser || u.permissions.includes("*")) return true;
      if (u.permissions.includes(key)) return true;
      const ns = key.split(".")[0] + ".*";
      return u.permissions.includes(ns);
    },
    async login(username: string, password: string) {
      const data = await api.login(username, password);
      this.token = data.token;
      this.user = data.user;
      writeStorage("viewer_token", data.token);
      writeStorage("viewer_user", JSON.stringify(data.user));
    },
    async register(username: string, password: string, displayName = "") {
      const data = await api.register(username, password, displayName);
      this.token = data.token;
      this.user = data.user;
      writeStorage("viewer_token", data.token);
      writeStorage("viewer_user", JSON.stringify(data.user));
    },
    async refreshMe() {
      try {
        this.user = await api.me();
        writeStorage("viewer_user", JSON.stringify(this.user));
      } catch {
        /* 401 handled by interceptor */
      }
    },
    logout() {
      this.token = "";
      this.user = null;
      writeStorage("viewer_token", null);
      writeStorage("viewer_user", null);
    },
  },
});
