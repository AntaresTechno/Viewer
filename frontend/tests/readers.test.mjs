import assert from "node:assert/strict";
import { before, after, test } from "node:test";
import { createServer } from "vite";
let server, useComicReader, helpers;
before(async () => {
  server = await createServer({
    configFile: false,
    optimizeDeps: { noDiscovery: true, include: [] },
    server: { middlewareMode: true, hmr: false, watch: null },
    appType: "custom",
  });
  ({ useComicReader } = await server.ssrLoadModule("/src/composables/useComicReader.ts"));
  helpers = await server.ssrLoadModule("/src/utils/reading.ts");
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
function native(count = 5, direction = "ltr") {
  return {
    mode: "native",
    kind: "comic",
    images: Array.from({ length: count }, (_, i) => ({ url: `/image${i}` })),
    readingDirection: direction,
  };
}
function harness(progress = null, extra = {}) {
  const h = { saves: [], positions: new Map(), id: 1 };
  h.api = {
    mediaLibraryGet: async (id) => ({ id, title: "sample", progress }),
    mediaLibraryUnits: async () =>
      ["a", "b", "c"].map((unitKey, index) => ({ unitKey, index, title: unitKey })),
    mediaResolve: async () => native(),
    mediaLegacyDoc: async () => ({ html: "<p>legacy</p>", restore: {}, iframeKey: "frame" }),
    mediaProgressPut: async (id, body) => {
      h.saves.push({ id, ...body });
    },
  };
  h.reader = useComicReader({
    api: h.api,
    libraryId: () => h.id,
    errorMessage: (e) => String(e.message),
    readPosition: (_id, key) => h.positions.get(key) || null,
    writePosition: (_id, key, p) => h.positions.set(key, p),
    ...extra,
  });
  return h;
}
test("comic restores saved chapter and clamps shortened image list", async () => {
  const h = harness({ unitKey: "b", pageIndex: 20, pageCount: 30, updatedAt: "2026-01-01" });
  await h.reader.load();
  assert.equal(h.reader.currentUnitKey.value, "b");
  assert.equal(h.reader.pageIndex.value, 4);
  await h.reader.dispose();
});
test("explicit chapter overrides saved progress", async () => {
  const h = harness({ unitKey: "b", pageIndex: 3, updatedAt: "2026-01-01" });
  await h.reader.load("c");
  assert.equal(h.reader.currentUnitKey.value, "c");
  assert.equal(h.reader.pageIndex.value, 0);
  await h.reader.dispose();
});
test("newer browser position restores chapter after failed sync", async () => {
  const h = harness(
    { unitKey: "a", pageIndex: 0, updatedAt: "2026-01-01" },
    { readLatestPosition: () => ({ unitKey: "c", updatedAt: "2026-02-01" }) },
  );
  h.positions.set("c", { pageIndex: 3, updatedAt: "2026-02-01" });
  await h.reader.load();
  assert.equal(h.reader.currentUnitKey.value, "c");
  assert.equal(h.reader.pageIndex.value, 3);
  await h.reader.dispose();
});
test("late chapter response cannot replace the newer selection", async () => {
  const h = harness();
  await h.reader.load();
  const old = deferred(),
    latest = deferred();
  h.api.mediaResolve = async (_id, key) => (key === "b" ? old.promise : latest.promise);
  const first = h.reader.openUnit("b");
  const second = h.reader.openUnit("c");
  latest.resolve(native(2, "rtl"));
  await second;
  old.resolve(native(12));
  await first;
  assert.equal(h.reader.currentUnitKey.value, "c");
  assert.equal(h.reader.images.value.length, 2);
  assert.equal(h.reader.direction.value, "rtl");
  assert.equal(h.reader.loading.value, false);
  await h.reader.dispose();
});
test("late failure cannot overwrite successful chapter", async () => {
  const h = harness();
  await h.reader.load();
  const old = deferred();
  h.api.mediaResolve = async (_id, key) => (key === "b" ? old.promise : native(3));
  const first = h.reader.openUnit("b");
  await h.reader.openUnit("c");
  old.reject(new Error("old failure"));
  await first;
  assert.equal(h.reader.error.value, "");
  assert.equal(h.reader.images.value.length, 3);
  await h.reader.dispose();
});
test("chapter error is retryable and does not save an empty chapter", async () => {
  const h = harness();
  await h.reader.load();
  h.api.mediaResolve = async () => {
    throw new Error("network");
  };
  await h.reader.openUnit("b");
  assert.equal(h.reader.error.value, "network");
  await h.reader.saveNow();
  assert.ok(!h.saves.some((p) => p.unitKey === "b"));
  h.api.mediaResolve = async () => native();
  await h.reader.openUnit("b", true);
  assert.equal(h.reader.error.value, "");
  await h.reader.dispose();
});
test("progress requests are ordered and retain their chapter snapshot", async () => {
  const h = harness();
  await h.reader.load();
  const pending = deferred();
  const called = [];
  h.api.mediaProgressPut = async (id, p) => {
    called.push({ id, ...p });
    if (called.length === 1) await pending.promise;
  };
  h.reader.setPage(3);
  const save = h.reader.saveNow();
  await Promise.resolve();
  await h.reader.openUnit("b");
  h.reader.setPage(1);
  const final = h.reader.saveNow();
  await Promise.resolve();
  assert.equal(called.length, 1);
  pending.resolve();
  await save;
  await final;
  assert.equal(called[0].unitKey, "a");
  assert.equal(called[0].pageIndex, 3);
  assert.equal(called.at(-1).unitKey, "b");
  assert.equal(called.at(-1).pageIndex, 1);
  await h.reader.dispose();
});
test("failed progress save retains local position and next write can succeed", async () => {
  const h = harness();
  await h.reader.load();
  h.api.mediaProgressPut = async () => {
    throw new Error("offline");
  };
  h.reader.setPage(2);
  await h.reader.saveNow();
  assert.equal(h.reader.syncState.value, "local");
  assert.equal(h.positions.get("a").pageIndex, 2);
  h.api.mediaProgressPut = async () => {};
  await h.reader.saveNow();
  assert.equal(h.reader.syncState.value, "saved");
  await h.reader.dispose();
});
test("leaving reader flushes position and invalidates in-flight content", async () => {
  const h = harness();
  await h.reader.load();
  h.reader.setPage(2);
  await h.reader.dispose();
  assert.equal(h.saves.at(-1).pageIndex, 2);
  const other = harness();
  const content = deferred();
  other.api.mediaResolve = async () => content.promise;
  const load = other.reader.load();
  await new Promise((resolve) => setImmediate(resolve));
  await other.reader.dispose();
  content.resolve(native(10));
  await load;
  assert.equal(other.reader.images.value.length, 0);
});
test("legacy state remains isolated and is saved through legacy progress", async () => {
  const h = harness();
  h.api.mediaResolve = async () => ({ mode: "legacy", kind: "comic" });
  await h.reader.load();
  assert.ok(h.reader.legacyDoc.value);
  h.reader.setLegacyState({ page: 8 });
  await h.reader.saveNow();
  assert.deepEqual(h.saves.at(-1).legacyState, { page: 8 });
  await h.reader.dispose();
});
test("empty image list exposes an actionable warning", async () => {
  const h = harness();
  h.api.mediaResolve = async () => native(0);
  await h.reader.load();
  assert.match(h.reader.warning.value, /没有解析/);
  await h.reader.dispose();
  assert.equal(h.saves.length, 0);
});
test("page setter rejects NaN and clamps bounds", async () => {
  const h = harness();
  await h.reader.load();
  h.reader.setPage(NaN);
  assert.equal(h.reader.pageIndex.value, 0);
  h.reader.setPage(100);
  assert.equal(h.reader.pageIndex.value, 4);
  h.reader.setPage(-2);
  assert.equal(h.reader.pageIndex.value, 0);
  await h.reader.dispose();
});
test("novel resume compares local and cloud timestamps, validates missing chapters", () => {
  const local = { chapter: 3, offset: 840, ratio: 0.42, updatedAt: "2026-02-01" };
  assert.equal(
    helpers.novelResume(local, { chapterIndex: 1, offset: 24, updatedAt: "2026-01-01" }, 8).ratio,
    0.42,
  );
  assert.deepEqual(
    helpers.novelResume(local, { chapterIndex: 2, offset: 80, updatedAt: "2026-03-01" }, 8),
    { chapter: 2, offset: 80, updatedAt: "2026-03-01" },
  );
  assert.equal(helpers.novelResume(local, null, 8).chapter, 3);
  assert.equal(
    helpers.novelResume({ ...local, chapter: 99 }, { chapterIndex: 1, offset: 24 }, 8).chapter,
    1,
  );
  assert.equal(helpers.novelResume(null, { chapterIndex: -1, offset: -9 }, 8).offset, 0);
  assert.equal(
    helpers.novelResume(null, { chapterIndex: 3, offset: 7, ratio: 0.52 }, 8).ratio,
    0.52,
  );
});
test("text highlighting treats markup as plain text and supports repeated matches", () => {
  assert.deepEqual(helpers.highlightText("甲乙甲", "甲"), [
    { text: "甲", match: true },
    { text: "乙", match: false },
    { text: "甲", match: true },
  ]);
  assert.deepEqual(helpers.highlightText("<script>甲</script>", "甲"), [
    { text: "<script>", match: false },
    { text: "甲", match: true },
    { text: "</script>", match: false },
  ]);
  assert.deepEqual(helpers.highlightText("甲", " "), [{ text: "甲", match: false }]);
});
test("resume timestamps compare instants across different UTC offsets", () => {
  assert.equal(helpers.positionIsNewer("2026-10-06T12:30:00+08:00", "2026-10-06T05:00:00Z"), false);
  assert.equal(helpers.positionIsNewer("2026-10-06T05:30:00Z", "2026-10-06T12:30:00+08:00"), true);
  assert.equal(helpers.positionIsNewer("2026-10-06T05:00:00Z", "2026-10-06T05:30:00"), false);
});
test("unavailable storage never blocks reading and missing preferences use defaults", () => {
  assert.equal(helpers.readStored("anything", 18), 18);
  assert.doesNotThrow(() => helpers.writeStored("anything", 1));
  assert.equal(helpers.clamp(null, 0, 20, 2), 2);
  assert.equal(helpers.clamp("bad", 0, 20, 2), 2);
  assert.equal(helpers.readingTheme("unknown"), "paper");
});

test("failed comic image exposes the local proxy reason", async () => {
  const { comicImageError } = await server.ssrLoadModule("/src/utils/comicImage.ts");
  let options;
  const request = async (url, init) => {
    assert.match(url, /^\/api\/media\/resource\//);
    options = init;
    return new Response(JSON.stringify({ detail: "CDN 无法连接" }), {
      status: 502,
      headers: { "content-type": "application/json" },
    });
  };
  assert.equal(
    await comicImageError("/api/media/resource/ticket", undefined, request),
    "CDN 无法连接",
  );
  assert.equal(options.headers.Range, "bytes=0-0");
});
test("comic error probe cancels successful image bodies and ignores external URLs", async () => {
  const { comicImageError } = await server.ssrLoadModule("/src/utils/comicImage.ts");
  let cancelled = false;
  const request = async () => ({
    ok: true,
    headers: new Headers(),
    body: {
      cancel: async () => {
        cancelled = true;
      },
    },
  });
  assert.match(await comicImageError("/api/media/resource/ticket", undefined, request), /重试/);
  assert.equal(cancelled, true);
  assert.equal(
    await comicImageError("https://external.example/image", undefined, async () => {
      throw new Error("must not request external URL");
    }),
    "",
  );
});
test("cancelled comic error probe does not overwrite a newer image", async () => {
  const { comicImageError } = await server.ssrLoadModule("/src/utils/comicImage.ts");
  const abort = new AbortController();
  abort.abort();
  assert.equal(
    await comicImageError("/api/media/resource/ticket", abort.signal, async () => {
      throw new Error("cancelled");
    }),
    "",
  );
});
