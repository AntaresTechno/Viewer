<script setup lang="ts">
/**
 * 发现页。
 *
 * legado 的发现页不是一个分类列表，而是书源自己拼的 **flex 控件矩阵**：
 * `exploreUrl` 返回 ~200 个带权重（layout_flexBasisPercent）的按钮，外加
 * text / button / toggle / select 四种交互控件（番茄书源的「关键词输入 /
 * 搜索 / ⚙ / 分类下拉 / 偏好下拉」就是这类）。每个控件带一条 `action`
 * JS，必须在服务端求值 —— 它调的是书源 jsLib 里的函数，要签名、发请求、
 * 读写 infoMap，前端拿不到。
 *
 * 因此本页的职责是：
 * 1. 按 legado 的 flex 算法把控件排成网格（utils/exploreLayout.ts）；
 * 2. 按 type 渲染成对应控件；
 * 3. 把点击事件和值回传给服务端求值；
 * 4. 响应服务端回传的信号：refresh（重拉分类）/ openLogin（打开书源
 *    登录）/ searchKey（跳搜索页）。
 */
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { MiuixButton, MiuixProgressIndicator } from "miuix-vue";
import { api, errMsg, coverProxyUrl } from "@/api/client";
import type { BookResult, ExploreActionResult, ExploreKind, SourceRow } from "@/api/client";
import { FALLBACK_COVER_SVG, onCoverError } from "@/utils/cover";
import LoadingImage from "@/components/LoadingImage.vue";
import { openDetail } from "@/utils/reader";
import { calculateFlexRows, flexLayout, rowSpan } from "@/utils/exploreLayout";
import SourceLoginDialog from "@/components/SourceLoginDialog.vue";
import { useAuth } from "@/stores/auth";
import { useRequestGate } from "@/composables/useRequestGate";
import SourceFailures from "@/components/SourceFailures.vue";

defineProps<{ embedded?: boolean }>();
const $router = useRouter();
const auth = useAuth();

/** legado 用 6 格一行（ExploreScreen 的 totalSpan < 6 补白）。 */
const MAX_SPAN = 6;

const sources = ref<SourceRow[]>([]);
const activeSource = ref("");
const kinds = ref<ExploreKind[]>([]);
/** 控件当前值（服务端 infoMap 的快照），用于回显 select / toggle / text。 */
const values = ref<Record<string, string>>({});
const activeKindUrl = ref("");
const books = ref<BookResult[]>([]);
const page = ref(1);
const loading = ref(false);
const loadingKinds = ref(false);
const loadingSources = ref(true);
const error = ref("");
const done = ref(false);
const logs = ref<string[]>([]);
const acting = ref(false);
const showLogin = ref(false);
const kindsRequest = useRequestGate();
const booksRequest = useRequestGate();
const actionRequest = useRequestGate();
const sourceRequest = useRequestGate();
const sourceFilter = ref("");
const pickerOpen = ref(true);
const filteredSources = computed(() =>
  sources.value.filter((s) =>
    `${s.sourceName} ${s.sourceUrl} ${s.sourceGroup}`
      .toLowerCase()
      .includes(sourceFilter.value.trim().toLowerCase()),
  ),
);
const errorPhase = ref<"sources" | "kinds" | "books" | "action">("sources");
let lastAction: { kind: ExploreKind; value?: string | null } | undefined;
let kindsController: AbortController | undefined;
let booksController: AbortController | undefined;
let actionController: AbortController | undefined;
onBeforeUnmount(() => {
  for (const gate of [sourceRequest, kindsRequest, booksRequest, actionRequest]) gate.invalidate();
  kindsController?.abort();
  booksController?.abort();
  actionController?.abort();
});

/** 按 legado flex 算法排好的控件行。 */
const kindRows = computed(() =>
  calculateFlexRows(kinds.value, MAX_SPAN, (k) => flexLayout(k.style)),
);

/** url 型分类（真正能翻出书籍的那些）。 */
const urlKinds = computed(() => kinds.value.filter((k) => !!k.url));

const canLogin = () => auth.can("legado.login");

/** 当前选中源的名字，用于登录对话框标题。 */
const activeSourceName = computed(
  () =>
    sources.value.find((s) => s.sourceUrl === activeSource.value)?.sourceName || activeSource.value,
);

