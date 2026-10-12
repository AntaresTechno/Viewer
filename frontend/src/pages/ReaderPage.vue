<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { api, errMsg, coverProxyUrl } from "@/api/client";
import type { Chapter } from "@/api/client";
import { openDetail } from "@/utils/reader";
import BookDetailHero from "@/components/BookDetailHero.vue";
import { useAuth as useAuthStore } from "@/stores/auth";
import ReaderIcon from "@/components/reader/ReaderIcon.vue";
import ReaderPanel from "@/components/reader/ReaderPanel.vue";
import { useReaderMotion } from "@/composables/useReaderMotion";
import {
  clamp,
  readStored,
  writeStored,
  readingTheme,
  READING_THEMES,
  readBookmarks,
  highlightText,
  isTyping,
  novelResume,
  type NovelPosition,
  type ReadingBookmark,
} from "@/utils/reading";

const route = useRoute();
const { instant: motionInstant, reveal: revealChapter, cancelReveal } = useReaderMotion();
const router = useRouter();
const auth = useAuthStore();
const prefix = `reader:${auth.user?.id ?? "local"}:novel`;
const prefs = readStored<Record<string, unknown>>(`${prefix}:settings`, {}) || {};
const theme = ref(readingTheme(prefs.theme)),
  fontFamily = ref(prefs.fontFamily === "serif" ? "serif" : "sans");
const lineHeight = ref(clamp(prefs.lineHeight, 1.4, 2.8, 1.95)),
  textWidth = ref(clamp(prefs.textWidth, 480, 1000, 760));
const paragraphGap = ref(clamp(prefs.paragraphGap, 0.3, 1.8, 0.9)),
  continuous = ref(prefs.continuous !== false);
const focused = ref(false),
  extraPanel = ref(""),
  chapterQuery = ref(""),
  chapterReverse = ref(false),
  searchQuery = ref("");
const displayedExtraPanel = ref("");
watch(
  extraPanel,
  (value) => {
    if (value) displayedExtraPanel.value = value;
  },
  { flush: "sync" },
);
const bookmarks = ref<ReadingBookmark[]>([]),
  syncState = ref("saved"),
  readingRatio = ref(0);
let generation = 0,
  disposed = false,
  restoring = false,
  lastScrollTop = 0,
  writes = Promise.resolve();
const originalTitle = document.title;
const positionKey = () => `${prefix}:${bookUrl}:position`;
const bookmarkKey = () => `${prefix}:${bookUrl}:bookmarks`;

const qId = route.query.id != null ? Number(route.query.id) : null;
/** 书籍缓存档案 id（详情页短链 /book/ref/:id 用）。 */
let refId: number | null = qId;
let bookUrl = (route.query.book as string) ?? "";
let origin = (route.query.origin as string) ?? "";
const bookName = ref((route.query.name as string) ?? "未命名");
const author = ref((route.query.author as string) ?? "");
const startIndex = route.query.index != null ? Number(route.query.index) : null;

/** 打开章节后自动预取的后续章节数（设置里可调，0 为关闭；上限 20） */
const PREFETCH_DEFAULT = 2;
const PREFETCH_MIN = 0;
const PREFETCH_MAX = 20;
const prefetchCount = ref(
  clampPrefetch(
    clamp(prefs.prefetch, 0, 20, clamp(localStorage.getItem("reader_prefetch"), 0, 20, 2)),
  ),
);

function clampPrefetch(n: number): number {
  if (!Number.isFinite(n)) return PREFETCH_DEFAULT;
  return Math.min(PREFETCH_MAX, Math.max(PREFETCH_MIN, Math.round(n)));
}

/* ------------------------------------------------------------- state */
/** 书籍本地缓存档案：打开阅读器全程零书源请求即可展示的基本信息。 */
const profile = ref({
  coverUrl: (route.query.cover as string) ?? "",
  intro: "",
  kind: "",
  lastChapter: "",
  tocUrl: "",
});

const chapters = ref<Chapter[]>([]);
/** 是否存在分卷标记；没有则目录顶部补一个「卷0」分隔。 */
const hasVols = computed(() => chapters.value.some((c) => !!c.isVolume));
/** 真章节总数（剔除卷分隔头）。 */
const realTotalNum = computed(() => chapters.value.filter((c) => !c.isVolume).length);
/** 章序号（跳过卷分隔头）：第 i 条里第几个真章节。 */
function realNum(i: number): number {
  let n = 0;
  for (let k = 0; k <= i; k++) if (!chapters.value[k]?.isVolume) n++;
  return n;
}
/** 从 i 起第一个真章节下标；其后无真章节返回 -1。 */
function nextReal(i: number): number {
  for (let k = i; k < chapters.value.length; k++) if (!chapters.value[k]?.isVolume) return k;
  return -1;
}
/** 从 i 起往前第一个真章节下标；之前无真章节返回 -1。 */
function prevReal(i: number): number {
  for (let k = i; k >= 0; k--) if (!chapters.value[k]?.isVolume) return k;
  return -1;
}
const current = ref(-1);
const paragraphs = ref<string[]>([]);
/** 书源 ruleContent.imageStyle（DEFAULT/FULL/TEXT/SINGLE）：插图画法提示。 */
const imageStyle = ref("");
const loadingToc = ref(true);
const loadingContent = ref(false);
const tocError = ref("");
const contentError = ref("");
/** 目录缓存未命中、已排队后台抓取（轮询中）。 */
const tocQueued = ref(false);
let tocPollTimer: number | null = null;

type Mode = "scroll" | "paged";
const mode = ref<Mode>(
  (prefs.mode ?? localStorage.getItem("reader_mode")) === "paged" ? "paged" : "scroll",
);
const fontSize = ref(
  clamp(prefs.fontSize, 13, 32, clamp(localStorage.getItem("reader_font"), 13, 32, 18)),
);

const showChapters = ref(false);
const showSettings = ref(false);
/** 书籍信息弹层：与书架详情页共用 BookDetailHero 组件（同一张详情视图） */
const showInfo = ref(false);

/* paging */
const pageIndex = ref(0);
const pageCount = ref(1);
const pagedViewport = ref<HTMLElement | null>(null);
const pagedContent = ref<HTMLElement | null>(null);
/** 滑动模式的滚动容器（页面本体不再滚动，footer 恒贴底） */
const bodyEl = ref<HTMLElement | null>(null);

let saveTimer: number | null = null;

document.title = `${bookName.value} · 阅读`;

function persistPrefs() {
  writeStored(`${prefix}:settings`, {
    mode: mode.value,
    fontSize: fontSize.value,
    prefetch: prefetchCount.value,
    theme: theme.value,
    fontFamily: fontFamily.value,
    lineHeight: lineHeight.value,
    textWidth: textWidth.value,
    paragraphGap: paragraphGap.value,
    continuous: continuous.value,
  });
}
watch([theme, fontFamily, lineHeight, textWidth, paragraphGap, continuous], () => {
  const ratio = getRatio();
  persistPrefs();
  void nextTick(() => restoreRatio(ratio));
});

