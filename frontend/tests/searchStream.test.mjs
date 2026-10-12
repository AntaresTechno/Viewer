import assert from "node:assert/strict";
import { after, before, beforeEach, test } from "node:test";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";

let server, api, writeStorage, interaction;
const originals = new Map(
  ["fetch", "location", "localStorage"].map((key) => [
    key,
    Object.getOwnPropertyDescriptor(globalThis, key),
  ]),
);
before(async () => {
  const values = new Map();
  Object.defineProperty(globalThis, "localStorage", {
    configurable: true,
    value: {
      getItem: (key) => values.get(key) ?? null,
      setItem: (key, value) => values.set(key, value),
      removeItem: (key) => values.delete(key),
    },
  });
  server = await createServer({
    configFile: false,
    resolve: { alias: { "@": fileURLToPath(new URL("../src", import.meta.url)) } },
    optimizeDeps: { noDiscovery: true, include: [] },
    server: { middlewareMode: true, hmr: false, watch: null },
    appType: "custom",
  });
  ({ api } = await server.ssrLoadModule("/src/api/client.ts"));
  ({ writeStorage } = await server.ssrLoadModule("/src/utils/storage.ts"));
  interaction = await server.ssrLoadModule("/src/services/ruleInteraction.ts");
});
beforeEach(() => {
  Object.defineProperty(globalThis, "location", {
    configurable: true,
    value: {
      pathname: "/search",
      search: "?q=test",
      hash: "#results",
      href: "",
    },
  });
  writeStorage("viewer_token", "test-token");
  interaction.enableRuleInteraction(true);
});
after(async () => {
  interaction.enableRuleInteraction(false);
  await server?.close();
  for (const [key, descriptor] of originals) {
    if (descriptor) Object.defineProperty(globalThis, key, descriptor);
    else delete globalThis[key];
  }
});

test("stream fetch supplies authentication and registers human verification until completion", async () => {
  let resolveFetch;
  const controller = new AbortController();
  globalThis.fetch = (url, options) => {
    assert.equal(url, "/api/books/search/stream");
    assert.equal(options.headers.Authorization, "Bearer test-token");
    assert.equal(options.headers["X-Viewer-Interaction"], interaction.interactionClient);
    assert.equal(options.signal, controller.signal);
    assert.deepEqual(JSON.parse(options.body), { key: "test", page: 1, source_ids: [2] });
    return new Promise((resolve) => {
      resolveFetch = resolve;
    });
  };
  const received = [];
  const pending = api.searchBooksStream("test", 1, [2], controller.signal, (event) =>
    received.push(event),
  );
  assert.equal(interaction.pendingRuleRequests.value, 1);
  resolveFetch(
    new Response('event: done\ndata: {"items":[],"errors":[]}\n\n', {
      headers: { "content-type": "text/event-stream" },
    }),
  );
  await pending;
  assert.equal(received[0].event, "done");
  assert.equal(interaction.pendingRuleRequests.value, 0);
});

test("stream 401 clears the session and preserves the return location", async () => {
  globalThis.fetch = async () => new Response('{"detail":"Expired"}', { status: 401 });
  await assert.rejects(
    api.searchBooksStream("test", 1, undefined, new AbortController().signal, assert.fail),
    /Expired/,
  );
  assert.equal(localStorage.getItem("viewer_token"), null);
  assert.equal(location.href, "/login?next=" + encodeURIComponent("/search?q=test#results"));
  assert.equal(interaction.pendingRuleRequests.value, 0);
});

test("aborting the fetch releases human verification registration", async () => {
  globalThis.fetch = (_url, { signal }) =>
    new Promise((_resolve, reject) => {
      signal.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")), {
        once: true,
      });
    });
  const controller = new AbortController();
  const pending = api.searchBooksStream("test", 1, undefined, controller.signal, assert.fail);
  controller.abort();
  await assert.rejects(pending, { name: "AbortError" });
  assert.equal(interaction.pendingRuleRequests.value, 0);
});
