import assert from "node:assert/strict";
import { before, after, test } from "node:test";
import { createServer } from "vite";
let server, readSSE;
before(async () => {
  server = await createServer({
    configFile: false,
    optimizeDeps: { noDiscovery: true, include: [] },
    server: { middlewareMode: true, hmr: false, watch: null },
    appType: "custom",
  });
  ({ readSSE } = await server.ssrLoadModule("/src/utils/sse.ts"));
});
after(async () => {
  await server?.close();
});
function response(text, chunkSize = 1) {
  const bytes = new TextEncoder().encode(text);
  let offset = 0;
  return new Response(
    new ReadableStream({
      pull(controller) {
        if (offset >= bytes.length) return controller.close();
        controller.enqueue(bytes.slice(offset, (offset += chunkSize)));
      },
    }),
    { headers: { "content-type": "text/event-stream" } },
  );
}
test("split UTF-8, CRLF, multi-line data and heartbeat preserve event boundaries", async () => {
  const events = [];
  await readSSE(
    response(
      ': heartbeat\r\n\r\nevent: start\r\ndata: {"searched_sources":2}\r\n\r\n' +
        'event: source\r\ndata: {"items":\r\ndata: [{"name":"中文"}]}\r\n\r\n' +
        'event: done\r\ndata: {"items":[]}\r\n\r\n',
    ),
    (event, value) => events.push([event, value]),
  );
  assert.deepEqual(
    events.map(([event]) => event),
    ["start", "source", "done"],
  );
  assert.equal(events[1][1].items[0].name, "中文");
});
test("disconnect retains delivered source events and reports incomplete completion", async () => {
  const events = [];
  await assert.rejects(
    readSSE(
      response('event: source\ndata: {"items":[1]}\n\n' + 'event: done\ndata: {"items":'),
      (event, value) => events.push([event, value]),
    ),
    /中断/,
  );
  assert.deepEqual(events, [["source", { items: [1] }]]);
});
test("reader is released after an aborted request", async () => {
  const stream = new ReadableStream({
    start(controller) {
      controller.error(new DOMException("Aborted", "AbortError"));
    },
  });
  await assert.rejects(
    readSSE(
      new Response(stream, { headers: { "content-type": "text/event-stream" } }),
      assert.fail,
    ),
    { name: "AbortError" },
  );
  assert.equal(stream.locked, false);
});
