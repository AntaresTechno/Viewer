<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { MiuixButton, MiuixProgressIndicator } from "miuix-vue";
import { api, errMsg, coverProxyUrl } from "@/api/client";
import type { BookResult, SourceRow } from "@/api/client";
import { FALLBACK_COVER_SVG, onCoverError } from "@/utils/cover";
import LoadingImage from "@/components/LoadingImage.vue";
import { collectGroups, splitGroups } from "@/utils/sourceGroups";
import { openDetail } from "@/utils/reader";
import { useRequestGate } from "@/composables/useRequestGate";
import { groupSearchResults } from "@/utils/searchResults";
import { resolveSearchScope } from "@/utils/searchScope";
import SourceFailures from "@/components/SourceFailures.vue";

const router = useRouter();
const route = useRoute();

const key = ref("");
const sources = ref<SourceRow[]>([]);
const selected = ref<number[]>([]);
const allSources = ref(true);
const sourceFilter = ref("");
const searchedScope = ref("");
/** 当前浏览的分组；空串 = 全部分组。 */
const activeGroup = ref("");
const results = ref<BookResult[]>([]);
const resultGroups = computed(() => groupSearchResults(results.value));
const errors = ref<{ message: string; originName?: string }[]>([]);
const searching = ref(false);
const searchedKey = ref("");
const searchError = ref("");
const sourcesReady = ref(false);
const sourceError = ref("");
const scopeUnavailable = ref(false);
const request = useRequestGate();
const sourceRequest = useRequestGate();
let pendingSearch = "";
let submittedRoute = "";
let controller: AbortController | undefined;
onBeforeUnmount(() => {
  request.invalidate();
  sourceRequest.invalidate();
  controller?.abort();
});

/** 发现页控件的「搜索」按钮会 push /search?q=关键词，这里接住并自动搜。 */
onMounted(loadSources);

async function loadSources() {
  const isCurrent = sourceRequest.start();
  sourcesReady.value = false;
  sourceError.value = "";
  try {
    const r = await api.sourcesList();
    if (!isCurrent()) return;
    sources.value = r.items.filter((s) => s.enabled);
  } catch (e) {
    if (isCurrent()) sourceError.value = errMsg(e);
    return;
  }
  if (!isCurrent()) return;
  sourcesReady.value = true;
  await searchFromRoute();
}

async function searchFromRoute() {
  const q = route.query.q;
  key.value = typeof q === "string" ? q.trim() : "";
  activeGroup.value = "";
  scopeUnavailable.value = false;
  const ids =
    typeof route.query.sources === "string"
      ? route.query.sources.split(",").map(Number).filter(Number.isSafeInteger)
      : typeof route.query.scope === "string"
        ? resolveSearchScope(route.query.scope, sources.value)
        : undefined;
  selected.value = ids?.filter((id) => sources.value.some((source) => source.id === id)) ?? [];
  allSources.value = ids === undefined;
  if (!key.value) {
    controller?.abort();
    request.invalidate();
    searching.value = false;
    searchedKey.value = "";
    results.value = [];
    errors.value = [];
    searchError.value = "";
    return;
  }
  if (ids && !selected.value.length) {
    controller?.abort();
    scopeUnavailable.value = true;
    request.invalidate();
    searching.value = false;
    results.value = [];
    searchError.value = "指定范围内没有启用的书源，请重新选择书源后搜索。";
    return;
  }
  if (key.value) await doSearch();
}

// 已在本页时再次收到 ?q=（发现页又点了一次搜索按钮）
watch(
  () => route.fullPath,
  (path) => {
    if (route.path === "/search" && path !== submittedRoute && sourcesReady.value)
      void searchFromRoute();
  },
);

const groups = computed(() => collectGroups(sources.value));

const visibleSources = computed(() =>
  activeGroup.value
    ? sources.value.filter((s) => splitGroups(s.sourceGroup).includes(activeGroup.value))
    : sources.value,
);
const filteredSources = computed(() =>
  visibleSources.value.filter((s) =>
    `${s.sourceName} ${s.sourceUrl} ${s.sourceGroup}`
      .toLowerCase()
      .includes(sourceFilter.value.trim().toLowerCase()),
  ),
);
const scopeCount = computed(() =>
  allSources.value ? visibleSources.value.length : selected.value.length,
);
const scopeLabel = computed(() =>
  allSources.value
    ? `${activeGroup.value ? "本组全部" : "全部来源"} · ${scopeCount.value} 个`
    : scopeCount.value
      ? `已选 ${scopeCount.value} 个书源`
      : "尚未选择书源",
);