/* --------------------------------------------------------- data load */
/** 短 id 入口：/reader?id=N；长参数入口会解析成短 id 并替换地址栏。 */
async function bootstrapBook() {
  if (qId != null && Number.isFinite(qId)) {
    const r = await api.bookRef(qId);
    bookUrl = r.bookUrl;
    origin = r.sourceUrl;
    bookName.value = r.name || "未命名";
    author.value = r.author ?? "";
    profile.value = {
      coverUrl: r.coverUrl ?? "",
      intro: r.intro ?? "",
      kind: r.kind ?? "",
      lastChapter: r.lastChapter ?? "",
      tocUrl: r.tocUrl ?? "",
    };
    return;
  }
  if (!bookUrl) {
    throw new Error("缺少书籍参数（?id= 或 ?book=&origin=）");
  }
  try {
    const r = await api.resolveBook({
      sourceUrl: origin,
      bookUrl,
      name: bookName.value,
      author: author.value,
      coverUrl: (route.query.cover as string) ?? "",
    });
    window.history.replaceState(window.history.state, "", `/reader?id=${r.id}`);
    refId = r.id;
    profile.value = {
      coverUrl: r.coverUrl ?? "",
      intro: r.intro ?? "",
      kind: r.kind ?? "",
      lastChapter: r.lastChapter ?? "",
      tocUrl: r.tocUrl ?? "",
    };
  } catch {
    /* 解析失败不阻塞阅读，保留长 URL */
  }
}

function stopTocPoll() {
  if (tocPollTimer !== null) {
    window.clearInterval(tocPollTimer);
    tocPollTimer = null;
  }
}

/**
 * 目录缓存优先：命中直接返回；未命中排队一次后台抓取并轮询，
 * 不再在打开阅读器的请求里现场抓整本目录。
 * @returns true=目录就绪；false=失败（tocError 已写）
 */
function loadChaptersCacheFirst(): Promise<boolean> {
  return new Promise((resolve) => {
    let queuedOnce = false;
    const finish = (ok: boolean) => {
      stopTocPoll();
      resolve(ok);
    };
    const attempt = async (): Promise<boolean> => {
      try {
        const r = await api.chaptersCached(origin, bookUrl, false);
        if (r.chapters.length) {
          chapters.value = r.chapters;
          tocQueued.value = false;
          return true;
        }
      } catch (e) {
        // 首次请求失败才算致命；轮询中的瞬时错误继续重试
        if (!queuedOnce) throw e;
        return false;
      }
      if (!queuedOnce) {
        queuedOnce = true;
        tocQueued.value = true;
        void api.chaptersRefresh(origin, bookUrl).catch(() => {});
        return false;
      }
      try {
        const st = await api.tocStatus(origin, bookUrl);
        if (st.status === "error") {
          tocError.value = `目录抓取失败：${st.error || "未知错误"}`;
          tocQueued.value = false;
          return false;
        }
      } catch {
        /* 状态查询失败不中断轮询 */
      }
      return false;
    };
    const step = () => {
      if (disposed) return finish(false);
      attempt()
        .then((done) => {
          if (disposed) return finish(false);
          if (done || tocError.value) return finish(done);
          if (tocPollTimer === null) tocPollTimer = window.setInterval(step, 2000);
        })
        .catch((e) => {
          tocError.value = errMsg(e);
          finish(false);
        });
    };
    step();
  });
}

/** 目录就绪后：定位起始章并打开。 */
async function startReading() {
  if (nextReal(0) < 0) {
    tocError.value = "目录中没有可读章节";
    return;
  }
  let idx = 0;
  let offset = 0,
    ratio: number | undefined;
  bookmarks.value = readBookmarks(bookmarkKey());
  const ssKey = `reader_start_${bookUrl}`;
  const ssStart = Number(sessionStorage.getItem(ssKey));
  if (startIndex != null && Number.isFinite(startIndex)) {
    idx = Math.min(Math.max(0, startIndex), chapters.value.length - 1);
    // The entry chapter is a one-time navigation intent; reload resumes its offset.
    if (qId != null) void router.replace({ query: { ...route.query, index: undefined } });
  } else if (Number.isFinite(ssStart) && sessionStorage.getItem(ssKey) !== null) {
    idx = Math.min(Math.max(0, ssStart), chapters.value.length - 1);
    sessionStorage.removeItem(ssKey); // 一次性使用
  } else {
    let cloud: Awaited<ReturnType<typeof api.progressGet>>["progress"] = null;
    try {
      const p = await api.progressGet(bookUrl);
      cloud = p.progress;
    } catch {
      /* 无进度则从头开始 */
    }
    const resume = novelResume(
      readStored<NovelPosition | null>(positionKey(), null),
      cloud,
      chapters.value.length,
    );
    idx = resume.chapter;
    offset = resume.offset;
    ratio = resume.ratio;
  }
  await openChapter(idx, offset, ratio);
}

onMounted(async () => {
  document.addEventListener("load", onImgLoadState, true);
  document.addEventListener("error", onImgLoadState, true);
  try {
    await bootstrapBook();
    if (disposed) return;
    document.title = `${bookName.value} · 阅读`;
    const ready = await loadChaptersCacheFirst();
    if (!ready || disposed) return;
    loadingToc.value = false;
    await nextTick();
    await startReading();
  } catch (e) {
    tocError.value = errMsg(e);
  } finally {
    loadingToc.value = false;
  }
});

onBeforeUnmount(() => {
  saveNow();
  disposed = true;
  generation++;
  document.title = originalTitle;
  document.removeEventListener("load", onImgLoadState, true);
  document.removeEventListener("error", onImgLoadState, true);
  stopTocPoll();
});

/** 正文插图统一走后端缓存代理：防盗链 + 磁盘缓存防失效。
 *  带上 origin（书源主键）：后端按 ruleContent.imageDecode 在原始字节
 *  阶段解码加密封面/插图，并取该书源 UA。 */
function proxyImages(paragraph: string): string {
  return paragraph.replace(/src="([^"]+)"/g, (_m, u: string) => {
    if (u.startsWith("data:")) return `src="${u}"`;
    const withSrc = origin
      ? `${coverProxyUrl(u)}&src=${encodeURIComponent(origin)}`
      : coverProxyUrl(u);
    return `src="${withSrc}"`;
  });
}

/* ---- 正文插图加载占位 ----
 * 插图由 v-html 注入，无法逐个绑事件；load/error 又不冒泡，
 * 在 document 上用捕获阶段统一接住，切 li-done / li-failed 状态类
 * （样式见 base.css 的 .img-para 段）。监听先于任何章节渲染挂上，
 * 缓存秒出的图也能收到 load，不会把占位留在屏上。 */
function onImgLoadState(e: Event): void {
  const t = e.target as Element | null;
  if (!(t instanceof HTMLImageElement)) return;
  if (!t.closest(".img-para")) return;
  t.classList.add(e.type === "error" ? "li-failed" : "li-done");
  if (mode.value === "paged")
    void nextTick(() => {
      recountPages();
      applyPageTransform();
    });
}

/** 拉取一章正文并切成段落数组（打开章节 / 无限加载共用）。 */
async function fetchParagraphs(idx: number): Promise<string[]> {
  const ch = chapters.value[idx];
  const r = await api.content(
    origin,
    ch.url,
    ch.baseUrl,
    ch.title ?? "",
    bookName.value,
    bookUrl,
    chapters.value[idx + 1]?.url ?? "",
    ch.isVolume,
  );
  if (!disposed && idx === current.value) imageStyle.value = (r.imageStyle ?? "").toUpperCase();
  return r.content
    .split(/\n+/)
    .map((p) => p.trim())
    .filter(Boolean);
}

