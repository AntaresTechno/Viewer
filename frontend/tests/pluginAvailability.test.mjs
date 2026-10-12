import assert from "node:assert/strict";
import { before, after, test } from "node:test";
import { createServer } from "vite";
let server, availability;
before(async () => {
  server = await createServer({
    configFile: false,
    optimizeDeps: { noDiscovery: true, include: [] },
    server: { middlewareMode: true, hmr: false, watch: null },
    appType: "custom",
  });
  availability = await server.ssrLoadModule("/src/services/pluginAvailability.ts");
});
after(async () => {
  await server?.close();
});
test("disabled and removed plugins lose their permissions, including for wildcard users", () => {
  availability.applyCapabilities({
    plugins: { rss: false, books: true },
    permissions: { "rss.read": false, "books.content": true },
  });
  assert.equal(availability.permissionAvailable("rss.read"), false);
  assert.equal(availability.permissionAvailable("removed.read"), false);
  assert.equal(availability.permissionAvailable("books.content"), true);
  assert.equal(availability.pluginAvailable("removed"), false);
});
test("disabled pages and already-open plugin UI are unavailable while core pages remain", () => {
  availability.applyCapabilities({ plugins: { rss: false, webview: false, books: true } });
  assert.equal(availability.routePluginAvailable({ plugin: "rss" }), false);
  assert.equal(availability.routePluginAvailable({ pluginUi: true }, "webview"), false);
  assert.equal(availability.routePluginAvailable({}), true);
});
test("a health response started before a successful toggle cannot restore the old state", () => {
  const ticket = availability.beginCapabilitiesRefresh();
  availability.applyCapabilities({ plugins: { rss: false } });
  availability.applyCapabilities({ plugins: { rss: true } }, ticket);
  assert.equal(availability.pluginAvailable("rss"), false);
  availability.applyCapabilities(
    { plugins: { rss: true } },
    availability.beginCapabilitiesRefresh(),
  );
  assert.equal(availability.pluginAvailable("rss"), true);
});
test("unchanged health data preserves reactive identity and does not repeat redirects", () => {
  availability.applyCapabilities({ plugins: { rss: false }, permissions: { "rss.read": false } });
  const confirmed = availability.pluginCapabilities.value;
  availability.applyCapabilities({
    plugins: { rss: false },
    permissions: { "rss.read": false },
    status: "ok",
  });
  assert.equal(availability.pluginCapabilities.value, confirmed);
});