function pickGroup(g: string) {
  if (activeGroup.value === g) return;
  allowScope();
  activeGroup.value = g;
  selected.value = []; // 切换分组后回到「本组全部」语义
  allSources.value = true;
}

/** 搜索范围：显式勾选 > 当前分组的全部源 > 全部来源（undefined）。 */
function scopeIds(): number[] | undefined {
  if (!allSources.value) return selected.value;
  if (
    activeGroup.value &&
    visibleSources.value.length > 0 &&
    visibleSources.value.length < sources.value.length
  )
    return visibleSources.value.map((s) => s.id);
  return undefined;
}

function toggleSource(id: number) {
  allowScope();
  allSources.value = false;
  const i = selected.value.indexOf(id);
  if (i >= 0) selected.value.splice(i, 1);
  else selected.value.push(id);
}

function allowScope() {
  if (scopeUnavailable.value) searchError.value = "";
  scopeUnavailable.value = false;
}

function selectAll() {
  allowScope();
  selected.value = [];
  allSources.value = true;
}

function cancelSearch() {
  controller?.abort();
  request.invalidate();
  searching.value = false;
  searchError.value = "搜索已取消。可以调整关键词或书源后重新搜索。";
}

/** 打开详情页：统一入口（解析成书籍档案后跳短链 /book/ref/:id）。 */
function openBook(it: BookResult) {
  void openDetail(router, {
    sourceUrl: it.origin,
    bookUrl: it.bookUrl,
    name: it.name,
    author: it.author ?? "",
    coverUrl: it.coverUrl ?? "",
    intro: it.intro ?? "",
    kind: it.kind ?? "",
    lastChapter: it.lastChapter ?? "",
  });
}

async function doSearch() {
  const keyword = key.value.trim();
  if (!keyword || !sourcesReady.value || !scopeCount.value || scopeUnavailable.value) return;
  const scope = scopeIds()?.slice();
  const signature = JSON.stringify([keyword, scope]);
  if (searching.value && pendingSearch === signature) return;
  pendingSearch = signature;
  controller?.abort();
  const currentController = (controller = new AbortController());
  const isCurrent = request.start();
  searching.value = true;
  searchedKey.value = keyword;
  results.value = [];
  errors.value = [];
  searchError.value = "";
  searchedScope.value = "";
  try {
    // Keep the submitted scope in history so returning from details restores it.
    const location = {
      path: "/search",
      query: {
        q: keyword,
        ...(scope?.length ? { sources: scope.join(",") } : {}),
      },
    };
    submittedRoute = router.resolve(location).fullPath;
    await router.replace(location);
    if (!isCurrent()) return;
    const groups = new Map<number, { items: BookResult[]; errors: typeof errors.value }>();
    let metadata = { sourceCount: 0, totalSources: 0, sourceLimit: 60 };
    await api.searchBooksStream(keyword, 1, scope, currentController.signal, ({ event, data }) => {
      if (!isCurrent()) return;
      if (event === "start") {
        metadata = data;
        searchedScope.value = `已完成 0 / ${metadata.sourceCount} 个书源`;
      }
      if (event === "source") {
        groups.set(data.index, data);
        const ordered = [...groups.entries()].sort(([a], [b]) => a - b).map(([, value]) => value);
        results.value = ordered.flatMap((value) => value.items).slice(0, 200);
        errors.value = ordered.flatMap((value) => value.errors);
        searchedScope.value = `已完成 ${data.completed} / ${metadata.sourceCount} 个书源`;
      }
      if (event === "done") {
        results.value = data.items;
        errors.value = data.errors;
        searchedScope.value = `本次请求 ${data.sourceCount} / ${data.totalSources} 个书源${data.totalSources > data.sourceCount ? `（单次最多 ${data.sourceLimit} 个，可勾选指定来源）` : ""}`;
      }
    });
  } catch (e) {
    if (isCurrent()) searchError.value = errMsg(e);
  } finally {
    if (isCurrent()) searching.value = false;
  }
}