/** 插图段落样式：书源 imageStyle 映射展示（MD3 Book.imgStyle*）。
 *  DEFAULT → 默认（块级居中、自适应宽度）；FULL → 最大宽度撑满；
 *  TEXT → 文内小图随行；SINGLE → 独占一屏。空值保持现有默认。 */
function imgParaClass(): string {
  switch (imageStyle.value) {
    case "FULL":
      return "para img-para img-style-full";
    case "TEXT":
      return "para img-para img-style-text";
    case "SINGLE":
      return "para img-para img-style-single";
    default:
      return "para img-para";
  }
}

async function openChapter(idx: number, restoreOffset = 0, ratio?: number) {
  if (chapters.value.some((c) => !!c.isVolume)) {
    const snapped = nextReal(idx);
    idx = snapped >= 0 ? snapped : prevReal(chapters.value.length - 1);
  }
  if (!chapters.value[idx] || disposed) return;
  saveNow();
  cancelReveal();
  const skipReveal = motionInstant.value;
  const request = ++generation;
  restoring = true;
  current.value = idx;
  pageIndex.value = 0;
  contentError.value = "";
  loadingContent.value = true;
  paragraphs.value = [];
  try {
    const content = await fetchParagraphs(idx);
    if (disposed || request !== generation) return;
    if (!content.length) throw new Error("本章没有解析到可读正文，请重试或更换书源");
    paragraphs.value = content;
    // 滑动模式：重置为单章窗口，之后由滚动触发的无限加载向外扩展
    sections.value = [
      {
        idx,
        title: chapters.value[idx]?.title ?? "",
        paragraphs: paragraphs.value,
      },
    ];
    loadingNext.value = false;
    loadingPrev.value = false;
    nextError.value = false;
    prevError.value = false;
    prefetchUpcoming(idx);
    loadingContent.value = false;
    await nextTick();
    if (disposed || request !== generation) return;
    revealChapter(bodyEl.value, skipReveal);
    if (mode.value === "scroll") {
      bodyEl.value?.scrollTo({ top: restoreOffset });
    } else {
      await measureViewport();
      if (disposed || request !== generation) return;
      recountPages();
      goToPage(Math.min(restoreOffset, pageCount.value - 1));
    }
    if (ratio !== undefined) await restoreRatio(ratio);
    if (disposed || request !== generation) return;
    readingRatio.value = getRatio();
    lastScrollTop = bodyEl.value?.scrollTop ?? 0;
    restoring = false;
    scheduleSave();
  } catch (e) {
    if (!disposed && request === generation) contentError.value = errMsg(e);
  } finally {
    if (!disposed && request === generation) {
      loadingContent.value = false;
      restoring = false;
    }
  }
}

/**
 * 预取当前章之后的 N 章（后端缓存，N 可在设置里调，默认 2），失败静默。
 * 列表带 N+1 章，最后一条标记为「指针章」：
 * 正文接口的缓存键包含下一章地址，需要这条指针给第 N 章提供正确的 next，
 * 否则第 N 章的预取键与真实读取不一致。指针章本身不拉取（键永远对不上）。
 */
function prefetchUpcoming(idx: number) {
  const n = prefetchCount.value;
  if (n <= 0) return;
  const picked = chapters.value.slice(idx + 1, idx + 1 + n + 1);
  const upcoming = picked.map((c, i) => ({
    url: c.url,
    title: c.title ?? "",
    base: c.baseUrl,
    isVolume: c.isVolume,
    pointer: i === picked.length - 1,
  }));
  if (upcoming.length) {
    void api.prefetchContent(origin, upcoming).catch(() => {});
  }
}

/* ------------------------------------------------ 滑动模式无限加载 */
interface Section {
  idx: number;
  title: string;
  paragraphs: string[];
}
/** 已拼接进滚动正文的连续章节窗口（idx 连续）。 */
const sections = ref<Section[]>([]);
const loadingNext = ref(false);
const loadingPrev = ref(false);
const nextError = ref(false);
const prevError = ref(false);

/** 追加下一章到窗口末尾（滚动近底部时触发）。 */
async function loadNextSection(): Promise<void> {
  if (mode.value !== "scroll" || loadingContent.value || loadingNext.value) return;
  const last = sections.value[sections.value.length - 1];
  if (!last) return;
  const nidx = nextReal(last.idx + 1);
  if (nidx < 0) return;
  loadingNext.value = true;
  const request = generation;
  nextError.value = false;
  try {
    const ps = await fetchParagraphs(nidx);
    if (disposed || request !== generation) return;
    sections.value.push({ idx: nidx, title: chapters.value[nidx]?.title ?? "", paragraphs: ps });
    prefetchUpcoming(nidx);
  } catch {
    if (request === generation) nextError.value = true;
  } finally {
    if (request === generation) loadingNext.value = false;
  }
}

/** 前插上一章到窗口开头，并把滚动位置补偿到原内容顶部（视口不跳动）。 */
async function loadPrevSection(): Promise<void> {
  if (mode.value !== "scroll" || loadingContent.value || loadingPrev.value) return;
  const first = sections.value[0];
  if (!first) return;
  const pidx = prevReal(first.idx - 1);
  if (pidx < 0) return;
  loadingPrev.value = true;
  const request = generation;
  prevError.value = false;
  const el = bodyEl.value;
  const beforeH = el?.scrollHeight ?? 0;
  const beforeTop = el?.scrollTop ?? 0;
  try {
    const ps = await fetchParagraphs(pidx);
    if (disposed || request !== generation) return;
    sections.value.unshift({ idx: pidx, title: chapters.value[pidx]?.title ?? "", paragraphs: ps });
    await nextTick();
    if (disposed || request !== generation) return;
    if (el) el.scrollTop = el.scrollHeight - beforeH + beforeTop;
  } catch {
    if (request === generation) prevError.value = true;
  } finally {
    if (request === generation) loadingPrev.value = false;
  }
}

let sectionRaf = 0;

/** 视口上部 ~40% 落在哪个章节块内，哪章就是「当前章」（驱动进度保存与指示器）。 */
function updateActiveSection() {
  const el = bodyEl.value;
  if (!el || !sections.value.length) return;
  const marker = el.getBoundingClientRect().top + Math.min(el.clientHeight * 0.4, 280);
  let act = sections.value[0].idx;
  el.querySelectorAll<HTMLElement>("[data-sec]").forEach((n) => {
    const v = Number(n.dataset.sec);
    if (n.getBoundingClientRect().top <= marker && !Number.isNaN(v)) act = v;
  });
  if (act !== current.value && chapters.value[act]) {
    current.value = act;
    // 保持 paragraphs 与当前章一致：切到翻页模式 / 进度保存都依赖它
    const sec = sections.value.find((s) => s.idx === act);
    if (sec) paragraphs.value = sec.paragraphs;
    scheduleSave();
    prefetchUpcoming(act);
  }
}

