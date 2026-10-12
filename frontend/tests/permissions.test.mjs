import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { createServer } from "vite";
let server, hasPermission, selectPermissions;
const catalog = ["books.search", "books.explore", "users.read", "users.update"];
before(async () => {
  server = await createServer({
    configFile: false,
    optimizeDeps: { noDiscovery: true, include: [] },
    server: { middlewareMode: true, hmr: false, watch: null },
    appType: "custom",
  });
  ({ hasPermission, selectPermissions } = await server.ssrLoadModule("/src/utils/permissions.ts"));
});
after(async () => {
  await server?.close();
});
test("unchecking a group revokes its wildcard without granting new permissions", () => {
  const result = selectPermissions(
    ["books.*", "users.read"],
    ["books.search", "books.explore"],
    false,
    catalog,
  );
  assert.deepEqual(result, ["users.read"]);
  assert.equal(hasPermission(result, "books.search"), false);
});
test("removing a single wildcard permission preserves all sibling grants", () => {
  const result = selectPermissions(["books.*"], ["books.search"], false, catalog);
  assert.deepEqual(result, ["books.explore"]);
  assert.equal(hasPermission(result, "books.search"), false);
});
test("global wildcard can be narrowed to the remaining explicit catalog", () => {
  const result = selectPermissions(["*"], ["users.update"], false, catalog);
  assert.deepEqual(new Set(result), new Set(["books.search", "books.explore", "users.read"]));
  assert.equal(hasPermission(result, "users.update"), false);
});
test("checking a group adds only that group and preserves unrelated grants", () => {
  const result = selectPermissions(
    ["users.read"],
    ["books.search", "books.explore"],
    true,
    catalog,
  );
  assert.deepEqual(new Set(result), new Set(["books.search", "books.explore", "users.read"]));
});
