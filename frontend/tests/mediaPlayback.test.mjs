import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { createServer } from "vite";

let server;
let useMediaPlayback;
before(async () => {
  server = await createServer({
    configFile: false,
    optimizeDeps: { noDiscovery: true, include: [] },
    server: { middlewareMode: true, hmr: false, watch: null },
    appType: "custom",
  });
  ({ useMediaPlayback } = await server.ssrLoadModule("/src/composables/useMediaPlayback.ts"));
});
after(async () => {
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
function native(key) {
  return { mode: "native", kind: "video", streams: [{ url: `/stream/${key}` }] };
}
function harness(progress = null) {
  const h = { resolutions: [], saves: [], elements: [], id: 1 };
  const units = ["ep1", "ep2", "ep3"].map((unitKey, index) => ({ unitKey, index, title: unitKey }));
  h.api = {
    mediaLibraryGet: async (id) => ({ id, mediaKind: "video", progress }),
    mediaLibraryUnits: async () => units,
    mediaResolve: async (_id, key) => {
      h.resolutions.push(key);
      return native(key);
    },
    mediaLegacyDoc: async () => ({ html: "legacy", restore: {}, iframeKey: "legacy" }),
    mediaProgressPut: async (id, body) => {
      h.saves.push({ id, ...body });
      return body;
    },
  };
  h.player = useMediaPlayback({
    api: h.api,
    libraryId: () => h.id,
    errorMessage: (e) => String(e),
    onComic: () => assert.fail("Unexpected comic navigation"),
    mediaElement: () => {
      h.el = { currentTime: 0, duration: 100, readyState: 1, pause() {} };
      h.elements.push(h.el);
      return h.el;
    },
  });
  return h;
}

test("explicit retry reparses the same episode and restores its position", async () => {
  const h = harness();
  await h.player.load();
  h.el.currentTime = 23;
  await h.player.openUnit("ep1", true);
  assert.deepEqual(h.resolutions, ["ep1", "ep1"]);
  assert.equal(h.el.currentTime, 23);
  await h.player.dispose();
});

test("load and repeated selection resolve an episode exactly once", async () => {
  const h = harness();
  await h.player.load();
  await Promise.all([h.player.openUnit("ep1"), h.player.openUnit("ep1")]);
  assert.deepEqual(h.resolutions, ["ep1"]);
  await h.player.dispose();
});

test("rapid episode selection ignores late responses and late errors", async () => {
  const h = harness();
  await h.player.load();
  const second = deferred(),
    third = deferred();
  h.api.mediaResolve = async (_id, key) => {
    h.resolutions.push(key);
    return key === "ep2" ? second.promise : third.promise;
  };
  const oldEvents = h.el.ontimeupdate;
  const older = h.player.openUnit("ep2");
  await h.player.openUnit("ep2"); // Same request already pending.
  const newer = h.player.openUnit("ep3");
  third.resolve(native("ep3"));
  await newer;
  second.reject(new Error("stale failure"));
  await older;
  oldEvents();
  assert.equal(h.player.currentUnitKey.value, "ep3");
  assert.equal(h.player.resolved.value.streams[0].url, "/stream/ep3");
  assert.equal(h.player.error.value, "");
  assert.equal(h.player.loading.value, false);
  assert.equal(h.player.positionMs.value, 0);
  assert.deepEqual(h.resolutions, ["ep1", "ep2", "ep3"]);
  await h.player.dispose();
});

test("late legacy document cannot replace the selected native episode", async () => {
  const h = harness();
  await h.player.load();
  const doc = deferred();
  const started = deferred();
  h.api.mediaResolve = async (_id, key) =>
    key === "ep2" ? { mode: "legacy", kind: "video" } : native(key);
  h.api.mediaLegacyDoc = () => {
    started.resolve();
    return doc.promise;
  };
  const older = h.player.openUnit("ep2");
  await started.promise;
  await h.player.openUnit("ep3");
  doc.resolve({ html: "outdated", restore: {} });
  await older;
  assert.equal(h.player.resolved.value.mode, "native");
  assert.equal(h.player.legacyDoc.value, null);
  await h.player.dispose();
});

test("restore belongs to its episode and cached metadata applies the seek", async () => {
  const h = harness({ unitKey: "ep1", positionMs: 50_000, durationMs: 100_000, completed: false });
  await h.player.load();
  assert.equal(h.el.currentTime, 50);
  h.el.currentTime = 62;
  await h.player.openUnit("ep2");
  assert.equal(h.el.currentTime, 0);
  assert.equal(h.player.positionMs.value, 0);
  await h.player.openUnit("ep1");
  assert.equal(h.el.currentTime, 62);
  await h.player.dispose();
});

test("an explicit different episode does not receive the stored seek", async () => {
  const h = harness({ unitKey: "ep1", positionMs: 50_000, durationMs: 100_000, completed: false });
  await h.player.load("ep2");
  assert.equal(h.el.currentTime, 0);
  assert.equal(h.player.positionMs.value, 0);
  await h.player.dispose();
});

test("pending metadata does not overwrite a restored position with zero", async () => {
  const h = harness({ unitKey: "ep1", positionMs: 50_000, durationMs: 100_000, completed: false });
  // Simulate metadata arriving after the element has been rendered and bound.
  const player = useMediaPlayback({
    api: h.api,
    libraryId: () => 1,
    errorMessage: String,
    onComic: () => assert.fail("Unexpected comic navigation"),
    mediaElement: () => (h.el = { currentTime: 0, duration: NaN, readyState: 0, pause() {} }),
  });
  await player.load();
  await player.saveNow();
  assert.equal(h.saves.at(-1).positionMs, 50_000);
  h.el.duration = 100;
  h.el.onloadedmetadata();
  assert.equal(h.el.currentTime, 50);
  await player.dispose();
});

test("progress snapshots retain episode identity and writes stay in order", async () => {
  const h = harness();
  await h.player.load();
  const firstWrite = deferred();
  const started = deferred();
  let calls = 0;
  h.api.mediaProgressPut = async (id, body) => {
    h.saves.push({ id, ...body });
    if (calls++ === 0) {
      started.resolve();
      await firstWrite.promise;
    }
    return body;
  };
  h.el.currentTime = 12;
  const oldSave = h.player.saveNow();
  await started.promise;
  await h.player.openUnit("ep2");
  h.el.currentTime = 7;
  const newSave = h.player.saveNow();
  assert.equal(h.saves.length, 1);
  assert.equal(h.saves[0].unitKey, "ep1");
  assert.equal(h.saves[0].positionMs, 12_000);
  firstWrite.resolve();
  await Promise.all([oldSave, newSave]);
  assert.equal(h.saves.at(-1).unitKey, "ep2");
  assert.equal(h.saves.at(-1).unitIndex, 1);
  assert.equal(h.saves.at(-1).positionMs, 7_000);
  await h.player.dispose();
});

test("backward seeking saves the actual position", async () => {
  const h = harness();
  await h.player.load();
  h.el.currentTime = 70;
  await h.player.saveNow();
  h.el.currentTime = 10;
  await h.player.saveNow();
  assert.equal(h.saves.at(-1).positionMs, 10_000);
  assert.equal(h.saves.at(-1).completed, false);
  await h.player.dispose();
});

test("dispose invalidates an outstanding episode request", async () => {
  const h = harness();
  await h.player.load();
  const response = deferred();
  h.api.mediaResolve = () => response.promise;
  const opening = h.player.openUnit("ep2");
  await h.player.dispose();
  response.resolve(native("ep2"));
  await opening;
  assert.equal(h.player.resolved.value, null);
  assert.equal(h.elements.length, 1);
});

test("an older library load cannot overwrite a new route", async () => {
  const h = harness();
  const response = deferred();
  h.api.mediaLibraryGet = async (id) =>
    id === 1 ? response.promise : { id, mediaKind: "video", progress: null };
  const older = h.player.load();
  h.id = 2;
  await h.player.load();
  response.resolve({ id: 1, mediaKind: "video", progress: null });
  await older;
  assert.equal(h.player.item.value.id, 2);
  assert.deepEqual(h.resolutions, ["ep1"]);
  await h.player.dispose();
});

test("sources with no structured units open their legacy document", async () => {
  const h = harness();
  h.api.mediaLibraryUnits = async () => [];
  await h.player.load();
  assert.equal(h.player.resolved.value.mode, "legacy");
  assert.equal(h.player.legacyDoc.value.html, "legacy");
  assert.deepEqual(h.resolutions, []);
  h.player.onLegacyKv({ episode: "last", offset: "30" });
  h.player.onLegacyMedia({ kind: "pause", s: 30, d: 100 });
  await h.player.dispose();
  assert.deepEqual(h.saves.at(-1).legacyState, { episode: "last", offset: "30" });
});
