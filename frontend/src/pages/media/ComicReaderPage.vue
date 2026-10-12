<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { api, errMsg } from "@/api/client";
import { useAuth } from "@/stores/auth";
import { useComicReader } from "@/composables/useComicReader";
import LegacyMediaFrame from "@/components/media/LegacyMediaFrame.vue";
import ReaderIcon from "@/components/reader/ReaderIcon.vue";
import ReaderPanel from "@/components/reader/ReaderPanel.vue";
import { useReaderMotion } from "@/composables/useReaderMotion";
import ComicPageImage from "@/components/reader/ComicPageImage.vue";
import {
  clamp,
  isTyping,
  readStored,
  writeStored,
  readingTheme,
  READING_THEMES,
  readBookmarks,
  type ReadingBookmark,
} from "@/utils/reading";
const props = defineProps<{ id: string }>();
const { instant: motionInstant, reveal: revealChapter, cancelReveal } = useReaderMotion();
const route = useRoute(),
  router = useRouter(),
  auth = useAuth();
const prefix = `reader:${auth.user?.id ?? "local"}:comic`;
const prefs = readStored<Record<string, unknown>>(`${prefix}:settings`, {}) || {};
const mode = ref(
  ["scroll", "paged", "spread"].includes(String(prefs.mode)) ? String(prefs.mode) : "scroll",
);
const theme = ref(readingTheme(prefs.theme, "night")),
  zoom = ref(clamp(prefs.zoom, 50, 200, 100));
const fit = ref(prefs.fit === "width" ? "width" : "screen"),
  rtl = ref(prefs.direction === "rtl" ? "rtl" : prefs.direction === "ltr" ? "ltr" : "auto");
const gap = ref(clamp(prefs.gap, 0, 32, 8)),
  chrome = ref(true),
  panel = ref(""),
  query = ref(""),
  reverse = ref(false);
const displayedPanel = ref("");
watch(
  panel,
  (value) => {
    if (value) displayedPanel.value = value;
  },
  { flush: "sync" },
);
const viewport = ref<HTMLElement | null>(null),
  bookmarks = ref<ReadingBookmark[]>([]);
const reader = useComicReader({
  api,
  libraryId: () => Number(props.id),
  errorMessage: errMsg,
  readPosition: (id, key) => readStored(`${prefix}:${id}:position:${key}`, null),
  readLatestPosition: (id) => readStored(`${prefix}:${id}:latest`, null),
  writePosition: (id, key, position) => {
    writeStored(`${prefix}:${id}:position:${key}`, position);
    writeStored(`${prefix}:${id}:latest`, { unitKey: key, updatedAt: position.updatedAt });
  },
});
const {
  item,
  units,
  loading,
  error,
  warning,
  images,
  pageIndex,
  currentUnitKey,
  legacyDoc,
  direction,
  unitIndex,
  syncState,
} = reader;
const title = computed(() => units.value[unitIndex.value]?.title || "漫画阅读");
const isRtl = computed(() => (rtl.value === "auto" ? direction.value : rtl.value) === "rtl");
const catalog = computed(() => {
  const list = units.value
    .map((unit, index) => ({ unit, index }))
    .filter((v) => v.unit.title.includes(query.value.trim()));
  return reverse.value ? list.reverse() : list;
});
const spreadStart = computed(() =>
  mode.value === "spread" ? Math.floor(pageIndex.value / 2) * 2 : pageIndex.value,
);
const visible = computed(() =>
  images.value
    .map((img, index) => ({ ...img, index }))
    .slice(spreadStart.value, spreadStart.value + (mode.value === "spread" ? 2 : 1)),
);
const bookmarkKey = computed(() => `${prefix}:${props.id}:bookmarks`);
const marked = computed(() =>
  bookmarks.value.some((b) => b.chapter === unitIndex.value && b.page === pageIndex.value),
);
let frame = 0,
  restoring = false,
  restoreGeneration = 0,
  touchX = 0,
  touchY = 0;
const originalTitle = document.title;
let skipReveal = false,
  revealGeneration = 0;