function onSearchEnter(event: KeyboardEvent) {
  // Enter confirming Chinese/Japanese input must not submit an unfinished word.
  event.preventDefault();
  if (!event.isComposing && event.keyCode !== 229) void doSearch();
}
</script>

<template>
  <div>
    <div class="page-head">
      <div>
        <h2 class="page-title">搜索</h2>
        <p class="page-sub">跨书源聚合搜索，同名书目保留可切换的来源</p>
      </div>
    </div>

    <form class="search-row" @submit.prevent="doSearch">
      <input
        v-model="key"
        class="big-input"
        placeholder="输入书名 / 作者关键词…"
        aria-label="书名或作者关键词"
        @keydown.enter="onSearchEnter"
      />
      <MiuixButton
        type="primary"
        :disabled="
          !sourcesReady ||
          !scopeCount ||
          scopeUnavailable ||
          !key.trim() ||
          (searching && pendingSearch === JSON.stringify([key.trim(), scopeIds()]))
        "
        @click="doSearch"
      >
        {{ searching ? "重新搜索" : "搜索" }}
      </MiuixButton>
      <button v-if="searching" type="button" class="chip" @click="cancelSearch">取消</button>
    </form>

    <details class="source-picker">
      <summary>搜索范围：{{ scopeLabel }}</summary>
      <div v-if="groups.length" class="src-row grp-row" role="group" aria-label="书源分组">
        <button
          class="chip"
          :class="{ selected: !activeGroup }"
          :aria-pressed="!activeGroup"
          @click="pickGroup('')"
          >全部分组</button
        >
        <button
          v-for="g in groups"
          :key="g.name"
          class="chip"
          :class="{ selected: activeGroup === g.name }"
          :aria-pressed="activeGroup === g.name"
          @click="pickGroup(g.name)"
          >{{ g.name }}<span class="g-count">{{ g.count }}</span></button
        >
      </div>

      <input
        v-model="sourceFilter"
        class="source-filter"
        placeholder="筛选书源名称、分组或地址"
        aria-label="筛选搜索书源"
      />
      <div class="src-row source-list" role="group" aria-label="选择搜索书源">
        <button
          class="chip"
          :class="{ selected: allSources && !scopeUnavailable }"
          :aria-pressed="allSources && !scopeUnavailable"
          @click="selectAll"
          >{{ activeGroup ? `本组全部（${visibleSources.length}）` : "全部来源" }}</button
        >
        <button
          v-for="s in filteredSources"
          :key="s.id"
          class="chip"
          :class="{ selected: selected.includes(s.id) }"
          :aria-pressed="selected.includes(s.id)"
          @click="toggleSource(s.id)"
          >{{ s.sourceName || s.sourceUrl }}</button
        >
        <span v-if="!sourcesReady && !sourceError" class="none-src">正在加载书源…</span>
        <span v-else-if="sourcesReady && !sources.length" class="none-src">
          没有启用的书源，请到 管理 → 书源管理 导入。
        </span>
      </div>
      <p v-if="sourceFilter && !filteredSources.length" class="none-src"
        >没有匹配的书源。筛选只影响此列表，不改变搜索范围。</p
      >
    </details>
    <p v-if="sourcesReady && !scopeCount" role="status" class="none-src"
      >请至少选择一个书源，或选择全部来源。</p
    >
    <p v-if="searchedScope" class="none-src" role="status">{{ searchedScope }}</p>

    <div v-if="sourceError" class="src-errors" role="alert">
      <p>加载书源失败：{{ sourceError }}</p>
      <MiuixButton @click="loadSources">重新加载书源</MiuixButton>
    </div>

    <div v-if="searching" class="center"><MiuixProgressIndicator /></div>
    <div v-else-if="searchError" class="src-errors" role="alert">
      <p>{{ searchError }}</p>
      <MiuixButton v-if="!scopeUnavailable" @click="doSearch">重试</MiuixButton>
    </div>

    <SourceFailures v-if="errors.length" :errors="errors" />

    <div class="cover-grid">
      <article
        v-for="group in resultGroups"
        :key="JSON.stringify([group[0].name, group[0].author || ''])"
        class="result-group"
      >
        <button type="button" class="ctile" @click="openBook(group[0])">
          <span class="ctile-cover">
            <LoadingImage
              :src="group[0].coverUrl ? coverProxyUrl(group[0].coverUrl) : FALLBACK_COVER_SVG"
              @error="onCoverError($event, group[0].coverUrl)"
            />
          </span>
          <span class="ctile-name">{{ group[0].name }}</span>
          <span class="ctile-meta">{{ group[0].author || "佚名" }}</span>
          <span v-if="group[0].kind" class="ctile-sub">{{ group[0].kind }}</span>
        </button>
        <div class="result-origins" :aria-label="`${group[0].name}的可用来源`">
          <button
            v-for="item in group"
            :key="JSON.stringify([item.origin, item.bookUrl])"
            type="button"
            class="chip"
            :aria-label="`从${item.originName || item.origin}打开${item.name}`"
            @click="openBook(item)"
            >{{ item.originName || item.origin }}</button
          >
        </div>
      </article>
    </div>

    <div v-if="!searching && !searchError && searchedKey && !results.length" class="empty-state">
      <span class="es-icon">
        <svg
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="1.4"
          stroke-linecap="round"
          aria-hidden="true"
        >
          <circle cx="11" cy="11" r="6.25" />
          <path d="m15.8 15.8 4.2 4.2" />
        </svg>
      </span>
      <span class="es-title"
        >「{{ searchedKey }}」{{ errors.length ? "暂时未获取到结果" : "没有结果" }}</span
      >
      <span>{{
        errors.length
          ? "部分书源请求失败，可查看原因或换一个来源。"
          : "换个关键词，或勾选更多书源再试。"
      }}</span>
    </div>
  </div>