onMounted(loadSources);
async function loadSources() {
  const isCurrent = sourceRequest.start();
  loadingSources.value = true;
  error.value = "";
  errorPhase.value = "sources";
  try {
    const r = await api.sourcesList();
    if (!isCurrent()) return;
    sources.value = r.items.filter((s) => s.enabled && s.hasExplore);
  } catch (e) {
    if (isCurrent()) error.value = errMsg(e);
  } finally {
    if (isCurrent()) loadingSources.value = false;
  }
}

function retry() {
  if (errorPhase.value === "sources") void loadSources();
  else if (errorPhase.value === "kinds") void loadKinds(activeSource.value);
  else if (errorPhase.value === "action" && lastAction)
    void runAction(lastAction.kind, lastAction.value);
  else void fetchBooks();
}

/** 点击源标签即选中并加载分类；进入页面时不自动请求。 */
async function selectSource(url: string) {
  if (url === activeSource.value) {
    pickerOpen.value = false;
    return;
  }
  kindsController?.abort();
  booksController?.abort();
  actionController?.abort();
  booksRequest.invalidate();
  actionRequest.invalidate();
  loading.value = false;
  acting.value = false;
  showLogin.value = false;
  activeSource.value = url;
  pickerOpen.value = false;
  lastAction = undefined;
  kinds.value = [];
  values.value = {};
  activeKindUrl.value = "";
  books.value = [];
  error.value = "";
  logs.value = [];
  done.value = false;
  await loadKinds(url);
}

async function loadKinds(url: string) {
  kindsController?.abort();
  const controller = (kindsController = new AbortController());
  const isCurrent = kindsRequest.start();
  loadingKinds.value = true;
  error.value = "";
  errorPhase.value = "kinds";
  try {
    const r = await api.exploreKinds(url, controller.signal);
    if (!isCurrent()) return;
    kinds.value = r.items;
    values.value = r.values ?? {};
    for (const kind of r.items) {
      if (!(kind.title in values.value))
        values.value[kind.title] = kind.default ?? kind.chars?.[0] ?? "";
    }
    if (!kinds.value.length) {
      error.value = "该书源的发现规则没有返回分类，可重试或选择其它书源。";
      return;
    }
    // 之前的分类可能已被 refreshExplore 换掉，重拉后要重新挑一个
    const still = kinds.value.some((k) => k.url === activeKindUrl.value);
    const next = still ? activeKindUrl.value : kinds.value.find((k) => k.url)?.url;
    booksController?.abort();
    booksRequest.invalidate();
    loading.value = false;
    activeKindUrl.value = "";
    books.value = [];
    if (next) await pickKind(next);
  } catch (e) {
    if (isCurrent()) error.value = errMsg(e);
  } finally {
    if (isCurrent()) loadingKinds.value = false;
  }
}

async function pickKind(url: string) {
  if (!url || activeKindUrl.value === url) return;
  booksRequest.invalidate();
  booksController?.abort();
  loading.value = false;
  error.value = "";
  activeKindUrl.value = url;
  page.value = 1;
  books.value = [];
  done.value = false;
  await fetchBooks();
}

async function fetchBooks() {
  if (!activeSource.value || !activeKindUrl.value || loading.value || done.value) return;
  loading.value = true;
  error.value = "";
  const isCurrent = booksRequest.start();
  const controller = (booksController = new AbortController());
  errorPhase.value = "books";
  try {
    const r = await api.exploreBooks(
      activeSource.value,
      activeKindUrl.value,
      page.value,
      controller.signal,
    );
    if (!isCurrent()) return;
    books.value.push(...r.items);
    done.value = r.items.length === 0;
    page.value += 1;
  } catch (e) {
    if (isCurrent()) error.value = errMsg(e);
  } finally {
    if (isCurrent()) loading.value = false;
  }
}

function valueOf(kind: ExploreKind): string {
  const cur = values.value[kind.title];
  if (cur !== undefined) return cur;
  return kind.default ?? kind.chars?.[0] ?? "";
}

/**
 * 执行控件动作：由服务端求值 action，前端响应回传的信号。
 *
 * 顺序（服务端保证）对齐 legado 的 ToggleTypeItem / SelectTypeItem：
 * 先把新值写进 infoMap，再执行 action —— 番茄的 action 读
 * `infoMap['分类：']` 取当前选中项，值没落盘动作就是空转。
 */
