import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { createServer } from "vite";

let server;
let useBrowserFrames;
const originalDecode = globalThis.createImageBitmap;
before(async () => {
  server = await createServer({
    configFile: false,
    optimizeDeps: { noDiscovery: true, include: [] },
    server: { middlewareMode: true, hmr: false, watch: null },
    appType: "custom",
  });
  ({ useBrowserFrames } = await server.ssrLoadModule("/src/composables/useBrowserFrames.ts"));
});
after(async () => {
  globalThis.createImageBitmap = originalDecode;
  await server?.close();
});

function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}
async function flush() {
  for (let i = 0; i < 12; i++) await Promise.resolve();
}
function harness(t) {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const h = { id: "one", requests: [], draws: [], errors: [], bitmaps: [], decodes: [] };
  const context = {
    canvas: { width: 1100, height: 720 },
    drawImage: (...args) => h.draws.push(args),
  };
  globalThis.createImageBitmap = async (blob) => {
    h.decodes.push(blob);
    if (h.decode) return h.decode(blob);
    const bitmap = {
      blob,
      closed: false,
      close() {
        this.closed = true;
      },
    };
    h.bitmaps.push(bitmap);
    return bitmap;
  };
  h.frames = useBrowserFrames({
    sessionId: () => h.id,
    canvas: () => ({ getContext: () => context }),
    load: (id, signal) => {
      const result = deferred();
      h.requests.push({ id, signal, ...result });
      return result.promise;
    },
    onError: (e) => {
      h.errors.push(e);
      return e !== "expired";
    },
  });
  t.after(() => h.frames.stop(true));
  return h;
}

test("frames update only after decoding, and polling never overlaps a pending frame", async (t) => {
  const h = harness(t);
  h.frames.start();
  t.mock.timers.tick(2000);
  assert.equal(h.requests.length, 1);
  h.requests[0].resolve("first");
  await flush();
  assert.equal(h.frames.hasFrame.value, true);
  assert.equal(h.draws.length, 1);
  assert.deepEqual(h.draws[0].slice(1), [0, 0, 1100, 720]);
  assert.equal(h.bitmaps[0].closed, true);
  const decoding = deferred();
  h.decode = () => decoding.promise;
  t.mock.timers.tick(450);
  h.requests[1].resolve("second");
  await flush();
  assert.equal(h.draws.length, 1); // Previous canvas contents stay visible.
  t.mock.timers.tick(2000);
  assert.equal(h.requests.length, 2);
  const bitmap = { close: t.mock.fn() };
  decoding.resolve(bitmap);
  await flush();
  assert.equal(h.draws.length, 2);
  assert.equal(bitmap.close.mock.callCount(), 1);
});

test("pausing aborts the request and a late response cannot restart polling", async (t) => {
  const h = harness(t);
  h.frames.start();
  h.frames.stop();
  assert.equal(h.requests[0].signal.aborted, true);
  h.requests[0].resolve("late");
  await flush();
  t.mock.timers.tick(2000);
  assert.equal(h.requests.length, 1);
  assert.equal(h.decodes.length, 0);
  assert.equal(h.draws.length, 0);
});

test("resuming ignores old decoding work and releases its bitmap", async (t) => {
  const h = harness(t);
  const decoding = deferred();
  h.decode = (blob) => (blob === "old" ? decoding.promise : Promise.resolve({ close() {} }));
  h.frames.start();
  h.requests[0].resolve("old");
  await flush();
  h.frames.stop();
  h.frames.start();
  h.requests[1].resolve("new");
  await flush();
  const stale = { close: t.mock.fn() };
  decoding.resolve(stale);
  await flush();
  assert.equal(h.draws.length, 1);
  assert.equal(stale.close.mock.callCount(), 1);
  t.mock.timers.tick(450);
  assert.equal(h.requests.length, 3); // One polling loop after resume.
});

test("bad frames retain the last picture and can recover on the next poll", async (t) => {
  const h = harness(t);
  h.frames.start();
  h.requests[0].resolve("good");
  await flush();
  h.decode = () => Promise.reject("bad jpeg");
  t.mock.timers.tick(450);
  h.requests[1].resolve("bad");
  await flush();
  assert.equal(h.draws.length, 1);
  assert.equal(h.frames.hasFrame.value, true);
  assert.deepEqual(h.errors, ["bad jpeg"]);
  h.decode = null;
  t.mock.timers.tick(450);
  h.requests[2].resolve("recovered");
  await flush();
  assert.equal(h.draws.length, 2);
});

test("expired sessions stop polling and reset drops the visible frame flag", async (t) => {
  const h = harness(t);
  h.frames.start();
  h.requests[0].reject("expired");
  await flush();
  t.mock.timers.tick(2000);
  assert.equal(h.requests.length, 1);
  h.frames.hasFrame.value = true;
  h.frames.stop(true);
  assert.equal(h.frames.hasFrame.value, false);
});
