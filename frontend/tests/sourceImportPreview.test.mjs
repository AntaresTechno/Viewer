import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { createServer } from "vite";

let server, useSourceImportPreview;
before(async () => {
  server = await createServer({
    configFile: false,
    optimizeDeps: { noDiscovery: true, include: [] },
    server: { middlewareMode: true, hmr: false, watch: null },
    appType: "custom",
  });
  ({ useSourceImportPreview } = await server.ssrLoadModule(
    "/src/composables/useSourceImportPreview.ts",
  ));
});
after(async () => {
  await server?.close();
});

const preview = () => ({
  items: [
    { index: 0, selectable: true, source: { bookSourceUrl: "same", bookSourceName: "first" } },
    { index: 1, selectable: true, source: { bookSourceUrl: "same", bookSourceName: "second" } },
    { index: 2, selectable: false, source: { sourceUrl: "disabled" } },
  ],
});

test("selection preserves exact source snapshots, including duplicate URLs", async () => {
  const state = useSourceImportPreview();
  await state.load(async () => preview());
  assert.deepEqual(state.selected.value, [0, 1]);
  state.selected.value = [1, 2, 999];
  assert.deepEqual(JSON.parse(JSON.stringify(state.selectedSources.value)), [
    preview().items[1].source,
  ]);
  state.selected.value = [];
  assert.deepEqual(state.selectedSources.value, []);
});

test("editing or closing import invalidates a pending preview", async () => {
  const state = useSourceImportPreview();
  let finish;
  const pending = state.load(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  state.invalidate();
  finish(preview());
  await pending;
  assert.equal(state.preview.value, null);
  assert.deepEqual(state.selected.value, []);
});

test("a late older response cannot replace the latest preview", async () => {
  const state = useSourceImportPreview();
  let finish;
  const old = state.load(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  const latest = { items: [{ index: 3, selectable: true, source: { bookSourceUrl: "latest" } }] };
  await state.load(async () => latest);
  finish(preview());
  await old;
  assert.deepEqual(state.selected.value, [3]);
  assert.equal(state.selectedSources.value[0].bookSourceUrl, "latest");
});

test("late errors from invalidated previews are ignored; current errors are surfaced", async () => {
  const state = useSourceImportPreview();
  let reject;
  const old = state.load(
    () =>
      new Promise((_resolve, no) => {
        reject = no;
      }),
  );
  state.invalidate();
  reject(new Error("old error"));
  await old;
  await assert.rejects(
    state.load(async () => {
      throw new Error("current error");
    }),
    /current error/,
  );
});