/** 近底部自动追加下一章；近顶部且还有上一章时自动前插。 */
function maybeLoadSections(upward = false) {
  const el = bodyEl.value;
  if (!el || mode.value !== "scroll" || loadingContent.value || !continuous.value || restoring)
    return;
  if (el.scrollTop + el.clientHeight >= el.scrollHeight - 600) void loadNextSection();
  if (upward && el.scrollTop <= 160 && sections.value.length && sections.value[0].idx > 0)
    void loadPrevSection();
}

async function nextChapter() {
  if (current.value < chapters.value.length - 1) {
    await openChapter(current.value + 1);
  }
}

async function prevChapter() {
  const prev = prevReal(current.value - 1);
  if (prev >= 0) await openChapter(prev);
}

/* -------------------------------------------------------- pagination */
const GAP = 48; // 与 .paged-content column-gap 保持一致
const vpWidth = ref(0);

/** 测量可视宽度并写入 column-width（CSS 该属性不接受百分比，必须用 px）。 */
async function measureViewport() {
  const vp = pagedViewport.value;
  if (!vp) return;
  const w = Math.max(200, vp.clientWidth);
  if (w !== vpWidth.value) {
    vpWidth.value = w;
    // 等样式生效后再让调用方重算页数
    await nextTick();
  }
}

function recountPages() {
  const vp = pagedViewport.value;
  const ct = pagedContent.value;
  if (!vp || !ct || mode.value !== "paged") return;
  const w = vpWidth.value || vp.clientWidth;
  const total = ct.scrollWidth + GAP;
  pageCount.value = Math.max(1, Math.round(total / (w + GAP)));
  if (pageIndex.value > pageCount.value - 1) {
    pageIndex.value = pageCount.value - 1;
    applyPageTransform();
  }
}

function applyPageTransform() {
  const vp = pagedViewport.value;
  const ct = pagedContent.value;
  if (!vp || !ct) return;
  const w = vpWidth.value || vp.clientWidth;
  ct.style.transform = `translateX(-${pageIndex.value * (w + GAP)}px)`;
}

function goToPage(i: number) {
  pageIndex.value = Math.min(Math.max(0, i), pageCount.value - 1);
  applyPageTransform();
  scheduleSave();
}

function nextPage() {
  if (mode.value !== "paged") return;
  if (pageIndex.value >= pageCount.value - 1) {
    void nextChapter();
  } else {
    goToPage(pageIndex.value + 1);
  }
}

function prevPage() {
  if (mode.value !== "paged") return;
  if (pageIndex.value <= 0) {
    if (prevReal(current.value - 1) < 0) return;
    const request = generation + 1;
    void prevChapter().then(() => {
      if (disposed || request !== generation || contentError.value) return;
      // 跳到上一章末页
      nextTick(() => {
        if (disposed || request !== generation) return;
        recountPages();
        goToPage(pageCount.value - 1);
      });
    });
  } else {
    goToPage(pageIndex.value - 1);
  }
}

/* ------------------------------------------------------ progress save */
function scheduleSave() {
  if (disposed || restoring || loadingContent.value || contentError.value) return;
  readingRatio.value = getRatio();
  if (saveTimer !== null) window.clearTimeout(saveTimer);
  const snapshot = capturePosition();
  if (snapshot) writeStored(positionKey(), snapshot);
  saveTimer = window.setTimeout(saveNow, 700);
}
function sectionMetrics() {
  const el = bodyEl.value,
    sec = el?.querySelector<HTMLElement>(`[data-sec="${current.value}"]`);
  return {
    offset: el && sec ? Math.max(0, el.scrollTop - sec.offsetTop) : (el?.scrollTop ?? 0),
    height: sec?.offsetHeight ?? el?.scrollHeight ?? 0,
    viewport: el?.clientHeight ?? 0,
    top: sec?.offsetTop ?? 0,
  };
}
function getRatio() {
  const m = sectionMetrics();
  return mode.value === "paged"
    ? pageIndex.value / Math.max(1, pageCount.value - 1)
    : clamp(m.offset / Math.max(1, m.height - m.viewport), 0, 1, 0);
}
function capturePosition() {
  if (
    !bookUrl ||
    current.value < 0 ||
    !paragraphs.value.length ||
    loadingContent.value ||
    restoring ||
    contentError.value
  )
    return null;
  return {
    chapter: current.value,
    title: chapterTitle.value,
    offset: mode.value === "paged" ? pageIndex.value : Math.round(sectionMetrics().offset),
    ratio: getRatio(),
    mode: mode.value,
    updatedAt: new Date().toISOString(),
  };
}
function saveNow() {
  if (saveTimer !== null) window.clearTimeout(saveTimer);
  const p = capturePosition();
  if (!p) return;
  writeStored(positionKey(), p);
  const url = bookUrl;
  syncState.value = "saving";
  writes = writes.then(async () => {
    try {
      await api.saveProgress(url, p.chapter, p.title, p.offset, { mode: p.mode, ratio: p.ratio });
      if (!disposed) syncState.value = "saved";
    } catch {
      if (!disposed) syncState.value = "local";
    }
  });
}
async function restoreRatio(ratio: number) {
  const request = generation;
  await nextTick();
  if (disposed || request !== generation) return;
  if (mode.value === "paged") {
    await measureViewport();
    if (disposed || request !== generation) return;
    recountPages();
    goToPage(Math.round(clamp(ratio, 0, 1, 0) * Math.max(0, pageCount.value - 1)));
  } else {
    const m = sectionMetrics();
    if (bodyEl.value) bodyEl.value.scrollTop = m.top + ratio * Math.max(0, m.height - m.viewport);
  }
  lastScrollTop = bodyEl.value?.scrollTop ?? 0;
  readingRatio.value = clamp(ratio, 0, 1, 0);
}

function onScroll() {
  if (mode.value !== "scroll" || restoring || loadingContent.value) return;
  scheduleSave();
  if (sectionRaf) return; // 已有帧排队
  sectionRaf = requestAnimationFrame(() => {
    sectionRaf = 0;
    const top = bodyEl.value?.scrollTop ?? 0;
    const upward = top < lastScrollTop;
    lastScrollTop = top;
    updateActiveSection();
    scheduleSave();
    maybeLoadSections(upward);
  });
}

/* --------------------------------------------- 阅读时长心跳（首页插件） */
/** 心跳间隔（秒）：页面可见且在阅读器内时，每 30s 上报一次在读时长 */
const BEAT_SECONDS = 30;
let beatTimer: number | null = null;
let lastBeatAt = 0;

function beatTick() {
  if (!auth.can("home.stats.write")) return;
  // 书籍参数是异步解析的：bookUrl 就绪后才真正上报
  if (!bookUrl) return;
  if (document.visibilityState !== "visible") return;
  lastBeatAt = Date.now();
  void api.homeHeartbeat(bookUrl, origin, BEAT_SECONDS).catch(() => {});
}

function startHeartbeat() {
  stopHeartbeat();
  lastBeatAt = Date.now();
  beatTimer = window.setInterval(beatTick, BEAT_SECONDS * 1000);
}

function stopHeartbeat() {
  if (beatTimer !== null) {
    window.clearInterval(beatTimer);
    beatTimer = null;
  }
  // 离开阅读器时把不足一个周期的剩余时长也上报掉（>10s 才值得发请求）
  if (auth.can("home.stats.write") && bookUrl && document.visibilityState === "visible") {
    const rest = Math.floor((Date.now() - lastBeatAt) / 1000);
    if (rest >= 10) {
      void api.homeHeartbeat(bookUrl, origin, rest).catch(() => {});
    }
  }
}

