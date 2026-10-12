<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { MiuixButton, MiuixDialog, MiuixProgressIndicator } from "miuix-vue";
import { api, errMsg } from "@/api/client";
import type { MediaCatalogItem, MediaKind, MediaSource, MediaSort } from "@/api/client";
import { useAuth } from "@/stores/auth";
import MediaCoverCard from "@/components/media/MediaCoverCard.vue";

defineProps<{ embedded?: boolean }>();
const router = useRouter();
const route = useRoute();
const auth = useAuth();
const KINDS: MediaKind[] = ["comic", "audio", "video"];
const LABELS = { comic: "漫画", audio: "音频", video: "视频" };
function queryKind(): MediaKind | "" {
  return KINDS.includes(route.query.kind as MediaKind) ? (route.query.kind as MediaKind) : "";
}
const kindFilter = ref(queryKind());
const sources = ref<MediaSource[]>([]);
const loadingSources = ref(true);
const activeSource = ref<MediaSource | null>(null);
const sorts = ref<MediaSort[]>([]);
const activeSort = ref<MediaSort | null>(null);
const items = ref<MediaCatalogItem[]>([]);
const loading = ref(false);
const error = ref("");
const warning = ref("");
const searchQ = ref("");
const searchedQuery = ref("");
const searching = ref(false);
const page = ref(1);
const done = ref(false);
let generation = 0;
const visibleSources = computed(() =>
  sources.value.filter((s) => !kindFilter.value || s.mediaKind === kindFilter.value),
);
const itemKey = (it: MediaCatalogItem) => `${it.sourceId}:${it.itemKey || it.itemUrl}`;

function updateQuery() {
  if (route.path !== "/explore" || (route.query.tab && route.query.tab !== "media")) return;
  void router.replace({
    path: "/explore",
    query: {
      ...route.query,
      tab: "media",
      kind: kindFilter.value || undefined,
      s: activeSource.value?.id,
    },
  });
}

function reset() {
  ++generation;
  activeSource.value = null;
  activeSort.value = null;
  sorts.value = [];
  items.value = [];
  searchQ.value = "";
  searchedQuery.value = "";
  searching.value = false;
  page.value = 1;
  done.value = false;
  loading.value = false;
  error.value = "";
  warning.value = "";
}

async function selectSource(source: MediaSource) {
  reset();
  activeSource.value = source;
  const request = ++generation;
  loading.value = true;
  updateQuery();
  try {
    const result = await api.mediaCatalogSorts(source.id);
    if (request !== generation) return;
    sorts.value = result;
    if (result.length) await browse(result[0]);
  } catch (e) {
    if (request === generation) error.value = errMsg(e);
  } finally {
    if (request === generation) loading.value = false;
  }
}

async function loadPage(nextPage: number) {
  const source = activeSource.value;
  const sort = activeSort.value;
  if (!source || (!searching.value && !sort)) return;
  const request = ++generation;
  loading.value = true;
  error.value = "";
  if (nextPage === 1) {
    items.value = [];
    warning.value = "";
    done.value = false;
  }
  try {
    const result = searching.value
      ? await api.mediaCatalogSearch(source.id, searchedQuery.value, nextPage)
      : await api.mediaCatalogPage(source.id, sort!, nextPage);
    // A slow source or search response must never overwrite a newer selection.
    if (request !== generation) return;
    const known = new Set(items.value.map(itemKey));
    const fresh = result.items.filter((it) => {
      const key = itemKey(it);
      if (known.has(key)) return false;
      known.add(key);
      return true;
    });
    items.value.push(...fresh);
    warning.value = result.warning || "";
    done.value = !fresh.length;
    page.value = nextPage;
  } catch (e) {
    if (request === generation) error.value = errMsg(e);
  } finally {
    if (request === generation) loading.value = false;
  }
}

async function browse(sort: MediaSort) {
  activeSort.value = sort;
  searching.value = false;
  await loadPage(1);
}
async function doSearch() {
  const keyword = searchQ.value.trim();
  if (!keyword || !activeSource.value) return;
  searchedQuery.value = keyword;
  searching.value = true;
  await loadPage(1);
}
function loadMore() {
  if (!loading.value && !done.value) void loadPage(page.value + 1);
}
function selectKind(kind: MediaKind | "") {
  kindFilter.value = kind;
  const source =
    visibleSources.value.find((s) => s.id === activeSource.value?.id) ?? visibleSources.value[0];
  if (source?.id !== activeSource.value?.id) {
    if (source) void selectSource(source);
    else {
      reset();
      updateQuery();
    }
  } else updateQuery();
}
async function syncSelection() {
  kindFilter.value = queryKind();
  const source =
    visibleSources.value.find((s) => String(s.id) === route.query.s) ?? visibleSources.value[0];
  if (source && source.id !== activeSource.value?.id) await selectSource(source);
  else if (!source) reset();
}
watch(
  () => [route.query.kind, route.query.s, route.query.tab],
  () => {
    if (!loadingSources.value && route.path === "/explore" && route.query.tab === "media")
      void syncSelection();
  },
);
onMounted(async () => {
  try {
    sources.value = (await api.mediaSources()).filter((s) => s.enabled);
    loadingSources.value = false;
    await syncSelection();
  } catch (e) {
    error.value = errMsg(e);
  } finally {
    loadingSources.value = false;
  }
});