watch(
  loading,
  async (busy) => {
    const request = ++revealGeneration;
    if (busy) {
      cancelReveal();
      skipReveal = motionInstant.value;
      return;
    }
    await nextTick();
    if (request === revealGeneration && !loading.value && !error.value && images.value.length)
      revealChapter(viewport.value, skipReveal);
  },
  { flush: "sync" },
);
watch([mode, theme, zoom, fit, rtl, gap], () =>
  writeStored(`${prefix}:settings`, {
    mode: mode.value,
    theme: theme.value,
    zoom: zoom.value,
    fit: fit.value,
    direction: rtl.value,
    gap: gap.value,
  }),
);
watch(
  () => props.id,
  () => {
    bookmarks.value = readBookmarks(bookmarkKey.value);
    void reader.load(String(route.query.unit || ""));
  },
  { immediate: true },
);
watch(
  () => route.query.unit,
  (unit) => {
    if (unit && units.value.some((u) => u.unitKey === unit)) void reader.openUnit(String(unit));
  },
);
watch([loading, mode], async () => {
  if (!loading.value) await restoreScroll();
});
watch([loading, currentUnitKey], () => {
  if (
    !loading.value &&
    !error.value &&
    currentUnitKey.value &&
    route.query.unit !== currentUnitKey.value
  )
    void router.replace({ query: { ...route.query, unit: currentUnitKey.value } });
});
watch(title, (t) => {
  document.title = `${t} · ${item.value?.title || "漫画"}`;
});
async function restoreScroll() {
  const request = ++restoreGeneration;
  restoring = true;
  await nextTick();
  if (request !== restoreGeneration) return;
  if (mode.value === "scroll") {
    const vp = viewport.value,
      el = vp?.querySelector<HTMLElement>(`[data-page="${pageIndex.value}"]`);
    if (vp && el)
      vp.scrollTop = el.offsetTop - (vp.querySelector<HTMLElement>(".comic-strip")?.offsetTop ?? 0);
  } else if (viewport.value) viewport.value.scrollTop = 0;
  requestAnimationFrame(() => {
    if (request === restoreGeneration) restoring = false;
  });
}
function onScroll() {
  if (mode.value !== "scroll" || restoring || loading.value || frame) return;
  frame = requestAnimationFrame(() => {
    frame = 0;
    const vp = viewport.value;
    if (!vp) return;
    const line = vp.getBoundingClientRect().top + Math.min(vp.clientHeight * 0.35, 240);
    let index = pageIndex.value;
    for (const el of vp.querySelectorAll<HTMLElement>("[data-page]")) {
      if (el.getBoundingClientRect().top <= line) index = Number(el.dataset.page);
      else break;
    }
    if (index !== pageIndex.value) reader.setPage(index);
  });
}
async function jump(index: number) {
  reader.setPage(index);
  await restoreScroll();
}
function turn(delta: number) {
  const target =
    (mode.value === "spread" ? spreadStart.value : pageIndex.value) +
    delta * (mode.value === "spread" ? 2 : 1);
  if (target >= images.value.length) void reader.changeChapter(1);
  else if (target < 0) void reader.changeChapter(-1);
  else void jump(target);
}
function addBookmark() {
  if (unitIndex.value < 0 || !images.value.length) return;
  if (marked.value)
    bookmarks.value = bookmarks.value.filter(
      (b) => !(b.chapter === unitIndex.value && b.page === pageIndex.value),
    );
  else
    bookmarks.value.unshift({
      id: crypto.randomUUID(),
      chapter: unitIndex.value,
      unitKey: currentUnitKey.value,
      title: title.value,
      page: pageIndex.value,
      ratio: pageIndex.value / Math.max(1, images.value.length - 1),
      createdAt: new Date().toISOString(),
    });
  bookmarks.value = bookmarks.value.slice(0, 200);
  writeStored(bookmarkKey.value, bookmarks.value);
}
async function gotoBookmark(b: ReadingBookmark) {
  const u = b.unitKey ? units.value.find((u) => u.unitKey === b.unitKey) : units.value[b.chapter];
  if (!u) return;
  panel.value = "";
  await reader.openUnit(u.unitKey);
  if (currentUnitKey.value === u.unitKey && !error.value) await jump(b.page ?? 0);
}
function removeBookmark(id: string) {
  bookmarks.value = bookmarks.value.filter((b) => b.id !== id);
  writeStored(bookmarkKey.value, bookmarks.value);
}
async function fullscreen() {
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await document.documentElement.requestFullscreen();
  } catch {
    warning.value = "当前浏览器不支持全屏，可以使用专注模式";
  }
}
function keydown(e: KeyboardEvent) {
  if (e.key === "Escape") {
    panel.value = "";
    chrome.value = true;
    return;
  }
  if (isTyping(e.target) || panel.value || loading.value || e.ctrlKey || e.metaKey || e.altKey)
    return;
  if (["ArrowLeft", "ArrowRight", "PageDown", "PageUp", " "].includes(e.key)) {
    e.preventDefault();
    if (mode.value === "scroll" && ["PageDown", "PageUp", " "].includes(e.key))
      viewport.value?.scrollBy({
        top: (e.key === "PageUp" ? -1 : 1) * viewport.value.clientHeight * 0.85,
      });
    else
      turn(
        e.key === "ArrowLeft"
          ? isRtl.value
            ? 1
            : -1
          : e.key === "ArrowRight"
            ? isRtl.value
              ? -1
              : 1
            : e.key === "PageUp"
              ? -1
              : 1,
      );
  } else if (e.key.toLowerCase() === "f") void fullscreen();
  else if (e.key.toLowerCase() === "h") chrome.value = !chrome.value;
  else if (e.key.toLowerCase() === "b") addBookmark();
  else if (e.key.toLowerCase() === "c") panel.value = "chapters";
}
function swipe(e: TouchEvent) {
  if (mode.value === "scroll" || zoom.value > 100) return;
  const delta = e.changedTouches[0].clientX - touchX,
    dy = e.changedTouches[0].clientY - touchY;
  if (Math.abs(delta) > 70 && Math.abs(delta) > Math.abs(dy))
    turn((delta < 0 ? 1 : -1) * (isRtl.value ? -1 : 1));
}
function flush() {
  void reader.saveNow();
}
function visibility() {
  if (document.hidden) flush();
}
onMounted(() => {
  window.addEventListener("keydown", keydown);
  window.addEventListener("pagehide", flush);
  document.addEventListener("visibilitychange", visibility);
});
onBeforeUnmount(() => {
  void reader.dispose();
  cancelAnimationFrame(frame);
  document.title = originalTitle;
  window.removeEventListener("keydown", keydown);
  window.removeEventListener("pagehide", flush);
  document.removeEventListener("visibilitychange", visibility);
});
</script>
<template>
  <div
    class="reading-surface comic-reader"
    :data-theme="theme"
    :data-reader-motion="motionInstant ? 'instant' : undefined"
    :class="{ focused: !chrome }"
  >
    <Transition name="reader-top" :css="!motionInstant">
      <header
        v-show="chrome"
        :inert="!chrome"
        :aria-hidden="!chrome || undefined"
        class="comic-bar"
      >
        <button
          class="reading-icon"
          title="返回详情"
          aria-label="返回详情"
          @click="router.push(`/media/detail/${id}`)"
          ><ReaderIcon name="back"
        /></button>
        <div class="comic-heading"
          ><strong>{{ item?.title || "漫画阅读器" }}</strong
          ><span>{{ title }}</span></div
        >
        <button
          class="reading-icon"
          title="章节目录 (C)"
          aria-label="章节目录"
          @click="panel = 'chapters'"
          ><ReaderIcon name="menu"
        /></button>
        <button
          class="reading-icon"
          :class="{ active: marked }"
          title="添加或移除书签 (B)"
          aria-label="添加或移除书签"
          :aria-pressed="marked"
          @click="addBookmark"
          ><ReaderIcon name="bookmark"
        /></button>
        <button
          class="reading-icon"
          title="阅读设置"
          aria-label="阅读设置"
          @click="panel = 'settings'"
          ><ReaderIcon name="settings"
        /></button>
        <button
          class="reading-icon desktop-control"
          title="全屏 (F)"
          aria-label="全屏"
          @click="fullscreen"
          ><ReaderIcon name="full"
        /></button>
        <button
          class="reading-icon"
          title="专注阅读 (H)"
          aria-label="专注阅读"
          @click="chrome = false"
          ><ReaderIcon name="focus"
        /></button>
      </header>
    </Transition>
    <main
      ref="viewport"
      class="comic-viewport"
      :class="[mode, fit]"
      :style="{ '--comic-zoom': zoom / 100, '--comic-gap': `${gap}px` }"
      @scroll.passive="onScroll"
      @touchstart.passive="
        touchX = $event.touches[0].clientX;
        touchY = $event.touches[0].clientY;
      "
      @touchend.passive="swipe"
    >
      <div v-if="loading" class="comic-state" role="status"
        ><div class="comic-spinner" />正在加载章节…</div
      >
      <div v-else-if="error" class="comic-state" role="alert"
        ><p>{{ error }}</p
        ><button
          class="reading-button"
          @click="
            item
              ? reader.openUnit(currentUnitKey, true)
              : reader.load(String(route.query.unit || ''))
          "
          >重新加载</button
        ></div
      >
      <LegacyMediaFrame
        v-else-if="legacyDoc"
        :key="currentUnitKey"
        :html="legacyDoc.html"
        :iframe-key="legacyDoc.iframeKey"
        :restore="legacyDoc.restore"
        @kvchange="reader.setLegacyState"
        @warn="warning = $event"
      />
      <template v-else-if="images.length">
        <div v-if="mode === 'scroll'" class="comic-strip">
          <section
            v-for="(img, index) in images"
            :key="`${currentUnitKey}:${index}`"
            :data-page="index"
            class="comic-sheet"
            ><ComicPageImage
              :url="img.url"
              :page="index + 1"
              :eager="index <= pageIndex + 1"
              @refresh="reader.openUnit(currentUnitKey, true)"
            /><small>{{ index + 1 }} / {{ images.length }}</small></section
          >
          <div class="chapter-end"
            ><span>本章读完了</span
            ><button
              class="reading-button primary"
              :disabled="unitIndex >= units.length - 1"
              @click="reader.changeChapter(1)"
              >{{ unitIndex >= units.length - 1 ? "已到最后一章" : "阅读下一章"
              }}<ReaderIcon name="right" /></button
          ></div>
        </div>
        <div v-else class="comic-pages" :class="{ rtl: isRtl }"
          ><section
            v-for="img in visible"
            :key="`${currentUnitKey}:${img.index}`"
            class="comic-sheet"
            ><ComicPageImage
              :url="img.url"
              :page="img.index + 1"
              eager
              @refresh="reader.openUnit(currentUnitKey, true)" /></section
        ></div>
      </template>
      <div v-else class="comic-state"
        ><p>{{ warning || "没有可读图片" }}</p
        ><button class="reading-button" @click="reader.openUnit(currentUnitKey, true)"
          >重新获取</button
        ></div
      >
    </main>
    <Transition name="reader-toggle" :css="!motionInstant"
      ><button
        v-show="!chrome"
        class="reading-icon show-controls"
        aria-label="显示阅读工具"
        title="显示阅读工具 (H)"
        @click="chrome = true"
        ><ReaderIcon name="menu" /></button
    ></Transition>
    <Transition name="reader-bottom" :css="!motionInstant">
      <footer
        v-show="chrome"
        :inert="!chrome"
        :aria-hidden="!chrome || undefined"
        class="comic-footer"
      >
        <button
          class="reading-icon"
          :disabled="loading || unitIndex <= 0"
          aria-label="上一章"
          title="上一章"
          @click="reader.changeChapter(-1)"
          ><ReaderIcon name="left"
        /></button>
        <div class="comic-progress"
          ><div
            ><span>{{ images.length ? `${pageIndex + 1} / ${images.length} 页` : "阅读进度" }}</span
            ><button @click="panel = 'bookmarks'">书签 {{ bookmarks.length || "" }}</button
            ><span class="sync-label">{{
              syncState === "local"
                ? "进度已保存在本机"
                : syncState === "saving"
                  ? "保存中"
                  : `${Math.max(0, unitIndex + 1)} / ${units.length} 章`
            }}</span></div
          ><input
            class="reading-range"
            type="range"
            aria-label="阅读页码"
            min="0"
            :max="Math.max(0, images.length - 1)"
            :value="pageIndex"
            :disabled="!images.length || loading"
            @input="jump(Number(($event.target as HTMLInputElement).value))"
        /></div>
        <template v-if="mode !== 'scroll'"
          ><button
            class="reading-icon"
            :disabled="loading || !images.length || (pageIndex === 0 && unitIndex <= 0)"
            aria-label="上一页"
            @click="turn(-1)"
            ><ReaderIcon name="left" /></button
          ><button
            class="reading-icon"
            :disabled="
              loading ||
              !images.length ||
              (spreadStart + (mode === 'spread' ? 2 : 1) >= images.length &&
                unitIndex >= units.length - 1)
            "
            aria-label="下一页"
            @click="turn(1)"
            ><ReaderIcon name="right" /></button
        ></template>
        <button
          class="reading-icon"
          :disabled="loading || unitIndex >= units.length - 1"
          aria-label="下一章"
          title="下一章"
          @click="reader.changeChapter(1)"
          ><ReaderIcon name="right"
        /></button>
      </footer>
    </Transition>
    <ReaderPanel
      :open="!!panel"
      :instant="motionInstant"
      :title="
        displayedPanel === 'chapters'
          ? '章节目录'
          : displayedPanel === 'bookmarks'
            ? '我的书签'
            : '阅读设置'
      "
      :theme="theme"
      :subtitle="item?.title"
      @close="panel = ''"
    >
      <template v-if="displayedPanel === 'settings'">
        <div class="reading-setting"
          ><label>阅读方式</label
          ><div class="reading-segments"
            ><button
              v-for="m in [
                { key: 'scroll', name: '长条' },
                { key: 'paged', name: '单页' },
                { key: 'spread', name: '双页' },
              ]"
              :key="m.key"
              :aria-pressed="mode === m.key"
              @click="mode = m.key"
              >{{ m.name }}</button
            ></div
          ></div
        >
        <div class="reading-setting"
          ><label>背景</label
          ><div class="reading-themes"
            ><button
              v-for="t in READING_THEMES"
              :key="t.value"
              :aria-pressed="theme === t.value"
              @click="theme = t.value"
              ><i :style="{ background: t.color }" />{{ t.label }}</button
            ></div
          ></div
        >
        <div class="reading-setting"
          ><label
            >图片缩放<output>{{ zoom }}%</output></label
          ><input
            v-model.number="zoom"
            class="reading-range"
            type="range"
            min="50"
            max="200"
            step="10"
            aria-label="图片缩放"
        /></div>
        <div v-if="mode !== 'scroll'" class="reading-setting"
          ><label>图片适配</label
          ><div class="reading-segments"
            ><button :aria-pressed="fit === 'screen'" @click="fit = 'screen'">适应屏幕</button
            ><button :aria-pressed="fit === 'width'" @click="fit = 'width'">适应宽度</button></div
          ></div
        >
        <div v-if="mode !== 'scroll'" class="reading-setting"
          ><label>翻页方向</label
          ><div class="reading-segments"
            ><button
              v-for="d in [
                { key: 'auto', name: '跟随源' },
                { key: 'ltr', name: '从左到右' },
                { key: 'rtl', name: '从右到左' },
              ]"
              :key="d.key"
              :aria-pressed="rtl === d.key"
              @click="rtl = d.key"
              >{{ d.name }}</button
            ></div
          ></div
        >
        <div v-if="mode === 'scroll'" class="reading-setting"
          ><label
            >页间距<output>{{ gap }} px</output></label
          ><input
            v-model.number="gap"
            class="reading-range"
            type="range"
            min="0"
            max="32"
            step="4"
            aria-label="页间距"
        /></div>
        <p class="reading-hint"
          >方向键翻页 · C 目录 · B 书签 · H 专注 · F
          全屏。单页与双页模式可左右滑动翻页。缩放后可滚动查看图片。</p
        ><p v-if="warning" class="reading-hint">{{ warning }}</p>
      </template>
      <template v-else-if="displayedPanel === 'chapters'"
        ><input
          v-model="query"
          class="reading-input"
          placeholder="搜索章节"
          aria-label="搜索章节"
        /><div class="reading-row"
          ><p class="reading-hint">{{ catalog.length }} 章</p
          ><button class="reading-button" @click="reverse = !reverse">{{
            reverse ? "倒序" : "正序"
          }}</button></div
        ><ul class="reading-list"
          ><li v-for="{ unit, index } in catalog" :key="unit.unitKey"
            ><button
              :aria-current="unit.unitKey === currentUnitKey"
              @click="
                panel = '';
                reader.openUnit(unit.unitKey);
              "
              ><span class="reading-number">{{ index + 1 }}</span
              >{{ unit.title }}</button
            ></li
          ></ul
        ><p v-if="!catalog.length" class="reading-empty">没有匹配的章节</p></template
      >
      <template v-else
        ><p class="reading-hint">书签保存在此浏览器，阅读进度自动同步。</p
        ><p v-if="!bookmarks.length" class="reading-empty">读到喜欢的地方，点击书签图标留下标记。</p
        ><ul class="reading-list"
          ><li v-for="b in bookmarks" :key="b.id" class="reading-row"
            ><button @click="gotoBookmark(b)"
              ><ReaderIcon name="bookmark" /><span
                >{{ b.title }}<br /><small>第 {{ (b.page ?? 0) + 1 }} 页</small></span
              ></button
            ><button class="reading-icon" aria-label="删除书签" @click="removeBookmark(b.id)"
              ><ReaderIcon name="trash" /></button></li></ul
      ></template>
    </ReaderPanel>
  </div>