onMounted(() => {
  bodyEl.value?.addEventListener("scroll", onScroll, { passive: true });
  window.addEventListener("resize", onResize);
  window.addEventListener("keydown", onKeydown);
  window.addEventListener("pagehide", saveNow);
  document.addEventListener("visibilitychange", onVisibility);
  startHeartbeat();
});
onBeforeUnmount(() => {
  bodyEl.value?.removeEventListener("scroll", onScroll);
  window.removeEventListener("resize", onResize);
  window.removeEventListener("keydown", onKeydown);
  window.removeEventListener("pagehide", saveNow);
  document.removeEventListener("visibilitychange", onVisibility);
  if (saveTimer !== null) window.clearTimeout(saveTimer);
  if (sectionRaf) cancelAnimationFrame(sectionRaf);
  stopHeartbeat();
});

async function onResize() {
  await restoreRatio(readingRatio.value);
}
function onVisibility() {
  if (document.hidden) saveNow();
}

/* ------------------------------------------------------------- input */
function onTapRegion(e: MouseEvent) {
  if (mode.value !== "paged" || isTyping(e.target) || window.getSelection()?.toString()) return;
  const x = e.clientX;
  const w = window.innerWidth;
  if (x < w * 0.3) prevPage();
  else if (x > w * 0.7) nextPage();
}

function onTouchStart(e: TouchEvent) {
  if (mode.value !== "paged") return;
  touchX = e.touches[0].clientX;
  touchY = e.touches[0].clientY;
}

let touchX = 0;
let touchY = 0;

function onTouchEnd(e: TouchEvent) {
  if (mode.value !== "paged") return;
  const dx = e.changedTouches[0].clientX - touchX;
  const dy = e.changedTouches[0].clientY - touchY;
  if (Math.abs(dx) > 40 && Math.abs(dx) > Math.abs(dy)) {
    if (dx < 0) nextPage();
    else prevPage();
  }
}

function onKeydown(e: KeyboardEvent) {
  if (e.key === "Escape") {
    showChapters.value = showSettings.value = showInfo.value = false;
    extraPanel.value = "";
    focused.value = false;
    return;
  }
  if (
    isTyping(e.target) ||
    showChapters.value ||
    showSettings.value ||
    showInfo.value ||
    extraPanel.value ||
    loadingContent.value ||
    loadingToc.value ||
    e.ctrlKey ||
    e.metaKey ||
    e.altKey
  )
    return;
  if (["ArrowRight", "PageDown", "ArrowLeft", "PageUp", " "].includes(e.key)) {
    e.preventDefault();
    const forward = ["ArrowRight", "PageDown", " "].includes(e.key);
    if (mode.value === "paged") forward ? nextPage() : prevPage();
    else bodyEl.value?.scrollBy({ top: (forward ? 1 : -1) * bodyEl.value.clientHeight * 0.85 });
  } else if (e.key.toLowerCase() === "h") focused.value = !focused.value;
  else if (e.key.toLowerCase() === "b") addBookmark();
  else if (e.key.toLowerCase() === "c") showChapters.value = true;
  else if (e.key.toLowerCase() === "f") void fullscreen();
}

/** 纯文本段落去掉可能残留的标签与 &nbsp;。 */
function strip(p: string): string {
  return p.replace(/&nbsp;/g, " ").replace(/<[^>]+>/g, "");
}

async function switchMode(m: Mode) {
  if (m === mode.value) return;
  const ratio = getRatio();
  restoring = true;
  mode.value = m;
  persistPrefs();
  sections.value = [
    { idx: current.value, title: chapterTitle.value, paragraphs: paragraphs.value },
  ];
  await restoreRatio(ratio);
  restoring = false;
  scheduleSave();
}
function changeFont(delta: number) {
  const ratio = getRatio();
  fontSize.value = clamp(fontSize.value + delta, 13, 32, 18);
  persistPrefs();
  void restoreRatio(ratio);
}

function changePrefetch(delta: number) {
  prefetchCount.value = clampPrefetch(prefetchCount.value + delta);
  persistPrefs();
  // 调大后立刻按当前章重新预取一轮
  if (delta > 0 && current.value >= 0) prefetchUpcoming(current.value);
}

function goDetail() {
  if (refId != null) {
    // 详情页短链：直接读 book_refs 缓存档案，避免拼超长 query
    void router.push(`/book/ref/${refId}`);
    return;
  }
  void openDetail(router, {
    sourceUrl: origin,
    bookUrl,
    name: bookName.value,
    author: author.value,
    coverUrl: profile.value.coverUrl,
    intro: profile.value.intro,
    kind: profile.value.kind,
    lastChapter: profile.value.lastChapter,
    tocUrl: profile.value.tocUrl,
  });
}

function goBack() {
  if (window.history.length > 1) router.back();
  else goDetail();
}

const chapterTitle = computed(() => chapters.value[current.value]?.title ?? "");

const chapterList = computed(() => {
  const list = chapters.value
    .map((chapter, index) => ({ chapter, index }))
    .filter((v) => v.chapter.title?.includes(chapterQuery.value.trim()));
  return chapterReverse.value ? list.reverse() : list;
});
const searchResults = computed(() => {
  const query = searchQuery.value.trim();
  if (!query) return [];
  return paragraphs.value
    .map((p, index) => ({ text: strip(p), index }))
    .filter((p) => !paragraphs.value[p.index].startsWith("<img") && p.text.includes(query));
});
const readingMinutes = computed(() =>
  Math.max(1, Math.ceil(paragraphs.value.reduce((n, p) => n + strip(p).length, 0) / 400)),
);
const textStyle = computed(() => ({
  fontSize: fontSize.value + "px",
  fontFamily:
    fontFamily.value === "serif"
      ? '"Noto Serif SC", "Songti SC", SimSun, serif'
      : 'system-ui, "PingFang SC", "Microsoft YaHei", sans-serif',
  "--reader-line": lineHeight.value,
  "--reader-gap": paragraphGap.value + "em",
}));
async function fullscreen() {
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await document.documentElement.requestFullscreen();
  } catch {
    focused.value = true;
  }
}
function addBookmark() {
  if (loadingContent.value || current.value < 0 || !paragraphs.value.length) return;
  bookmarks.value.unshift({
    id: crypto.randomUUID(),
    chapter: current.value,
    unitKey: chapters.value[current.value]?.url,
    title: chapterTitle.value,
    ratio: getRatio(),
    createdAt: new Date().toISOString(),
  });
  bookmarks.value = bookmarks.value.slice(0, 200);
  writeStored(bookmarkKey(), bookmarks.value);
}
function deleteBookmark(id: string) {
  bookmarks.value = bookmarks.value.filter((b) => b.id !== id);
  writeStored(bookmarkKey(), bookmarks.value);
}
async function gotoBookmark(b: ReadingBookmark) {
  const index = b.unitKey ? chapters.value.findIndex((c) => c.url === b.unitKey) : b.chapter;
  if (index < 0) return;
  extraPanel.value = "";
  await openChapter(index, 0, b.ratio);
}
async function gotoResult(index: number) {
  extraPanel.value = "";
  await nextTick();
  const target =
    mode.value === "scroll"
      ? bodyEl.value?.querySelector<HTMLElement>(
          `[data-sec="${current.value}"] [data-para="${index}"]`,
        )
      : pagedContent.value?.querySelector<HTMLElement>(`[data-para="${index}"]`);
  if (!target) return;
  if (mode.value === "scroll" && bodyEl.value)
    bodyEl.value.scrollTop +=
      target.getBoundingClientRect().top - bodyEl.value.getBoundingClientRect().top - 32;
  else if (pagedViewport.value) {
    const x =
      target.getBoundingClientRect().left -
      pagedViewport.value.getBoundingClientRect().left +
      pageIndex.value * (vpWidth.value + GAP);
    goToPage(Math.round(x / (vpWidth.value + GAP)));
  }
  scheduleSave();
}
function showCurrentChapter() {
  chapterQuery.value = "";
  void nextTick(() =>
    document
      .querySelector('.reader-panel [aria-current="true"]')
      ?.scrollIntoView({ block: "center" }),
  );
}
watch(focused, () => {
  const ratio = getRatio();
  void restoreRatio(ratio);
});
</script>