async function runAction(kind: ExploreKind, value?: string | null) {
  if (!activeSource.value || acting.value) return;
  const isCurrent = actionRequest.start();
  const source = activeSource.value;
  const previous = { ...values.value };
  lastAction = { kind, value };
  const controller = (actionController = new AbortController());
  if (value !== undefined && value !== null) values.value = { ...previous, [kind.title]: value };
  acting.value = true;
  error.value = "";
  errorPhase.value = "action";
  try {
    const res: ExploreActionResult = await api.exploreKindAction(
      source,
      kind,
      value ?? null,
      controller.signal,
    );
    if (!isCurrent()) return;
    if (res.values) values.value = res.values;
    logs.value = res.log ?? [];
    if (res.error) {
      if (!res.values) values.value = previous;
      errorPhase.value = "action";
      error.value = res.error;
      return;
    }
    if (res.refresh) await loadKinds(source);
    if (!isCurrent()) return;
    if (res.openLogin) {
      if (canLogin()) showLogin.value = true;
      else
        error.value =
          "该书源请求打开登录页。请到 管理 → 书源管理 登录此书源（需要 legado.login 权限）。";
    }
    if (res.searchKey) {
      await $router.push({
        path: "/search",
        query: {
          q: res.searchKey,
          ...(res.searchScope ? { scope: res.searchScope } : {}),
        },
      });
    }
  } catch (e) {
    if (isCurrent()) {
      values.value = previous;
      errorPhase.value = "action";
      error.value = errMsg(e);
    }
  } finally {
    if (isCurrent()) acting.value = false;
  }
}

function onTextEnter(event: KeyboardEvent, kind: ExploreKind) {
  event.preventDefault();
  if (!event.isComposing && event.keyCode !== 229) {
    void runAction(kind, values.value[kind.title]);
  }
}

function onSelectChange(kind: ExploreKind, value: string) {
  void runAction(kind, value);
}

/** toggle：在 chars 间循环取值，再执行 action。 */
function toggleKind(kind: ExploreKind) {
  const chars = kind.chars?.length ? kind.chars : ["false", "true"];
  const cur = valueOf(kind);
  const idx = chars.indexOf(cur);
  const next = chars[(idx + 1) % chars.length];
  void runAction(kind, next);
}

async function openBook(b: BookResult) {
  await openDetail($router, {
    sourceUrl: b.origin,
    bookUrl: b.bookUrl,
    name: b.name,
    author: b.author ?? "",
    coverUrl: b.coverUrl ?? "",
    intro: b.intro ?? "",
    kind: b.kind ?? "",
    lastChapter: b.lastChapter ?? "",
  });
}
</script>