</template>

<style scoped>
.source-picker {
  margin-bottom: 14px;
  border: 1px solid var(--m-color-outline);
  border-radius: 14px;
  padding: 0 12px;
}
.source-picker > summary {
  cursor: pointer;
  padding: 12px 0;
  font-size: 13px;
}
.source-filter {
  width: 100%;
  box-sizing: border-box;
  padding: 10px 12px;
  border: 1px solid var(--m-color-outline);
  border-radius: 10px;
  background: transparent;
  color: inherit;
  margin-bottom: 10px;
}
.chip {
  min-height: 40px;
}
.chip:focus-visible,
summary:focus-visible {
  outline: 2px solid var(--m-color-primary);
  outline-offset: 2px;
}
.search-row {
  flex-wrap: wrap;
}
.result-group {
  min-width: 0;
}
.result-group > .ctile {
  width: 100%;
}
.result-origins {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 6px;
}
.result-origins .chip {
  max-width: 100%;
  font-size: 11px;
  padding: 4px 7px;
  overflow-wrap: anywhere;
}
.search-row {
  display: flex;
  gap: 12px;
  margin-bottom: 12px;
}
.big-input {
  flex: 1;
  min-width: 0;
  border: 1px solid var(--m-color-outline);
  border-radius: 999px;
  background: var(--m-color-surface-container);
  color: var(--m-color-on-surface);
  font-size: 15px;
  padding: 12px 20px;
  outline: none;
}
.big-input:focus {
  border-color: var(--m-color-primary);
}
.src-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 18px;
}
.source-list {
  max-height: 180px;
  overflow-y: auto;
  align-content: flex-start;
  padding: 4px;
  border-radius: 12px;
}
.source-list .chip {
  max-width: 100%;
  overflow-wrap: anywhere;
}
/* 分组行紧跟来源行上方，间距收紧 */
.grp-row {
  margin-bottom: 8px;
  max-height: 96px;
  overflow-y: auto;
  padding: 4px 0;
}
.g-count {
  margin-left: 5px;
  font-size: 11px;
  opacity: 0.55;
}
.none-src {
  color: var(--m-color-on-background-variant);
  font-size: 13px;
}
.src-errors {
  color: var(--m-color-error);
  font-size: 12px;
  margin-bottom: 10px;
}
</style>