<template>
  <div
    class="reading-surface reader-page"
    :data-theme="theme"
    :data-reader-motion="motionInstant ? 'instant' : undefined"
    :class="{ focused }"
    :style="{ '--reader-width': textWidth + 'px' }"
  >
    <Transition name="reader-top" :css="!motionInstant">
      <header
        v-show="!focused"
        :inert="focused"
        :aria-hidden="focused || undefined"
        class="reader-bar"
      >
        <button class="reading-icon" aria-label="返回" title="返回" @click="goBack"
          ><ReaderIcon name="back"
        /></button>
        <div class="reader-heading"
          ><strong>{{ bookName }}</strong
          ><span>{{ chapterTitle || author }}</span></div
        >
        <button
          class="reading-icon desktop-control"
          aria-label="书籍信息"
          title="书籍信息"
          @click="showInfo = true"
          ><ReaderIcon name="info"
        /></button>
        <button
          class="reading-icon"
          aria-label="章节目录"
          title="章节目录 (C)"
          @click="showChapters = true"
          ><ReaderIcon name="menu"
        /></button>
        <button
          class="reading-icon"
          aria-label="本章搜索"
          title="本章搜索"
          @click="extraPanel = 'search'"
          ><ReaderIcon name="search"
        /></button>
        <button
          class="reading-icon"
          aria-label="添加书签"
          title="添加书签 (B)"
          :disabled="loadingContent || !paragraphs.length"
          @click="addBookmark"
          ><ReaderIcon name="bookmark"
        /></button>
        <button
          class="reading-icon"
          aria-label="阅读设置"
          title="阅读设置"
          @click="showSettings = true"
          ><ReaderIcon name="settings"
        /></button>
        <button
          class="reading-icon desktop-control"
          aria-label="全屏"
          title="全屏 (F)"
          @click="fullscreen"
          ><ReaderIcon name="full"
        /></button>
        <button
          class="reading-icon"
          aria-label="专注阅读"
          title="专注阅读 (H)"
          @click="focused = true"
          ><ReaderIcon name="focus"
        /></button>
      </header>
    </Transition>
    <main
      ref="bodyEl"
      class="body"
      :class="{ 'body-paged': mode === 'paged' }"
      @click="onTapRegion"
      @touchstart.passive="onTouchStart"
      @touchend.passive="onTouchEnd"
    >
      <div v-if="loadingToc" class="reader-state" role="status"
        ><span class="reader-spinner" /><p>{{
          tocQueued ? "正在获取章节目录…" : "正在准备阅读…"
        }}</p></div
      >
      <div v-else-if="tocError" class="reader-state" role="alert"
        ><p>{{ tocError }}</p
        ><button class="reading-button" @click="goDetail">返回详情</button></div
      >
      <div v-else-if="loadingContent" class="reader-state" role="status"
        ><span class="reader-spinner" /><p>正在加载正文…</p></div
      >
      <div v-else-if="contentError" class="reader-state" role="alert"
        ><p>{{ contentError }}</p
        ><button class="reading-button" @click.stop="openChapter(current)">重试本章</button></div
      >
      <article v-else-if="mode === 'scroll'" class="content scroll-mode" :style="textStyle">
        <div v-if="sections.length && prevReal(sections[0].idx - 1) >= 0" class="chapter-boundary"
          ><button class="reading-button" :disabled="loadingPrev" @click="loadPrevSection">{{
            loadingPrev ? "正在加载…" : prevError ? "上一章加载失败，重试" : "加载上一章"
          }}</button></div
        >
        <section v-for="s in sections" :key="s.idx" class="sec-block" :data-sec="s.idx">
          <div class="chapter-kicker">{{ bookName }} · 第 {{ realNum(s.idx) }} 章</div
          ><h1 class="sec-heading">{{ s.title }}</h1>
          <template v-for="(p, index) in s.paragraphs" :key="index">
            <p
              v-if="p.startsWith('<img')"
              :class="imgParaClass()"
              :data-para="index"
              v-html="proxyImages(p)"
            />
            <p v-else class="para" :data-para="index"
              ><template
                v-for="(part, k) in highlightText(
                  strip(p),
                  s.idx === current ? searchQuery.trim() : '',
                )"
                :key="k"
                ><mark v-if="part.match">{{ part.text }}</mark
                ><template v-else>{{ part.text }}</template></template
              ></p
            >
          </template>
        </section>
        <div class="chapter-boundary"
          ><span v-if="loadingNext">正在加载下一章…</span
          ><button v-else-if="nextError" class="reading-button" @click="loadNextSection"
            >下一章加载失败，重试</button
          ><span v-else-if="!sections.length || nextReal(sections[sections.length - 1].idx + 1) < 0"
            >已到最后一章</span
          ><span v-else-if="continuous">继续下滑，阅读下一章</span
          ><button v-else class="reading-button primary" @click="nextChapter"
            >阅读下一章<ReaderIcon name="right" /></button
        ></div>
      </article>
      <div v-else ref="pagedViewport" class="paged-viewport">
        <article
          ref="pagedContent"
          class="paged-content"
          :style="{ ...textStyle, columnWidth: (vpWidth || 400) + 'px' }"
        >
          <div class="chapter-kicker">{{ bookName }} · 第 {{ realNum(current) }} 章</div
          ><h1 class="sec-heading">{{ chapterTitle }}</h1>
          <template v-for="(p, index) in paragraphs" :key="index">
            <p
              v-if="p.startsWith('<img')"
              :class="imgParaClass()"
              :data-para="index"
              v-html="proxyImages(p)"
            />
            <p v-else class="para" :data-para="index"
              ><template v-for="(part, k) in highlightText(strip(p), searchQuery.trim())" :key="k"
                ><mark v-if="part.match">{{ part.text }}</mark
                ><template v-else>{{ part.text }}</template></template
              ></p
            >
          </template>
          <p class="paged-end">本章完</p>
        </article>
      </div>
    </main>
    <Transition name="reader-toggle" :css="!motionInstant"
      ><button
        v-show="focused"
        class="reading-icon show-controls"
        aria-label="显示阅读工具"
        title="显示阅读工具 (H)"
        @click="focused = false"
        ><ReaderIcon name="menu" /></button
    ></Transition>
    <Transition name="reader-bottom" :css="!motionInstant">
      <footer
        v-show="!focused"
        :inert="focused"
        :aria-hidden="focused || undefined"
        class="reader-footer"
      >
        <button
          class="reading-icon"
          aria-label="上一章"
          title="上一章"
          :disabled="loadingContent || prevReal(current - 1) < 0"
          @click="prevChapter"
          ><ReaderIcon name="left"
        /></button>
        <button
          v-if="mode === 'paged'"
          class="reading-icon"
          aria-label="上一页"
          :disabled="loadingContent || (pageIndex === 0 && prevReal(current - 1) < 0)"
          @click="prevPage"
          ><ReaderIcon name="left"
        /></button>
        <div class="reader-progress"
          ><div
            ><span>{{
              mode === "paged"
                ? `${pageIndex + 1} / ${pageCount} 页`
                : `${realNum(Math.max(0, current))} / ${realTotalNum} 章`
            }}</span
            ><button @click="extraPanel = 'bookmarks'">书签 {{ bookmarks.length || "" }}</button
            ><span class="progress-meta">{{
              syncState === "local"
                ? "进度已保存在本机"
                : syncState === "saving"
                  ? "保存中"
                  : `本章约 ${readingMinutes} 分钟`
            }}</span></div
          ><input
            class="reading-range"
            type="range"
            min="0"
            max="100"
            :value="Math.round(readingRatio * 100)"
            aria-label="本章阅读进度"
            :disabled="loadingContent || loadingToc || !paragraphs.length"
            @input="
              restoreRatio(Number(($event.target as HTMLInputElement).value) / 100).then(
                scheduleSave,
              )
            "
        /></div>
        <button
          v-if="mode === 'paged'"
          class="reading-icon"
          aria-label="下一页"
          :disabled="loadingContent || (pageIndex >= pageCount - 1 && nextReal(current + 1) < 0)"
          @click="nextPage"
          ><ReaderIcon name="right"
        /></button>
        <button
          class="reading-icon"
          aria-label="下一章"
          title="下一章"
          :disabled="loadingContent || nextReal(current + 1) < 0"
          @click="nextChapter"
          ><ReaderIcon name="right"
        /></button>
      </footer>
    </Transition>
    <ReaderPanel
      :open="showSettings"
      :instant="motionInstant"
      title="阅读设置"
      subtitle="找到舒服的阅读节奏"
      :theme="theme"
      @close="showSettings = false"
    >
      <div class="reading-setting"
        ><label>阅读方式</label
        ><div class="reading-segments"
          ><button :aria-pressed="mode === 'scroll'" @click="switchMode('scroll')">上下滚动</button
          ><button :aria-pressed="mode === 'paged'" @click="switchMode('paged')"
            >左右翻页</button
          ></div
        ></div
      >
      <div class="reading-setting"
        ><label>阅读主题</label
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
        ><label>字体</label
        ><div class="reading-segments"
          ><button :aria-pressed="fontFamily === 'sans'" @click="fontFamily = 'sans'"
            >现代黑体</button
          ><button :aria-pressed="fontFamily === 'serif'" @click="fontFamily = 'serif'"
            >经典宋体</button
          ></div
        ></div
      >
      <div class="reading-setting"
        ><label
          >字号<output>{{ fontSize }} px</output></label
        ><div class="reading-row"
          ><button class="reading-button" :disabled="fontSize <= 13" @click="changeFont(-1)"
            >A−</button
          ><input
            class="reading-range"
            type="range"
            min="13"
            max="32"
            :value="fontSize"
            aria-label="字号"
            @input="changeFont(Number(($event.target as HTMLInputElement).value) - fontSize)"
          /><button class="reading-button" :disabled="fontSize >= 32" @click="changeFont(1)"
            >A+</button
          ></div
        ></div
      >
      <div class="reading-setting"
        ><label
          >行距<output>{{ lineHeight.toFixed(2) }}</output></label
        ><input
          v-model.number="lineHeight"
          class="reading-range"
          type="range"
          min="1.4"
          max="2.8"
          step=".05"
          aria-label="行距"
      /></div>
      <div class="reading-setting"
        ><label
          >段落间距<output>{{ paragraphGap.toFixed(1) }}</output></label
        ><input
          v-model.number="paragraphGap"
          class="reading-range"
          type="range"
          min=".3"
          max="1.8"
          step=".1"
          aria-label="段落间距"
      /></div>
      <div class="reading-setting"
        ><label
          >正文宽度<output>{{ textWidth }} px</output></label
        ><input
          v-model.number="textWidth"
          class="reading-range"
          type="range"
          min="480"
          max="1000"
          step="40"
          aria-label="正文宽度"
      /></div>
      <div class="reading-setting"
        ><label class="reading-row"
          >滚动时连续阅读<input v-model="continuous" type="checkbox" /></label
      ></div>
      <div class="reading-setting"
        ><label
          >预加载章节<output>{{
            prefetchCount === 0 ? "关闭" : `${prefetchCount} 章`
          }}</output></label
        ><div class="reading-row"
          ><button
            class="reading-button"
            :disabled="prefetchCount === 0"
            @click="changePrefetch(-1)"
            >−</button
          ><span class="reading-hint">提前缓存后续正文</span
          ><button
            class="reading-button"
            :disabled="prefetchCount === 20"
            @click="changePrefetch(1)"
            >+</button
          ></div
        ></div
      >
      <p class="reading-hint"
        >方向键与 PageUp / PageDown 阅读 · C 目录 · B 书签 · H 专注 · F
        全屏。翻页模式支持轻触左右两侧或左右滑动。</p
      >
    </ReaderPanel>
    <ReaderPanel
      :open="!showSettings && showChapters"
      :instant="motionInstant"
      title="章节目录"
      :subtitle="`${bookName} · ${realTotalNum} 章`"
      :theme="theme"
      @close="showChapters = false"
    >
      <input
        v-model="chapterQuery"
        class="reading-input"
        placeholder="搜索章节标题"
        aria-label="搜索章节标题"
      /><div class="reading-row"
        ><button class="reading-button" @click="showCurrentChapter">当前章节</button
        ><button class="reading-button" @click="chapterReverse = !chapterReverse">{{
          chapterReverse ? "倒序" : "正序"
        }}</button></div
      >
      <ul class="reading-list"
        ><li v-for="{ chapter, index } in chapterList" :key="chapter.url + index"
          ><div v-if="chapter.isVolume" class="volume-heading">{{ chapter.title }}</div
          ><button
            v-else
            :aria-current="index === current"
            @click="
              showChapters = false;
              openChapter(index);
            "
            ><span class="reading-number">{{ realNum(index) }}</span
            >{{ chapter.title }}</button
          ></li
        ></ul
      ><p v-if="!chapterList.length" class="reading-empty">没有匹配的章节</p>
    </ReaderPanel>
    <ReaderPanel
      :open="!showSettings && !showChapters && !!extraPanel"
      :instant="motionInstant"
      :title="displayedExtraPanel === 'search' ? '本章搜索' : '我的书签'"
      :subtitle="chapterTitle"
      :theme="theme"
      @close="extraPanel = ''"
    >
      <template v-if="displayedExtraPanel === 'search'"
        ><input
          v-model="searchQuery"
          class="reading-input"
          placeholder="在本章正文中查找"
          aria-label="本章搜索关键词"
        /><p class="reading-hint">{{
          searchQuery.trim()
            ? `找到 ${searchResults.length} 个段落`
            : "输入关键词，点击结果定位到正文。"
        }}</p
        ><ul class="reading-list"
          ><li v-for="result in searchResults" :key="result.index"
            ><button @click="gotoResult(result.index)"
              ><span class="search-excerpt"
                ><template
                  v-for="(part, k) in highlightText(result.text, searchQuery.trim())"
                  :key="k"
                  ><mark v-if="part.match">{{ part.text }}</mark
                  ><template v-else>{{ part.text }}</template></template
                ></span
              ></button
            ></li
          ></ul
        ><p v-if="searchQuery.trim() && !searchResults.length" class="reading-empty"
          >本章没有匹配的内容</p
        ><button v-if="searchQuery" class="reading-button" @click="searchQuery = ''"
          >清除高亮</button
        ></template
      >
      <template v-else
        ><p class="reading-hint">书签保存在此浏览器，阅读进度自动同步。</p
        ><p v-if="!bookmarks.length" class="reading-empty"
          >点击阅读工具栏中的书签图标，收藏当前阅读位置。</p
        ><ul class="reading-list"
          ><li v-for="b in bookmarks" :key="b.id" class="reading-row"
            ><button @click="gotoBookmark(b)"
              ><ReaderIcon name="bookmark" /><span
                >{{ b.title }}<br /><small>本章 {{ Math.round(b.ratio * 100) }}%</small></span
              ></button
            ><button class="reading-icon" aria-label="删除书签" @click="deleteBookmark(b.id)"
              ><ReaderIcon name="trash" /></button></li></ul
      ></template>
    </ReaderPanel>
    <ReaderPanel
      :open="!showSettings && !showChapters && !extraPanel && showInfo"
      :instant="motionInstant"
      title="书籍信息"
      :theme="theme"
      @close="showInfo = false"
      ><BookDetailHero
        :origin="origin"
        :book-url="bookUrl"
        :name="bookName"
        :author="author"
        :kind="profile.kind"
        :intro="profile.intro"
        :cover-url="profile.coverUrl"
        :last-chapter="profile.lastChapter"
        :chapter-count="realTotalNum"
      /><button class="reading-button" @click="goDetail">查看详情页</button></ReaderPanel
    >
  </div>
