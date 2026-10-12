import assert from "node:assert/strict";
import { before, after, test } from "node:test";
import { createServer } from "vite";

let server, mediaStreamController, isHlsStream;
before(async () => {
  server = await createServer({
    configFile: false,
    optimizeDeps: { noDiscovery: true, include: [] },
    server: { middlewareMode: true, hmr: false, watch: null },
    appType: "custom",
  });
  ({ mediaStreamController, isHlsStream } = await server.ssrLoadModule(
    "/src/utils/mediaStream.ts",
  ));
});
after(async () => {
  await server?.close();
});
function element(native = "") {
  return {
    src: "",
    canPlayType: () => native,
    load() {},
    removeAttribute() {
      this.src = "";
    },
    addEventListener(_type, handler) {
      this.error = handler;
    },
    removeEventListener(_type, handler) {
      if (this.error === handler) this.error = undefined;
    },
  };
}
function moduleFixture() {
  const players = [];
  class Hls {
    static Events = { ERROR: "error" };
    static isSupported = () => true;
    constructor() {
      players.push(this);
    }
    on(_event, handler) {
      this.error = handler;
    }
    attachMedia(el) {
      this.element = el;
    }
    loadSource(url) {
      this.url = url;
    }
    destroy() {
      this.destroyed = true;
    }
  }
  return { module: { default: Hls }, players };
}
test("opaque tickets use HLS MIME while native browsers use their built-in player", async () => {
  assert.equal(isHlsStream("/api/media/resource/ticket", "application/vnd.apple.mpegurl"), true);
  assert.equal(isHlsStream("https://cdn.test/A.M3U8?key=a"), true);
  const controller = mediaStreamController(() => assert.fail("Unexpected HLS import"));
  const el = element("maybe");
  await controller.connect(el, "/ticket", "application/vnd.apple.mpegurl", assert.fail);
  assert.equal(el.src, "/ticket");
  controller.destroy();
  assert.equal(el.src, "");
});
test("late imports cannot replace a newer episode", async () => {
  let resolve;
  const loading = new Promise((r) => {
    resolve = r;
  });
  const fixture = moduleFixture();
  const controller = mediaStreamController(() => loading),
    el = element();
  const older = controller.connect(el, "/old", "application/vnd.apple.mpegurl", assert.fail);
  await controller.connect(el, "/new.mp4", "video/mp4", assert.fail);
  resolve(fixture.module);
  await older;
  assert.equal(el.src, "/new.mp4");
  assert.equal(fixture.players.length, 0);
  controller.destroy();
});
test("episode changes destroy HLS and ignore its stale errors", async () => {
  const fixture = moduleFixture(),
    errors = [];
  const controller = mediaStreamController(async () => fixture.module),
    el = element();
  await controller.connect(el, "/first", "application/vnd.apple.mpegurl", (e) => errors.push(e));
  const first = fixture.players[0];
  assert.equal(first.url, "/first");
  assert.equal(first.element, el);
  first.error("error", { fatal: false });
  assert.equal(errors.length, 0);
  first.error("error", { fatal: true });
  assert.equal(errors.length, 1);
  await controller.connect(el, "/second", "video/mp4", (e) => errors.push(e));
  assert.equal(first.destroyed, true);
  first.error("error", { fatal: true });
  assert.equal(errors.length, 1);
  controller.destroy();
});
test("unsupported HLS and import failures produce a retry message", async () => {
  const fixture = moduleFixture(),
    errors = [];
  fixture.module.default.isSupported = () => false;
  const controller = mediaStreamController(async () => fixture.module);
  await controller.connect(element(), "/ticket", "application/vnd.apple.mpegurl", (e) =>
    errors.push(e),
  );
  assert.match(errors[0], /不支持/);
  controller.destroy();
  const broken = mediaStreamController(async () => {
    throw Error("import failed");
  });
  await broken.connect(element(), "/ticket", "application/vnd.apple.mpegurl", (e) =>
    errors.push(e),
  );
  assert.match(errors[1], /加载失败/);
  broken.destroy();
});

test("native audio failures show retry and old episode listeners are removed", async () => {
  const errors = [],
    el = element();
  const controller = mediaStreamController(() => assert.fail("Unexpected HLS import"));
  await controller.connect(el, "/first.mp3", "audio/mpeg", (e) => errors.push(e));
  const stale = el.error;
  el.error();
  assert.match(errors[0], /重新加载/);
  await controller.connect(el, "/second.mp3", "audio/mpeg", (e) => errors.push(e));
  stale();
  assert.equal(errors.length, 1);
  controller.destroy();
  assert.equal(el.error, undefined);
});