<template>
  <div>
    <details
      class="source-picker"
      :open="pickerOpen"
      @toggle="pickerOpen = ($event.target as HTMLDetailsElement).open"
    >
      <summary>{{
        activeSource ? `当前书源：${activeSourceName}` : `选择发现书源 · ${sources.length} 个`
      }}</summary>
      <input
        v-model="sourceFilter"
        class="source-filter"
        aria-label="筛选发现书源"
        placeholder="筛选书源名称、分组或地址"
      />
      <div class="src-row" role="group" aria-label="发现书源">
        <button
          v-for="s in filteredSources"
          :key="s.sourceUrl"
          class="chip"
          :class="{ selected: s.sourceUrl === activeSource }"
          :aria-pressed="s.sourceUrl === activeSource"
          @click="selectSource(s.sourceUrl)"
        >
          {{ s.sourceName || s.sourceUrl }}
        </button>
        <span v-if="!sources.length && !loadingSources && !error" class="none-src">
          没有启用且配置了发现的书源，请到 管理 → 书源管理 导入。
        </span>
      </div>
      <p v-if="sourceFilter && !filteredSources.length" class="none-src">没有匹配的书源。</p>
    </details>
    <div v-if="loadingSources" class="center" role="status" aria-label="正在加载书源"
      ><MiuixProgressIndicator
    /></div>

    <div v-if="sources.length && !activeSource && !loadingKinds" class="center empty">
      点击上方的书源标签加载发现分类。
    </div>

    <!-- 控件矩阵：按 legado 的 flex 算法排行，每行 6 格 -->
    <div v-if="kinds.length" class="kind-grid">
      <div v-for="(row, ri) in kindRows" :key="ri" class="kind-row-flex">
        <template v-for="cell in row" :key="cell.item.title + ri">
          <!-- 分类按钮 -->
          <button
            v-if="cell.item.type === 'url'"
            class="ktile"
            :class="{ selected: cell.item.url === activeKindUrl }"
            :aria-pressed="cell.item.url === activeKindUrl"
            :style="{ flex: `${cell.span} 1 0` }"
            :disabled="!cell.item.url"
            @click="pickKind(cell.item.url ?? '')"
          >
            {{ cell.item.title }}
          </button>

          <!-- 动作按钮（⚙ / 搜索 …） -->
          <button
            v-else-if="cell.item.type === 'button'"
            class="ktile action"
            :style="{ flex: `${cell.span} 1 0` }"
            :disabled="acting"
            @click="runAction(cell.item)"
          >
            {{ cell.item.title }}
          </button>

          <!-- 文本输入：失焦 / 回车时提交值并执行 action -->
          <input
            v-else-if="cell.item.type === 'text'"
            v-model="values[cell.item.title]"
            class="kinput"
            :style="{ flex: `${cell.span} 1 0` }"
            :placeholder="cell.item.title"
            :aria-label="cell.item.title"
            :disabled="acting"
            @keydown.enter="onTextEnter($event, cell.item)"
            @change="runAction(cell.item, values[cell.item.title])"
          />

          <!-- 下拉选择：变化后执行 action -->
          <div
            v-else-if="cell.item.type === 'select'"
            class="ksel-wrap"
            :style="{ flex: `${cell.span} 1 0` }"
          >
            <div class="sel-outer">
              <select
                class="ksel"
                :value="valueOf(cell.item)"
                :aria-label="cell.item.title"
                :disabled="acting"
                @change="onSelectChange(cell.item, ($event.target as HTMLSelectElement).value)"
              >
                <option v-for="c in cell.item.chars ?? []" :key="c" :value="c">
                  {{ c }}
                </option>
              </select>
              <span class="caret" aria-hidden="true"></span>
            </div>
          </div>

          <!-- 开关：点击在 chars 间循环并执行 action -->
          <button
            v-else-if="cell.item.type === 'toggle'"
            class="ktile"
            :style="{ flex: `${cell.span} 1 0` }"
            :disabled="acting"
            @click="toggleKind(cell.item)"
          >
            {{ valueOf(cell.item) }}{{ cell.item.title }}
          </button>

          <!-- 未知类型：按普通分类按钮处理 -->
          <button
            v-else
            class="ktile"
            :style="{ flex: `${cell.span} 1 0` }"
            :disabled="!cell.item.url"
            @click="pickKind(cell.item.url ?? '')"
          >
            {{ cell.item.title }}
          </button>
        </template>
        <span
          v-if="rowSpan(row) < MAX_SPAN"
          class="kind-fill"
          :style="{ flex: `${MAX_SPAN - rowSpan(row)} 1 0` }"
        ></span>
      </div>
    </div>

    <div v-if="loadingKinds" class="center">
      <MiuixProgressIndicator />
    </div>
    <div v-if="error" class="err" role="alert">
      <SourceFailures :errors="[{ originName: activeSourceName || '加载书源', message: error }]" />
      <MiuixButton :disabled="loading || loadingKinds || acting || loadingSources" @click="retry">{{
        errorPhase === "action"
          ? "重试此操作"
          : errorPhase === "sources"
            ? "重新加载书源"
            : errorPhase === "kinds"
              ? "重试分类"
              : "重试内容"
      }}</MiuixButton>
    </div>

    <details v-if="logs.length" class="logbox">
      <summary>书源日志（{{ logs.length }}）</summary>
      <pre class="mono">{{ logs.join("\n") }}</pre>
    </details>

    <div v-if="books.length" class="cover-grid">
      <button
        v-for="(b, i) in books"
        :key="b.origin + b.bookUrl + i"
        type="button"
        class="ctile"
        @click="openBook(b)"
      >
        <span class="ctile-cover">
          <LoadingImage
            :src="b.coverUrl ? coverProxyUrl(b.coverUrl) : FALLBACK_COVER_SVG"
            @error="onCoverError($event, b.coverUrl)"
          />
        </span>
        <span class="ctile-name">{{ b.name }}</span>
        <span class="ctile-meta">{{ b.author || "佚名" }}</span>
      </button>
    </div>

    <div class="more-row" v-if="activeKindUrl && (books.length || loading)">
      <MiuixButton v-if="!done" :disabled="loading" @click="fetchBooks">
        {{ loading ? "加载中…" : "加载更多" }}
      </MiuixButton>
      <span v-else-if="books.length" class="none-src">没有更多了</span>
    </div>

    <div
      v-if="!loading && !loadingKinds && !error && activeKindUrl && !books.length"
      class="center empty"
    >
      这个分类暂时没有内容。
    </div>

    <div
      v-if="!loadingKinds && kinds.length && !urlKinds.length && !activeKindUrl"
      class="center empty"
    >
      该书源没有可浏览的分类，试试上面的控件。
    </div>

    <SourceLoginDialog
      v-model="showLogin"
      :source-url="activeSource"
      :source-name="activeSourceName"
    />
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
  padding: 12px 0;
  cursor: pointer;
  font-size: 13px;
  overflow-wrap: anywhere;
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
.chip,
.ktile,
.kinput,
.ksel {
  min-height: 44px;
  box-sizing: border-box;
}
.chip:focus-visible,
.ktile:focus-visible,
summary:focus-visible {
  outline: 2px solid var(--m-color-primary);
  outline-offset: 2px;
}
.src-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 14px;
  max-height: 180px;
  overflow-y: auto;
  padding: 4px;
  align-content: flex-start;
}
.page-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}
.none-src {
  color: var(--m-color-on-background-variant);
  font-size: 13px;
}
/* 控件矩阵：每行 6 格，span 经 flex-grow 分配宽度 */
.kind-grid {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-bottom: 14px;
}
.kind-row-flex {
  display: flex;
  gap: 6px;
  align-items: stretch;
}
.ktile {
  min-width: 0;
  border: 1px solid var(--m-color-outline);
  background: var(--m-color-surface-container);
  color: var(--m-color-on-surface);
  border-radius: 10px;
  padding: 7px 10px;
  font-size: 12px;
  cursor: pointer;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ktile.action {
  font-size: 13px;
}
.ktile.selected {
  background: var(--m-color-secondary-container);
  border-color: transparent;
  color: var(--m-color-on-secondary-container);
  font-weight: 600;
}
.ktile:disabled {
  opacity: 0.55;
  cursor: default;
}
.kind-fill {
  /* 行尾补白，对齐 legado 的 Spacer(6 - totalSpan) */
  pointer-events: none;
}
.kinput {
  min-width: 0;
  border: 1px solid var(--m-color-outline);
  background: transparent;
  color: var(--m-color-on-surface);
  border-radius: 10px;
  padding: 7px 10px;
  font: inherit;
  font-size: 13px;
}
.kinput:focus-visible {
  outline: none;
  border-color: var(--m-color-primary);
  box-shadow: 0 0 0 1px var(--m-color-primary);
}
.ksel-wrap {
  min-width: 0;
  display: flex;
}
.sel-outer {
  position: relative;
  display: inline-flex;
  align-items: center;
  width: 100%;
}
.ksel {
  appearance: none;
  -webkit-appearance: none;
  border: 1px solid var(--m-color-outline);
  border-radius: 10px;
  background: transparent;
  color: var(--m-color-on-surface);
  font: inherit;
  font-size: 12px;
  padding: 7px 26px 7px 10px;
  cursor: pointer;
  width: 100%;
}
.ksel:focus-visible {
  outline: none;
  border-color: var(--m-color-primary);
  box-shadow: 0 0 0 1px var(--m-color-primary);
}
.caret {
  position: absolute;
  right: 10px;
  width: 6px;
  height: 6px;
  border-right: 2px solid var(--m-color-on-surface-secondary);
  border-bottom: 2px solid var(--m-color-on-surface-secondary);
  transform: translateY(-2px) rotate(45deg);
  pointer-events: none;
}
.err {
  color: var(--m-color-error);
  font-size: 13px;
  margin: 6px 0 12px;
}
.logbox {
  margin: 6px 0 12px;
  font-size: 12px;
  color: var(--m-color-on-surface-secondary);
}
.logbox summary {
  cursor: pointer;
}
.mono {
  font-family: Consolas, monospace;
  font-size: 12px;
  background: var(--m-color-surface-container, rgba(127, 127, 127, 0.08));
  border-radius: 8px;
  padding: 8px 10px;
  margin: 6px 0 0;
  white-space: pre-wrap;
  word-break: break-all;
  max-height: 160px;
  overflow: auto;
}
.more-row {
  display: flex;
  justify-content: center;
  margin: 22px 0 6px;
}
</style>