const notice = ref("");
const savingKey = ref("");
async function addItem(it: MediaCatalogItem, open = false) {
  if (!auth.can("media.library.write") || savingKey.value) return;
  savingKey.value = itemKey(it);
  try {
    const result = await api.mediaLibraryAdd({
      sourceId: it.sourceId,
      item: it as unknown as Record<string, unknown>,
      mediaKind: it.mediaKind,
    });
    if (open && auth.can("media.read")) {
      closePreview();
      void router.push(`/media/detail/${result.id}`);
    } else notice.value = result.existed ? "已在媒体库中" : "已加入媒体库";
  } catch (e) {
    notice.value = errMsg(e);
  } finally {
    savingKey.value = "";
  }
}

const preview = ref<MediaCatalogItem | null>(null);
const previewLoading = ref(false);
const previewError = ref("");
let previewGeneration = 0;
function closePreview() {
  preview.value = null;
  ++previewGeneration;
}
async function openDetail(it: MediaCatalogItem) {
  preview.value = it;
  previewError.value = "";
  previewLoading.value = true;
  const request = ++previewGeneration;
  try {
    const result = await api.mediaCatalogDetail(it.sourceId, it.itemKey, it.itemUrl);
    if (request === previewGeneration)
      preview.value = {
        ...it,
        ...result,
        itemKey: result.itemKey || it.itemKey,
        itemUrl: result.itemUrl || it.itemUrl,
        title: result.title || it.title,
        creator: result.creator || it.creator,
        coverUrl: result.coverUrl || it.coverUrl,
        intro: result.intro || it.intro,
        latestUnit: result.latestUnit || it.latestUnit,
        tags: result.tags?.length ? result.tags : it.tags,
      };
  } catch (e) {
    if (request === previewGeneration) previewError.value = errMsg(e);
  } finally {
    if (request === previewGeneration) previewLoading.value = false;
  }
}
onBeforeUnmount(() => {
  ++generation;
  ++previewGeneration;
});
</script>