</template>
<style scoped>
.comic-reader {
  position: relative;
  height: 100vh;
  height: 100dvh;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.comic-bar {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 8px max(16px, env(safe-area-inset-right)) 8px max(16px, env(safe-area-inset-left));
  padding-top: calc(8px + env(safe-area-inset-top));
  border-bottom: 1px solid var(--read-line);
  background: var(--read-panel);
}
.comic-heading {
  flex: 1;
  min-width: 0;
  display: grid;
  gap: 3px;
  padding: 0 12px;
}
.comic-heading strong {
  font-size: 14px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.comic-heading span {
  font-size: 11px;
  color: var(--read-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.comic-viewport {
  flex: 1;
  min-height: 0;
  overflow: auto;
  position: relative;
  overscroll-behavior: contain;
  scrollbar-width: thin;
}
.comic-strip {
  width: calc(min(100%, 860px) * var(--comic-zoom));
  margin: auto;
}
.comic-sheet {
  position: relative;
  margin: 0 auto;
}
.comic-strip .comic-sheet {
  margin-bottom: var(--comic-gap);
}
.comic-sheet small {
  position: absolute;
  bottom: 6px;
  right: 10px;
  background: #0008;
  color: #fff;
  border-radius: 5px;
  padding: 3px 6px;
  font-size: 10px;
  pointer-events: none;
}
.comic-pages {
  display: flex;
  gap: 4px;
  justify-content: center;
  width: calc(100% * var(--comic-zoom));
  min-height: 100%;
  margin: auto;
}
.comic-pages.rtl {
  flex-direction: row-reverse;
}
.comic-pages .comic-sheet {
  flex: 1;
  max-width: 860px;
  min-width: 0;
  margin: 0;
}
.screen .comic-pages .comic-sheet :deep(.comic-image) {
  height: calc((100vh - 142px) * var(--comic-zoom));
  height: calc((100dvh - 142px) * var(--comic-zoom));
}
.focused .screen .comic-pages .comic-sheet :deep(.comic-image) {
  height: calc(100vh * var(--comic-zoom));
  height: calc(100dvh * var(--comic-zoom));
}
.screen .comic-pages :deep(img) {
  width: 100%;
  height: 100%;
  object-fit: contain;
}
.comic-state {
  display: flex;
  min-height: 100%;
  align-items: center;
  justify-content: center;
  flex-direction: column;
  gap: 18px;
  padding: 32px;
  box-sizing: border-box;
  color: var(--read-muted);
  font-size: 14px;
  text-align: center;
}
.comic-spinner {
  width: 28px;
  height: 28px;
  border: 2px solid var(--read-line);
  border-top-color: var(--read-accent);
  border-radius: 50%;
  animation: spin 1s linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
.chapter-end {
  display: grid;
  justify-items: center;
  gap: 18px;
  padding: 60px 20px;
  color: var(--read-muted);
  font-size: 13px;
}
.comic-footer {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 20px calc(8px + env(safe-area-inset-bottom));
  border-top: 1px solid var(--read-line);
  background: var(--read-panel);
}
.comic-progress {
  flex: 1;
  min-width: 0;
  max-width: 700px;
  margin: auto;
}
.comic-progress > div {
  display: flex;
  align-items: center;
  gap: 14px;
  font-size: 11px;
  color: var(--read-muted);
}
.comic-progress button {
  background: none;
  border: 0;
  padding: 2px;
  font-size: 11px;
}
.sync-label {
  margin-left: auto;
}
.show-controls {
  position: fixed;
  right: 18px;
  top: calc(16px + env(safe-area-inset-top));
  z-index: 10;
  background: var(--read-panel);
  box-shadow: 0 2px 20px #0004;
  opacity: 0.8;
}
@media (max-width: 600px) {
  .comic-bar {
    gap: 0;
    padding-inline: 6px;
  }
  .comic-heading {
    padding: 0 4px;
  }
  .desktop-control {
    display: none;
  }
  .comic-bar .reading-icon {
    width: 36px;
    height: 40px;
  }
  .comic-footer {
    padding-inline: 6px;
    gap: 2px;
  }
  .sync-label {
    display: none;
  }
}
@media (prefers-reduced-motion: reduce) {
  .comic-spinner {
    animation: none;
  }
}
</style>
