import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { createServer } from "vite";

let server, readStorage, writeStorage;
const originalStorage = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
before(async () => {
  server = await createServer({
    configFile: false,
    optimizeDeps: { noDiscovery: true, include: [] },
    server: { middlewareMode: true, hmr: false, watch: null },
    appType: "custom",
  });
  ({ readStorage, writeStorage } = await server.ssrLoadModule("/src/utils/storage.ts"));
});
after(async () => {
  if (originalStorage) Object.defineProperty(globalThis, "localStorage", originalStorage);
  else delete globalThis.localStorage;
  await server?.close();
});

test("quota failure still supplies the newly authenticated token to requests", () => {
  globalThis.localStorage = {
    getItem: () => null,
    setItem: () => {
      throw new Error("QuotaExceededError");
    },
  };
  writeStorage("quota-token", "new-token");
  assert.equal(readStorage("quota-token"), "new-token");
});

test("logout clears a stale persisted token even when removal is blocked", () => {
  globalThis.localStorage = {
    getItem: () => "expired-token",
    removeItem: () => {
      throw new Error("SecurityError");
    },
  };
  writeStorage("logout-token", null);
  assert.equal(readStorage("logout-token"), null);
});

test("denied reads recover the current session, and successful writes resume normal persistence", () => {
  const values = new Map();
  globalThis.localStorage = {
    getItem: () => {
      throw new Error("SecurityError");
    },
    setItem: () => {
      throw new Error("SecurityError");
    },
  };
  assert.equal(readStorage("blocked-token"), null);
  writeStorage("blocked-token", "session");
  assert.equal(readStorage("blocked-token"), "session");
  globalThis.localStorage = {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
  };
  writeStorage("blocked-token", "persisted");
  values.set("blocked-token", "another-tab");
  assert.equal(readStorage("blocked-token"), "another-tab");
});