</template>
<style scoped>
.reader-page {
  position: relative;
  height: 100vh;
  height: 100dvh;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.reader-bar {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 8px 20px;
  padding-top: calc(8px + env(safe-area-inset-top));
  border-bottom: 1px solid var(--read-line);
  background: var(--read-panel);
}
.reader-heading {
  flex: 1;
  min-width: 0;
  display: grid;
  gap: 4px;
  padding: 0 12px;
}
.reader-heading strong {
  font-size: 14px;
  font-weight: 600;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}
.reader-heading span {
  font-size: 11px;
  color: var(--read-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.body {
  position: relative;
  flex: 1;
  min-height: 0;
  overflow: auto;
  width: 100%;
  margin: 0;
  overscroll-behavior: contain;
  scrollbar-width: thin;
}
.content {
  box-sizing: border-box;
  max-width: var(--reader-width);
  margin: auto;
  padding: 44px 32px 32px;
}
.sec-block + .sec-block {
  padding-top: 70px;
}
.chapter-kicker {
  font-family: system-ui, sans-serif;
  font-size: 11px;
  color: var(--read-muted);
  letter-spacing: 0.08em;
  margin-bottom: 12px;
  text-indent: 0;
}
.sec-heading {
  font-size: 1.4em;
  font-weight: 600;
  line-height: 1.5;
  margin: 0 0 2em;
  letter-spacing: -0.035em;
}
.para {
  line-height: var(--reader-line, 1.95);
  text-indent: 2em;
  margin: 0 0 var(--reader-gap, 0.9em);
  overflow-wrap: anywhere;
}
mark {
  background: #d5ae5145;
  color: inherit;
  border-radius: 2px;
}
.img-para {
  text-indent: 0;
  text-align: center;
}
.img-para :deep(img) {
  max-width: 100%;
  height: auto;
  border-radius: 6px;
}
.img-style-text :deep(img) {
  max-height: 2em;
  width: auto;
}
.img-style-single {
  min-height: 65vh;
  display: grid;
  place-items: center;
}
.chapter-boundary {
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 34px 0;
  color: var(--read-muted);
  font-family: system-ui, sans-serif;
  font-size: 12px;
}
.reader-state {
  min-height: 100%;
  box-sizing: border-box;
  padding: 60px 32px;
  display: flex;
  flex-direction: column;
  gap: 16px;
  align-items: center;
  justify-content: center;
  color: var(--read-muted);
  font-size: 14px;
  text-align: center;
}
.reader-spinner {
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
.body-paged {
  box-sizing: border-box;
  max-width: var(--reader-width);
  padding: 32px;
  margin: auto;
  overflow: hidden;
}
.paged-viewport {
  height: 100%;
  overflow: hidden;
}
.paged-content {
  height: 100%;
  column-gap: 48px;
  column-fill: auto;
}
.paged-content .para {
  orphans: 2;
  widows: 2;
}
.paged-end {
  font-size: 12px;
  text-align: center;
  color: var(--read-muted);
  padding: 24px 0;
}
.reader-footer {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 20px calc(8px + env(safe-area-inset-bottom));
  background: var(--read-panel);
  border-top: 1px solid var(--read-line);
}
.reader-progress {
  flex: 1;
  min-width: 0;
  max-width: 640px;
  margin: auto;
}
.reader-progress > div {
  display: flex;
  gap: 18px;
  align-items: center;
  font-size: 11px;
  color: var(--read-muted);
}
.reader-progress button {
  border: 0;
  background: none;
  padding: 2px;
  font-size: 11px;
}
.progress-meta {
  margin-left: auto;
}
.show-controls {
  position: fixed;
  top: calc(16px + env(safe-area-inset-top));
  right: 18px;
  z-index: 10;
  background: var(--read-panel);
  box-shadow: 0 2px 20px #0002;
  opacity: 0.85;
}
.volume-heading {
  color: var(--read-muted);
  padding: 20px 10px 10px;
  font-size: 12px;
  font-weight: 600;
}
.search-excerpt {
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
@media (max-width: 600px) {
  .reader-bar {
    gap: 0;
    padding-inline: 6px;
  }
  .reader-heading {
    padding: 0 4px;
  }
  .reader-bar .reading-icon {
    width: 34px;
    height: 40px;
  }
  .desktop-control {
    display: none;
  }
  .reader-footer {
    gap: 2px;
    padding-inline: 6px;
  }
  .progress-meta {
    display: none;
  }
  .content {
    padding: 32px 24px;
  }
  .body-paged {
    padding: 24px;
  }
}
@media (prefers-reduced-motion: reduce) {
  .reader-spinner {
    animation: none;
  }
}
</style>
