import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";
import { createPinia, setActivePinia } from "pinia";

let server, useAuth, api;
const storage = new Map();
const originalStorage = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
const user = {
  id: 1,
  username: "reader",
  display_name: "Reader",
  is_superuser: false,
  is_active: true,
  permissions: ["books.search"],
  role_ids: [2],
};
before(async () => {
  globalThis.localStorage = {
    getItem: (key) => storage.get(key) ?? null,
    setItem: (key, value) => storage.set(key, value),
    removeItem: (key) => storage.delete(key),
  };
  server = await createServer({
    configFile: false,
    resolve: { alias: { "@": fileURLToPath(new URL("../src", import.meta.url)) } },
    optimizeDeps: { noDiscovery: true, include: [] },
    server: { middlewareMode: true, hmr: false, watch: null },
    appType: "custom",
  });
  ({ useAuth } = await server.ssrLoadModule("/src/stores/auth.ts"));
  ({ api } = await server.ssrLoadModule("/src/api/client.ts"));
});
after(async () => {
  if (originalStorage) Object.defineProperty(globalThis, "localStorage", originalStorage);
  else delete globalThis.localStorage;
  await server?.close();
});
function session() {
  setActivePinia(createPinia());
  const auth = useAuth();
  auth.setToken("original");
  auth.setUser({ ...user });
  return auth;
}
function deferred() {
  let resolve;
  const promise = new Promise((done) => {
    resolve = done;
  });
  return { promise, resolve };
}
test("a late profile refresh cannot overwrite newly saved profile and permissions", async () => {
  const auth = session();
  const pending = deferred();
  api.me = () => pending.promise;
  const refresh = auth.refreshMe();
  auth.setUser({ ...user, display_name: "Saved", permissions: [] });
  pending.resolve(user);
  await refresh;
  assert.equal(auth.user.display_name, "Saved");
  assert.equal(auth.can("books.search"), false);
  assert.equal(JSON.parse(storage.get("viewer_user")).display_name, "Saved");
});
test("logout during refresh cannot restore an expired account", async () => {
  const auth = session();
  const pending = deferred();
  api.me = () => pending.promise;
  const refresh = auth.refreshMe();
  auth.logout();
  pending.resolve(user);
  await refresh;
  assert.equal(auth.user, null);
  assert.equal(auth.isLoggedIn, false);
  assert.equal(storage.has("viewer_user"), false);
});
test("the latest refresh wins even when the older request returns last", async () => {
  const auth = session();
  const older = deferred(),
    newer = deferred();
  api.me = () => older.promise;
  const first = auth.refreshMe();
  api.me = () => newer.promise;
  const second = auth.refreshMe();
  newer.resolve({ ...user, permissions: ["users.read"] });
  await second;
  older.resolve(user);
  await first;
  assert.equal(auth.can("users.read"), true);
  assert.equal(auth.can("books.search"), false);
});
test("rotating the session token prevents an old refresh from publishing", async () => {
  const auth = session();
  const pending = deferred();
  api.me = () => pending.promise;
  const refresh = auth.refreshMe();
  auth.setToken("rotated");
  auth.setUser({ ...user, display_name: "Current session" });
  pending.resolve(user);
  await refresh;
  assert.equal(auth.user.display_name, "Current session");
  assert.equal(storage.get("viewer_token"), "rotated");
});
