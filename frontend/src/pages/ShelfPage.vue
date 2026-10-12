<script setup lang="ts">
import { onMounted, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { MiuixButton, MiuixDialog, MiuixProgressIndicator } from "miuix-vue";
import { api, errMsg, coverProxyUrl } from "@/api/client";
import type { ShelfEntry, ShelfOrder, ShelfSort } from "@/api/client";
import { FALLBACK_COVER_SVG, onCoverError } from "@/utils/cover";
import LoadingImage from "@/components/LoadingImage.vue";
import LocalBookImportDialog from "@/components/LocalBookImportDialog.vue";
import { useAuth } from "@/stores/auth";
import { openDetail, openReader } from "@/utils/reader";

const $router = useRouter();
const auth = useAuth();
const showImport = ref(false);

const items = ref<ShelfEntry[]>([]);
const loading = ref(true);
const error = ref("");

/* 书架排序：加入时间 / 最近更新 / 最后阅读（记忆上次选择与方向） */
const SORTS: { key: ShelfSort; label: string; hint: string }[] = [
  { key: "added", label: "加入时间", hint: "按加入书架的时间排" },
  { key: "updated", label: "最近更新", hint: "按书源检测到新章的时间排" },
  { key: "read", label: "最后阅读", hint: "按最后阅读时间排，没读过的垫底" },
];
const storedSort = localStorage.getItem("shelf_sort") as ShelfSort | null;
const sortKey = ref<ShelfSort>(
  storedSort && SORTS.some((s) => s.key === storedSort) ? storedSort : "added",
);

/* 排序方向：desc 倒序（新的在前，默认）/ asc 正序（旧的在前），同样记忆 */
const storedDir = localStorage.getItem("shelf_order");
const sortDir = ref<ShelfOrder>(storedDir === "asc" ? "asc" : "desc");

watch([sortKey, sortDir], ([k, d]) => {
  localStorage.setItem("shelf_sort", k);
  localStorage.setItem("shelf_order", d);
  // 切换排序只静默刷新，不再翻 loading —— 网格保持挂载，由模板里的
  // TransitionGroup 对被复用节点做 FLIP 平滑位移，不闪加载条、不重播入场。
  void load();
});

onMounted(load);

async function load() {
  // loading 只在首屏展示（const loading = ref(true)）；排序/删除/刷新目录
  // 复用这条路径，但不再翻转 loading。
  try {
    items.value = (await api.shelf(sortKey.value, sortDir.value)).items;
    error.value = "";
  } catch (e) {
    error.value = errMsg(e);
  } finally {
    loading.value = false;
  }
}

/* 删除确认 / 错误提示：一律走主题化界面内对话框，不用浏览器 confirm/alert */
const delTarget = ref<ShelfEntry | null>(null);
const removing = ref(false);
const notice = ref("");

function askRemove(it: ShelfEntry) {
  delTarget.value = it;
}

async function doRemove() {
  const t = delTarget.value;
  if (!t || removing.value) return;
  removing.value = true;
  try {
    await api.shelfRemove(t.id);
    delTarget.value = null;
    await load();
  } catch (e) {
    notice.value = errMsg(e);
    delTarget.value = null;
  } finally {
    removing.value = false;
  }
}

function openReaderPage(it: ShelfEntry) {
  void openReader($router, {
    sourceUrl: it.sourceUrl,
    bookUrl: it.bookUrl,
    name: it.name ?? "",
    author: it.author ?? "",
    coverUrl: it.coverUrl ?? "",
    intro: it.intro ?? "",
    lastChapter: it.lastChapter ?? "",
    tocUrl: it.tocUrl ?? "",
  });
}

/** 详情页（书籍档案 / 目录 / 加入书架），与阅读器入口共用同一套参数。 */
function openDetails(it: ShelfEntry) {
  void openDetail($router, {
    sourceUrl: it.sourceUrl,
    bookUrl: it.bookUrl,
    name: it.name ?? "",
    author: it.author ?? "",
    coverUrl: it.coverUrl ?? "",
    intro: it.intro ?? "",
    lastChapter: it.lastChapter ?? "",
    tocUrl: it.tocUrl ?? "",
  });
}

async function refreshToc(it: ShelfEntry) {
  try {
    const r = await api.shelfRefreshToc(it.id);
    if (!r.ok && r.message) notice.value = r.message;
    await load();
  } catch (e) {
    notice.value = errMsg(e);
  }
}

/** 阅读进度百分比（有章节总数与章节下标才可算）。 */
function percent(it: ShelfEntry): number | null {
  if (!it.progress || !it.toc?.chapters || it.progress.chapterIndex < 0) return null;
  return Math.min(100, Math.round(((it.progress.chapterIndex + 1) / it.toc.chapters) * 100));
}

/** 副标题一行：进度 > 章节数 > 最近更新；空串时仍占位，保证卡片等高。 */
function subText(it: ShelfEntry): string {
  if (percent(it) != null) return `读到 ${percent(it)!}% · ${it.progress?.chapterTitle ?? ""}`;
  if (it.toc?.chapters) return `共 ${it.toc.chapters} 章 · 未读`;
  return it.lastChapter ? `更新到 ${it.lastChapter}` : "";
}
</script>

<template>
  <div>
    <div class="page-head">
      <div>
        <h2 class="page-title">书架</h2>
        <p v-if="items.length" class="page-sub">{{ items.length }} 本 · 点击封面继续阅读</p>
      </div>
      <div class="head-actions">
        <MiuixButton @click="$router.push('/search')">去搜索添加</MiuixButton>
        <MiuixButton v-if="auth.can('books.shelf.write')" type="primary" @click="showImport = true"
          >导入 TXT / EPUB</MiuixButton
        >
      </div>
    </div>

    <!-- 排序：方式 + 方向（正序=旧的在前 / 倒序=新的在前） -->
    <div class="sort-row">
      <div class="sort-keys" role="tablist" aria-label="书架排序">
        <button
          v-for="s in SORTS"
          :key="s.key"
          type="button"
          role="tab"
          class="chip small sort-chip"
          :class="{ selected: sortKey === s.key }"
          :aria-selected="sortKey === s.key"
          :title="s.hint"
          @click="sortKey = s.key"
          >{{ s.label }}</button
        >
      </div>
      <button
        type="button"
        class="chip small sort-chip dir-chip"
        :aria-label="
          sortDir === 'asc'
            ? '当前正序：旧的在前，点击切换为倒序'
            : '当前倒序：新的在前，点击切换为正序'
        "
        @click="sortDir = sortDir === 'asc' ? 'desc' : 'asc'"
      >
        <svg
          class="dir-arrow"
          :class="{ up: sortDir === 'asc' }"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="2"
          stroke-linecap="round"
          stroke-linejoin="round"
          aria-hidden="true"
        >
          <path d="M12 5v14" />
          <path d="m19 12-7 7-7-7" /></svg
        >{{ sortDir === "asc" ? "正序" : "倒序" }}
      </button>
    </div>

    <div v-if="loading" class="center"><MiuixProgressIndicator /></div>
    <div v-else-if="error" class="center err">{{ error }}</div>

    <div v-else-if="!items.length" class="empty-state">
      <span class="es-icon">
        <svg
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="1.4"
          stroke-linecap="round"
          stroke-linejoin="round"
          aria-hidden="true"
        >
          <path d="M5.5 20V7.5" />
          <path d="M10 20V4.5" />
          <path d="M14.5 20V7.5" />
          <path d="m18.9 18.6-2.2-11" />
          <path d="M3.8 20h16.4" />
        </svg>
      </span>
      <span class="es-title">书架还是空的</span>
      <span>搜一本书加进来，随时接着读。</span>
      <span class="es-act">
        <MiuixButton type="primary" @click="$router.push('/search')">去搜索添加</MiuixButton>
      </span>
    </div>

    <!-- 封面优先的瓷砖网格：点击即续读；详情/删除固定在卡片底部操作排。
         排序/换方向时网格不重挂载 —— 用 TransitionGroup 对被复用的节点做
         FLIP 平滑位移（见 .shelf-flip-move），不再闪加载条、也不重放入场错帧。 -->
    <TransitionGroup v-else name="shelf-flip" tag="div" class="cover-grid">
      <div
        v-for="it in items"
        :key="it.id"
        class="ctile shelf-tile"
        role="button"
        tabindex="0"
        @click="openReaderPage(it)"
        @keydown.enter.prevent="openReaderPage(it)"
      >
        <span class="ctile-cover">
          <LoadingImage
            :src="it.coverUrl ? coverProxyUrl(it.coverUrl) : FALLBACK_COVER_SVG"
            @error="onCoverError($event, it.coverUrl)"
          />
          <span v-if="it.hasUpdate" class="ctile-badge upd-badge" title="目录刷新检测到新章节"
            >有更新</span
          >
          <span v-else-if="it.toc && it.toc.status === 'running'" class="ctile-badge"
            >目录抓取中…</span
          >
          <span v-else-if="it.toc && it.toc.status === 'queued'" class="ctile-badge">排队中…</span>
          <span
            v-else-if="it.toc && it.toc.status === 'error'"
            class="ctile-badge err"
            :title="it.toc.error"
            >目录失败</span
          >
        </span>

        <span class="ctile-name">{{ it.name }}</span>
        <span class="ctile-sub">{{ subText(it) }}</span>
        <span class="ctile-progress" :class="{ idle: percent(it) == null }"
          ><i :style="{ width: `${percent(it) ?? 0}%` }"
        /></span>
        <span class="ctile-meta">{{ it.author || "佚名" }}</span>

        <span class="tile-ops">
          <span class="tile-ops-left">
            <button
              v-if="it.toc?.status === 'error'"
              type="button"
              class="tbtn"
              title="上次目录抓取失败，点击重试"
              @click.stop="refreshToc(it)"
              >重试目录</button
            >
            <button type="button" class="tbtn" @click.stop="openDetails(it)">详情</button>
          </span>
          <button type="button" class="tbtn danger" @click.stop="askRemove(it)">删除</button>
        </span>
      </div>
    </TransitionGroup>

    <!-- 删除确认：界面内主题化对话框（替代浏览器 confirm） -->
    <MiuixDialog
      :model-value="!!delTarget"
      title="删除这本书？"
      :close-on-click-modal="!removing"
      @update:model-value="
        (v: boolean) => {
          if (!v && !removing) delTarget = null;
        }
      "
    >
      <div class="dlg">
        <p class="dlg-text">
          将把<b>《{{ delTarget?.name }}》</b>从书架里删除，阅读进度不再保留。之后可重新搜索添加。
        </p>
      </div>
      <div class="dlg-actions">
        <MiuixButton :disabled="removing" @click="delTarget = null">取消</MiuixButton>
        <MiuixButton class="del-btn" :disabled="removing" @click="doRemove">删除</MiuixButton>
      </div>
    </MiuixDialog>

    <!-- 操作失败提示：同样走主题化对话框（替代浏览器 alert） -->
    <MiuixDialog
      :model-value="!!notice"
      title="提示"
      @update:model-value="
        (v: boolean) => {
          if (!v) notice = '';
        }
      "
    >
      <div class="dlg">
        <p class="dlg-text">{{ notice }}</p>
      </div>
      <div class="dlg-actions">
        <MiuixButton type="primary" @click="notice = ''">我知道了</MiuixButton>
      </div>
    </MiuixDialog>
    <LocalBookImportDialog v-model="showImport" @imported="load" />
  </div>
</template>

<style scoped>
.head-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
@media (max-width: 600px) {
  .page-head {
    align-items: flex-start;
    flex-direction: column;
    gap: 12px;
  }
}
.sort-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin: -6px 0 16px;
}
.sort-keys {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.sort-chip {
  padding: 5px 13px;
  font-size: 12px;
}
.dir-chip {
  margin-left: auto;
}
.dir-arrow {
  width: 13px;
  height: 13px;
}
@media (prefers-reduced-motion: no-preference) {
  .dir-arrow {
    transition: transform 0.35s var(--app-ease-spring, cubic-bezier(0.3, 1.12, 0.4, 1));
  }
}
.dir-arrow.up {
  transform: rotate(180deg);
}
.upd-badge {
  background: color-mix(in srgb, #e5484d 90%, transparent);
  color: #fff;
}

/* 排序/换方向时被复用的封面做 FLIP 平滑位移（TransitionGroup 的 -move 类）。
 * 只动 transform，合成器友好；减弱动态偏好下退为瞬移。 */
@media (prefers-reduced-motion: no-preference) {
  .shelf-flip-move {
    transition: transform 0.5s var(--app-ease-spring, cubic-bezier(0.3, 1.12, 0.4, 1));
  }
}

/* ---- 卡片尺寸统一（与首页同构：一行标题 → 进度 → 作者） ----
 * 文字区行数钉死（书名/进度/作者各一行，超出省略），进度条槽常驻占位，
 * 底部操作排固定高度 —— 无论书处于什么状态，每张卡片等高等宽。 */
.shelf-tile .ctile-name,
.shelf-tile .ctile-meta,
.shelf-tile .ctile-sub {
  height: 1.35em;
  line-height: 1.35;
}
/* 未开始阅读：隐藏轨道但保留占位，卡片高度不变 */
.shelf-tile .ctile-progress.idle {
  visibility: hidden;
}

/* ---- 卡片底部操作排：详情在左，删除在右 ---- */
.tile-ops {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-height: 27px;
}
.tile-ops-left {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.tbtn {
  border: 1px solid var(--m-color-outline);
  background: transparent;
  color: var(--m-color-on-surface-secondary);
  border-radius: 999px;
  padding: 3px 12px;
  font-size: 12px;
  line-height: 19px;
  cursor: pointer;
  font-family: inherit;
  white-space: nowrap;
  user-select: none;
}
@media (prefers-reduced-motion: no-preference) {
  /* 底色响应要快，形变走弹簧 —— 与全局 chip 同一套手感 */
  .tbtn {
    transition:
      background 0.12s ease-out,
      border-color 0.12s ease-out,
      color 0.12s ease-out,
      transform 0.35s var(--app-ease-spring, cubic-bezier(0.3, 1.12, 0.4, 1));
  }
}
.tbtn:hover {
  background: var(--m-color-secondary-container);
  border-color: transparent;
  color: var(--m-color-on-secondary-container);
}
.tbtn:active {
  transform: scale(0.94);
}
.tbtn.danger {
  color: var(--m-color-error);
  border-color: color-mix(in srgb, var(--m-color-error) 45%, transparent);
}
.tbtn.danger:hover {
  background: color-mix(in srgb, var(--m-color-error) 14%, transparent);
  color: var(--m-color-error);
}

/* ---- 对话框内容 ---- */
.dlg {
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-width: 340px;
}
.dlg-text {
  margin: 0;
  font-size: 13.5px;
  line-height: 1.65;
  color: var(--m-color-on-surface-secondary);
  overflow-wrap: anywhere;
}
.dlg-text b {
  color: var(--m-color-on-surface);
  font-weight: 600;
}
/* 危险动作确认键：沿用 MiuixButton 形制与按压反馈，仅换成主题错误色。
 * 选择器带足权重，盖过 miuix / md3e 对默认按钮的底色覆盖。 */
.dlg-actions button.m-button.m-button--default.del-btn {
  background: var(--m-color-error);
  color: var(--m-color-on-error);
}
</style>
