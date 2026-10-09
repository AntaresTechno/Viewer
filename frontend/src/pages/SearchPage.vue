<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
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

const router = useRouter();
const route = useRoute();

const key = ref("");
const sources = ref<SourceRow[]>([]);
const selected = ref<number[]>([]);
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
  const ids = typeof route.query.sources === "string"
    ? route.query.sources.split(",").map(Number).filter(Number.isSafeInteger)
    : typeof route.query.scope === "string" ? resolveSearchScope(route.query.scope, sources.value) : undefined;
  selected.value = ids?.filter((id) => sources.value.some((source) => source.id === id)) ?? [];
  if (!key.value) {
    request.invalidate();
    searching.value = false;
    searchedKey.value = "";
    results.value = [];
    errors.value = [];
    searchError.value = "";
    return;
  }
  if (ids && !selected.value.length) {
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
    if (route.path === "/search" && path !== submittedRoute && sourcesReady.value) void searchFromRoute();
  },
);

const groups = computed(() => collectGroups(sources.value));

const visibleSources = computed(() =>
  activeGroup.value
    ? sources.value.filter((s) =>
        splitGroups(s.sourceGroup).includes(activeGroup.value),
      )
    : sources.value,
);

function pickGroup(g: string) {
  if (activeGroup.value === g) return;
  allowScope();
  activeGroup.value = g;
  selected.value = []; // 切换分组后回到「本组全部」语义
}

/** 搜索范围：显式勾选 > 当前分组的全部源 > 全部来源（undefined）。 */
function scopeIds(): number[] | undefined {
  if (selected.value.length) return selected.value;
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
  if (!keyword || !sourcesReady.value || !sources.value.length || scopeUnavailable.value) return;
  const scope = scopeIds()?.slice();
  const signature = JSON.stringify([keyword, scope]);
  if (searching.value && pendingSearch === signature) return;
  pendingSearch = signature;
  const isCurrent = request.start();
  searching.value = true;
  searchedKey.value = keyword;
  results.value = [];
  errors.value = [];
  searchError.value = "";
  try {
    // Keep the submitted scope in history so returning from details restores it.
    const location = { path: "/search", query: {
      q: keyword, ...(scope?.length ? { sources: scope.join(",") } : {}),
    } };
    submittedRoute = router.resolve(location).fullPath;
    await router.replace(location);
    if (!isCurrent()) return;
    const r = await api.searchBooks(keyword, 1, scope);
    if (!isCurrent()) return;
    results.value = r.items;
    errors.value = r.errors;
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
      <MiuixButton type="primary" :disabled="searching || !sourcesReady || !sources.length || scopeUnavailable || !key.trim()" @click="doSearch">
        {{ searching ? "搜索中…" : "搜 索" }}
      </MiuixButton>
    </form>

    <div v-if="groups.length" class="src-row grp-row" role="group" aria-label="书源分组">
      <button
        class="chip"
        :class="{ selected: !activeGroup }"
        @click="pickGroup('')"
      >全部分组</button>
      <button
        v-for="g in groups"
        :key="g.name"
        class="chip"
        :class="{ selected: activeGroup === g.name }"
        @click="pickGroup(g.name)"
      >{{ g.name }}<span class="g-count">{{ g.count }}</span></button>
    </div>

    <div class="src-row source-list" role="group" aria-label="选择搜索书源">
      <button
        class="chip"
        :class="{ selected: !selected.length && !scopeUnavailable }"
        :aria-pressed="!selected.length && !scopeUnavailable"
        @click="selectAll"
      >{{ activeGroup ? `本组全部（${visibleSources.length}）` : "全部来源" }}</button>
      <button
        v-for="s in visibleSources"
        :key="s.id"
        class="chip"
        :class="{ selected: selected.includes(s.id) }"
        :aria-pressed="selected.includes(s.id)"
        @click="toggleSource(s.id)"
      >{{ s.sourceName || s.sourceUrl }}</button>
      <span v-if="!sourcesReady && !sourceError" class="none-src">正在加载书源…</span>
      <span v-else-if="sourcesReady && !sources.length" class="none-src">
        没有启用的书源，请到 管理 → 书源管理 导入。
      </span>
    </div>

    <div v-if="sourceError" class="src-errors" role="alert">
      <p>加载书源失败：{{ sourceError }}</p>
      <MiuixButton @click="loadSources">重新加载书源</MiuixButton>
    </div>

    <div v-if="searching" class="center"><MiuixProgressIndicator /></div>
    <div v-else-if="searchError" class="src-errors" role="alert">
      <p>{{ searchError }}</p>
      <MiuixButton v-if="!scopeUnavailable" @click="doSearch">重试</MiuixButton>
    </div>

    <div v-if="errors.length && !searching" class="src-errors">
      {{ errors.length }} 个书源失败：
      {{ errors.slice(0, 3).map((e) => `${e.originName ?? ""} ${e.message}`).join("；") }}
    </div>

    <div class="cover-grid">
      <article v-for="group in resultGroups" :key="JSON.stringify([group[0].name, group[0].author || ''])" class="result-group">
      <button
        type="button"
        class="ctile"
        @click="openBook(group[0])"
      >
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
        <button v-for="item in group" :key="JSON.stringify([item.origin, item.bookUrl])" type="button"
          class="chip" :aria-label="`从${item.originName || item.origin}打开${item.name}`"
          @click="openBook(item)">{{ item.originName || item.origin }}</button>
      </div>
      </article>
    </div>

    <div
      v-if="!searching && !searchError && searchedKey && !results.length"
      class="empty-state"
    >
      <span class="es-icon">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.4"
             stroke-linecap="round" aria-hidden="true">
          <circle cx="11" cy="11" r="6.25"/><path d="m15.8 15.8 4.2 4.2"/>
        </svg>
      </span>
      <span class="es-title">「{{ searchedKey }}」没有结果</span>
      <span>换个关键词，或勾选更多书源再试。</span>
    </div>
  </div>
</template>

<style scoped>
.result-group { min-width: 0; }
.result-group > .ctile { width: 100%; }
.result-origins { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 6px; }
.result-origins .chip { max-width: 100%; font-size: 11px; padding: 4px 7px; overflow-wrap: anywhere; }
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
.source-list .chip { max-width: 100%; overflow-wrap: anywhere; }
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
