import assert from "node:assert/strict";
import { before, after, test } from "node:test";
import { createServer } from "vite";
let server, groupSearchResults, resolveSearchScope;
before(async () => {
  server = await createServer({
    configFile: false,
    optimizeDeps: { noDiscovery: true, include: [] },
    server: { middlewareMode: true, hmr: false, watch: null },
    appType: "custom",
  });
  ({ groupSearchResults } = await server.ssrLoadModule("/src/utils/searchResults.ts"));
  ({ resolveSearchScope } = await server.ssrLoadModule("/src/utils/searchScope.ts"));
});
const sources = [
  { id: 1, sourceUrl: "https://a.example", sourceGroup: "小说,测试" },
  { id: 2, sourceUrl: "https://b.example", sourceGroup: "小说" },
  { id: 3, sourceUrl: "https://c.example", sourceGroup: "A::B" },
];
test("MD3 JSON scope selects by URL even when the name contains delimiters", () => {
  assert.deepEqual(
    resolveSearchScope(
      JSON.stringify({ type: "source", sources: [{ name: "A,B::C", url: "https://b.example" }] }),
      sources,
    ),
    [2],
  );
  assert.deepEqual(
    resolveSearchScope(JSON.stringify({ type: "group", groups: ["测试"] }), sources),
    [1],
  );
});
test("legacy scope distinguishes source lists from mixed group names", () => {
  assert.deepEqual(
    resolveSearchScope("A::https://a.example,B::https://b.example", sources),
    [1, 2],
  );
  assert.deepEqual(resolveSearchScope("A::B,小说", sources), [1, 2, 3]);
});
test("empty scope means all, while a missing requested source must not expand to all", () => {
  assert.equal(resolveSearchScope("", sources), undefined);
  assert.equal(resolveSearchScope('{"type":"source","sources":[]}', sources), undefined);
  assert.deepEqual(resolveSearchScope("Missing::https://missing.example", sources), []);
});
after(async () => {
  await server?.close();
});
test("same title preserves alternate sources and editions but removes repeated locators", () => {
  const a = { name: "Book", author: "Writer", origin: "one", bookUrl: "/first" };
  const b = { ...a, origin: "two" };
  const edition = { ...a, bookUrl: "/second" };
  const differentAuthor = { ...a, author: "Other", bookUrl: "/other" };
  assert.deepEqual(groupSearchResults([a, b, a, edition, differentAuthor]), [
    [a, b, edition],
    [differentAuthor],
  ]);
});
test("delimiter characters in source data cannot cause group or locator collisions", () => {
  const a = { name: "A|B", author: "C", origin: "one|two", bookUrl: "three" };
  const b = { name: "A", author: "B|C", origin: "one", bookUrl: "two|three" };
  assert.deepEqual(groupSearchResults([a, b]), [[a], [b]]);
});