<template>
  <div class="media-discover">
    <div v-if="!embedded" class="page-head"
      ><div
        ><h2 class="page-title">媒体发现</h2>
        <p class="page-sub">选择媒体源，浏览分类并收藏到媒体库</p></div
      ></div
    >
    <div class="sort-keys kind-filter" aria-label="媒体类型">
      <button
        type="button"
        class="chip small sort-chip"
        :class="{ selected: !kindFilter }"
        :aria-pressed="!kindFilter"
        @click="selectKind('')"
        >全部</button
      >
      <button
        v-for="kind in KINDS"
        :key="kind"
        type="button"
        class="chip small sort-chip"
        :class="{ selected: kindFilter === kind }"
        :aria-pressed="kindFilter === kind"
        @click="selectKind(kind)"
        >{{ LABELS[kind] }}</button
      >
    </div>
    <div v-if="loadingSources" class="center"><MiuixProgressIndicator /></div>
    <template v-else>
      <div v-if="visibleSources.length" class="src-list" aria-label="媒体来源">
        <button
          v-for="source in visibleSources"
          :key="source.id"
          type="button"
          class="src-chip"
          :class="{ active: activeSource?.id === source.id }"
          :aria-pressed="activeSource?.id === source.id"
          @click="selectSource(source)"
        >
          <span class="src-dot" :data-kind="source.mediaKind || ''"></span>{{ source.sourceName }}
        </button>
      </div>
      <div v-else-if="!error" class="empty-state">
        <span class="es-title">{{
          kindFilter ? `暂无${LABELS[kindFilter]}媒体源` : "还没有媒体源"
        }}</span>
        <span>媒体源由管理员在「管理 → 媒体源」导入并启用，导入后即可浏览收藏。</span>
      </div>
      <template v-if="activeSource">
        <form class="search-row" @submit.prevent="doSearch">
          <input
            v-model="searchQ"
            class="search-input"
            aria-label="搜索媒体标题"
            placeholder="搜索当前媒体源…"
          />
          <MiuixButton type="primary" :disabled="!searchQ.trim()" @click="doSearch"
            >搜索</MiuixButton
          >
        </form>
        <div v-if="sorts.length" class="sort-keys src-sorts" aria-label="媒体分类">
          <button
            v-for="sort in sorts"
            :key="sort.url"
            type="button"
            class="chip small sort-chip"
            :class="{ selected: !searching && activeSort?.url === sort.url }"
            :aria-pressed="!searching && activeSort?.url === sort.url"
            @click="browse(sort)"
            >{{ sort.name || "全部" }}</button
          >
        </div>
        <p v-if="searching" class="result-summary"
          >“{{ searchedQuery }}”的搜索结果 · {{ items.length }} 项</p
        >
      </template>
      <p v-if="warning" class="hint" role="status">{{ warning }}</p>
      <p v-if="error" class="hint err" role="alert">{{ error }}</p>
      <div v-if="items.length" class="cover-grid">
        <MediaCoverCard
          v-for="it in items"
          :key="itemKey(it)"
          :item="it"
          mode="catalog"
          :loading="savingKey === itemKey(it)"
          :can-add="auth.can('media.library.write')"
          @open="openDetail(it)"
          @detail="openDetail(it)"
          @add="addItem(it)"
        />
      </div>
      <div v-if="loading" class="center" aria-label="加载媒体"><MiuixProgressIndicator /></div>
      <div v-else-if="activeSource && !error && !items.length" class="empty-state">
        <span class="es-title">{{
          searching ? "没有搜索结果" : sorts.length ? "这个分类是空的" : "此媒体源暂未提供发现分类"
        }}</span>
        <span>{{ searching ? "换个关键词再试试。" : "试试搜索标题或切换媒体源。" }}</span>
      </div>
      <div v-if="items.length" class="more-row">
        <span v-if="done" class="result-summary">已显示全部内容</span>
        <MiuixButton v-else :disabled="loading" @click="loadMore">{{
          loading ? "加载中…" : "加载更多"
        }}</MiuixButton>
      </div>
    </template>
    <MiuixDialog
      :model-value="!!preview"
      :title="preview?.title || '媒体详情'"
      @update:model-value="
        (v: boolean) => {
          if (!v) closePreview();
        }
      "
    >
      <div v-if="preview" class="dlg">
        <p class="result-summary">{{
          [LABELS[preview.mediaKind], preview.creator, preview.sourceName]
            .filter(Boolean)
            .join(" · ")
        }}</p>
        <div v-if="previewLoading" class="center"><MiuixProgressIndicator /></div>
        <p v-if="previewError" class="err" role="alert">{{ previewError }}</p>
        <p class="preview-intro">{{ preview.intro || "暂无简介" }}</p>
        <p v-if="preview.latestUnit" class="result-summary">更新到 {{ preview.latestUnit }}</p>
        <div v-if="preview.tags?.length" class="sort-keys"
          ><span v-for="tag in preview.tags" :key="tag" class="chip small">{{ tag }}</span></div
        >
      </div>
      <div class="dlg-actions">
        <MiuixButton @click="closePreview">关闭</MiuixButton>
        <template v-if="preview && auth.can('media.library.write')">
          <MiuixButton :disabled="!!savingKey || previewLoading" @click="addItem(preview)"
            >收藏</MiuixButton
          >
          <MiuixButton
            v-if="auth.can('media.read')"
            type="primary"
            :disabled="!!savingKey || previewLoading"
            @click="addItem(preview, true)"
            >收藏并打开</MiuixButton
          >
        </template>
      </div>
    </MiuixDialog>
    <MiuixDialog
      :model-value="!!notice"
      title="提示"
      @update:model-value="
        (v: boolean) => {
          if (!v) notice = '';
        }
      "
    >
      <div class="dlg"
        ><p class="dlg-text">{{ notice }}</p></div
      >
      <div class="dlg-actions"
        ><MiuixButton type="primary" @click="notice = ''">我知道了</MiuixButton></div
      >
    </MiuixDialog>
  </div>
</template>

<style scoped>
.sort-keys {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.kind-filter {
  margin-bottom: 16px;
}
.sort-chip {
  padding: 6px 14px;
  font-size: 13px;
}
.search-row {
  display: flex;
  gap: 8px;
  margin: 4px 0 14px;
}
.search-input {
  flex: 1;
  min-width: 0;
  padding: 10px 12px;
  border-radius: var(--app-shape-md, 10px);
  border: 1px solid var(--app-color-outline);
  background: var(--app-color-surface);
  color: var(--app-color-text);
  font: inherit;
}
.src-list {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 14px;
}
.src-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 8px 12px;
  border-radius: var(--app-shape-full, 999px);
  border: 1px solid var(--app-color-outline);
  background: var(--app-color-surface);
  color: var(--app-color-text);
  cursor: pointer;
  font: inherit;
  font-size: 13px;
}
.src-chip.active {
  background: var(--app-color-primary-container);
  border-color: transparent;
  color: var(--app-color-on-primary-container);
  font-weight: 600;
}
.src-chip:focus-visible,
.search-input:focus-visible {
  outline: 2px solid var(--app-color-primary);
  outline-offset: 2px;
}
.src-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
}
.src-dot[data-kind="comic"] {
  background: #d69cf6;
}
.src-dot[data-kind="audio"] {
  background: #6ecbf5;
}
.src-dot[data-kind="video"] {
  background: #f6a8a8;
}
.src-sorts {
  margin-bottom: 14px;
}
.hint {
  padding: 10px 14px;
  margin-bottom: 14px;
  border-radius: var(--app-shape-md, 10px);
  background: var(--app-color-surface-low);
  font-size: 13px;
  color: var(--app-color-text-muted);
}
.result-summary {
  font-size: 13px;
  color: var(--app-color-text-muted);
}
.more-row {
  display: flex;
  justify-content: center;
  padding: 20px 0;
}
.preview-intro {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  line-height: 1.7;
}
</style>
