/** Typed API client for the Viewer backend. */
import axios from "axios";
import { readSSE } from "@/utils/sse";
import { applyCapabilities } from "@/services/pluginAvailability";
import { readStorage, writeStorage } from "@/utils/storage";
import {
  interactionClient,
  interactionEnabled,
  beginRuleRequest,
  endRuleRequest,
} from "@/services/ruleInteraction";

export interface UserPublic {
  id: number;
  username: string;
  display_name: string;
  email: string | null;
  bio: string | null;
  avatar_hue: number;
  is_superuser: boolean;
  is_active: boolean;
  role_ids: number[];
  permissions: string[];
  created_at: string | null;
  last_login_at?: string | null;
  shelf_count?: number;
}

export interface RoleItem {
  id: number;
  name: string;
  description: string;
  permissions: string[];
  is_system: boolean;
  users_count?: number;
}

export interface PermissionCatalog {
  items: { key: string; title: string }[];
  grouped: Record<string, { key: string; title: string }[]>;
}

export interface PluginItem {
  name: string;
  title: string;
  version: string;
  description: string;
  mount: string | null;
  kind: "engine" | "plugin" | "core";
  kindLabel: "规则引擎" | "插件" | "核心模块";
  canToggle: boolean;
  legacyManifest: boolean;
  requires: string[];
  missingDependencies: string[];
  enabled: boolean;
  active?: boolean;
  ui: { title: string } | null;
}

export interface PluginUiPayload {
  name: string;
  title: string;
  apiBase: string | null;
  html: string;
}

export interface ProtocolAction {
  handler: string;
  scheme: string;
  action: string;
  title: string;
  description: string;
  payload: Record<string, string>;
  executePath: string;
  requiresConfirmation: boolean;
  bridgePath: string;
}

export interface ProtocolImportResult {
  added: number;
  updated: number;
  skipped: number;
  source?: string;
  format?: string;
  engine?: string;
  classified?: {
    books: number;
    subscriptions: number;
    comic: number;
    audio: number;
    video: number;
  };
  categories?: Record<
    string,
    {
      added: number;
      updated: number;
      skipped: number;
    }
  >;
  warnings?: string[];
}

export type SourceImportKind = "books" | "subscriptions" | "comic" | "audio" | "video" | "unknown";
export interface SourceImportEntry {
  index: number;
  name: string;
  url: string;
  group: string;
  kind: SourceImportKind;
  selectable: boolean;
  reason: string;
  warnings: string[];
  source: Record<string, unknown>;
}
export interface SourceImportPreview {
  items: SourceImportEntry[];
  classified: NonNullable<ProtocolImportResult["classified"]>;
  skipped: number;
  warnings: string[];
}

export interface LocalBookImportResult {
  id: number;
  name: string;
  author: string;
  sourceUrl: string;
  bookUrl: string;
  chapters: number;
  existed: boolean;
}

export interface JsEngineItem {
  key: string;
  title: string;
  installed: boolean;
  current: boolean;
}

export interface JsEngines {
  requested: string;
  current: string | null;
  items: JsEngineItem[];
}

export interface DashboardSummary {
  users_total: number;
  users_active: number;
  superusers_active: number;
  sources_total: number;
  rss_sources_total: number;
  media_sources_total: number;
  shelf_total: number;
  roles_total: number;
  plugins_enabled: number;
  plugins_total: number;
  rule_engines_enabled: number;
  rule_engines_total: number;
  core_modules_total: number;
  recent_users: {
    id: number;
    username: string;
    display_name: string;
    created_at: string | null;
  }[];
  server_time: string;
}

export interface BookResult {
  name: string;
  author?: string;
  kind?: string;
  wordCount?: string;
  intro?: string;
  coverUrl?: string;
  lastChapter?: string;
  bookUrl: string;
  origin: string;
  originName?: string;
}

export interface SourceRow {
  hasExplore: boolean;
  id: number;
  sourceUrl: string;
  sourceName: string;
  sourceGroup: string;
  enabled: boolean;
  engine: string;
}

export interface BrowserLoginSession {
  id: string;
  novncUrl: string;
  targetUrl: string;
  expiresAt: number;
  mode: "native" | "webview" | "novnc";
  warning?: string;
  width: number;
  height: number;
}

export interface RssSource {
  id: number;
  sourceUrl: string;
  sourceName: string;
  sourceIcon: string;
  sourceGroup: string;
  sourceComment: string;
  enabled: boolean;
  customOrder: number;
  articleStyle: number;
  singleUrl: boolean;
  hasSearch: boolean;
}

export interface RssSort {
  name: string;
  url: string;
}

export interface RssArticle {
  id: number;
  origin: string;
  sort: string;
  title: string;
  link: string;
  pubDate: string;
  description: string;
  image: string;
  read: boolean;
  favorite: boolean;
}

export interface RssArticleContent extends RssArticle {
  content: string;
}

/* ------------------------------------------------- legado 书源登录 */
/** loginUi 行（RowUi），type: text/password/button/toggle/select */
export interface LoginRow {
  name: string;
  title: string;
  type: string;
  action?: string | null;
  chars?: string[] | null;
  default?: string | null;
}

/** 书源登录表单快照（登录头/Cookie 含敏感信息，仅管理端展示）。 */
export interface LoginForm {
  sourceUrl: string;
  sourceName: string;
  /** none=源未配置登录；form=loginUi 表单；web=仅登录网址 */
  mode: "none" | "form" | "web";
  webUrl?: string | null;
  webView?: boolean;
  rows: LoginRow[];
  values: Record<string, string>;
  hasInfo: boolean;
  hasLoginHeader: boolean;
  loginHeader?: string | null;
  cookie: string;
}

export interface LoginRunResult {
  ok: boolean;
  error: string | null;
  log: string[];
  values: Record<string, string>;
  openUrl?: string | null;
  rebuild?: boolean;
}

export interface RuleVerification {
  id: string;
  sourceName: string;
  sourceUrl: string;
  expiresAt: number;
}

export interface WebViewSession {
  id: string;
  url: string;
  width: number;
  height: number;
}

export interface WebViewInput {
  type: "down" | "up" | "move" | "text" | "key" | "scroll" | "reload";
  x?: number;
  y?: number;
  dx?: number;
  dy?: number;
  text?: string;
  key?: string;
}

/** 单个书源的完整信息 + 规则快照（详情页展示"源规则/书源"用）。 */
export interface SourceInfo {
  name: string;
  type: string;
  url: string;
  enabled: boolean;
  rules: Record<string, unknown>;
}

export interface EngineInfo {
  key: string;
  title: string;
  version: string;
  description: string;
  pluginName: string;
  sources: number;
}

export interface Chapter {
  url: string;
  baseUrl: string;
  title: string;
  index: number;
  isVolume: boolean;
  isVip: boolean;
}

export interface ShelfEntry {
  id: number;
  bookUrl: string;
  tocUrl: string;
  name: string;
  author: string;
  coverUrl: string;
  intro: string;
  lastChapter: string;
  sourceUrl: string;
  /** 书源侧最近一次检测到内容变化的时间（目录刷新发现新章时更新） */
  updatedAt?: string | null;
  /** 目录刷新检测到新章且还没读过时为 true */
  hasUpdate?: boolean;
  progress?: {
    chapterIndex: number;
    chapterTitle: string;
    offset?: number;
    updatedAt: string | null;
  };
  toc?: {
    chapters: number;
    status: "none" | "queued" | "running" | "done" | "error";
    error: string;
  };
}

/** 书架排序方式：加入时间 / 最近更新 / 最后阅读 */
export type ShelfSort = "added" | "updated" | "read";

/** 书架排序方向：desc 倒序（新的在前，默认）/ asc 正序（旧的在前） */
export type ShelfOrder = "asc" | "desc";

/**
 * 发现分类 / 控件（legado ExploreKind）。
 *
 * legado 的发现页不只有 url 型分类，还有 text/button/toggle/select 四种
 * 交互控件（番茄书源的 ⚙、搜索、分类下拉都是这类），每个控件带一条
 * `action` JS，由服务端求值。`style` 是 flex 布局属性，决定按钮占多宽。
 */
export interface ExploreKind {
  title: string;
  url: string | null;
  /** url | text | button | toggle | select */
  type: string;
  /** toggle / select 的可选项 */
  chars?: string[];
  /** 控件的 action JS（text/button/toggle/select 用） */
  action?: string | null;
  /** toggle / select 的默认值 */
  default?: string | null;
  /** flex 布局（layout_flexGrow / layout_flexBasisPercent / layout_wrapBefore …） */
  style?: Record<string, unknown> | null;
}

/** 发现页控件动作的执行结果（服务端求值 action 后回传的信号）。 */
export interface ExploreActionResult {
  /** 书源请求重建发现页（分类切换后按钮集合会变） */
  refresh: boolean;
  /** 书源请求打开登录页（⚙ 按钮 → java.open('login')） */
  openLogin: boolean;
  /** 书源请求以该关键词搜索（java.searchBook） */
  searchKey: string | null;
  /** Legado BookSearchScope：JSON 或逗号分隔的书源/分组 */
  searchScope?: string | null;
  /** 书源 JS 打印的日志（java.toast / java.log） */
  log: string[];
  /** 控件当前值（infoMap），用于回显 */
  values: Record<string, string>;
  error: string | null;
}

export interface ReplaceRuleItem {
  id: number;
  name: string;
  group: string;
  groupOrder: number;
  order: number;
  isActive: boolean;
  pattern: string;
  replacement: string;
  scope: string;
  regex: boolean;
  caseSensitive: boolean;
}

export interface BookRef {
  id: number;
  sourceUrl: string;
  bookUrl: string;
  name: string;
  author: string;
  coverUrl: string;
  intro?: string;
  kind?: string;
  lastChapter?: string;
  tocUrl?: string;
}

export interface PrefetchItem {
  url: string;
  title?: string;
  base?: string;
  isVolume?: boolean;
  /** 指针章：仅作为上一条的 next_chapter_url 缓存键来源，后端不为其拉取。 */
  pointer?: boolean;
}

/* ------------------------------------------------------ purify (正文净化) */
/** 规则来源目录项：内置(MD3) / 乌云净化（自定义来源走 import 接口）。 */
export interface PurifyCatalogItem {
  key: string;
  title: string;
  description: string;
  installable: boolean;
  installed: boolean;
  jsEngine: boolean;
  /** 乌云净化专属字段 */
  packId?: number | null;
  packEnabled?: boolean;
  ruleCount?: number;
  groups?: Record<string, number>;
  jsRules?: number;
  contentRules?: number;
}

export interface PurifyPack {
  id: number;
  name: string;
  description: string;
  origin: string;
  enabled: boolean;
  order: number;
  ruleCount?: number;
}

export interface PurifyRuleItem {
  id: number;
  packId: number;
  name: string;
  order: number;
  isActive: boolean;
  pattern: string;
  replacement: string;
  scope: string;
  regex: boolean;
  caseSensitive: boolean;
  scopeContent: boolean;
  scopeTitle: boolean;
}

export interface PurifyCacheStats {
  chapters: number;
  rawBytes: number;
  contentBytes: number;
  booksTotal: number;
  books: Array<{
    sourceUrl: string;
    bookUrl: string;
    name: string;
    chapters: number;
  }>;
}

/* ------------------------------------------------------- home（首页插件） */
export interface HomeRecent {
  bookUrl: string;
  sourceUrl: string;
  name: string;
  author: string;
  coverUrl: string;
  intro?: string;
  lastChapter?: string;
  chapterIndex: number;
  chapterTitle: string;
  readAt: string | null;
}

export interface HomeUpdate {
  id: number;
  bookUrl: string;
  sourceUrl: string;
  name: string;
  author: string;
  coverUrl: string;
  lastChapter?: string;
  updatedAt: string | null;
  readAt: string | null;
}

export interface HomeSummary {
  todaySeconds: number;
  totalSeconds: number;
  totalDays: number;
  totalBooks: number;
  streakDays: number;
  recents: HomeRecent[];
  updates: HomeUpdate[];
  date: string;
}

export interface DailyPoint {
  day: string;
  seconds: number;
}

/* ---------------------------------------------------- webdav（备份插件） */
export interface WebDavConfigInfo {
  url: string;
  username: string;
  directory: string;
  hasPassword: boolean;
  autoBackup: boolean;
  enabled: boolean;
  lastBackupAt: string | null;
  lastBackupFile: string;
  legadoEnabled: boolean;
  legadoDirectory: string;
  legadoLastSyncAt: string | null;
}

export interface WebDavBackupItem {
  name: string;
  href: string;
  size: number;
  modified: string;
  isDir: boolean;
}

/* ------------------------------------------- webdav 服务端（legado 进度同步） */
export interface WebDavServerInfo {
  enabled: boolean;
  hasSecret: boolean;
  url: string;
  account: string;
  lastSyncAt: string | null;
}

export interface WebDavPendingItem {
  file: string;
  name: string;
  author: string;
  chapterIndex: number;
  updatedAt: string | null;
}

export interface WebDavLegadoResult {
  ok: boolean;
  direction: "both" | "pull" | "push";
  legadoLastSyncAt: string | null;
  pulled: number;
  pushed: number;
  progressUpdated: number;
  pendingMatch: number;
}

export interface WebDavLegadoImportResult {
  ok: boolean;
  addedShelf: number;
  updatedShelf: number;
  progressUpdated: number;
  backup: string;
}

const http = axios.create({ baseURL: "/api", timeout: 60_000 });
http.interceptors.request.use((cfg) => {
  const token = readStorage("viewer_token");
  if (token) cfg.headers.Authorization = `Bearer ${token}`;
  if (token && interactionEnabled) {
    cfg.headers["X-Viewer-Interaction"] = interactionClient;
    if (/^\/(books|legado|media|rss)(\/|\?)/.test(cfg.url || "")) {
      beginRuleRequest(cfg);
      if (cfg.timeout && cfg.timeout < 240_000) cfg.timeout = 240_000;
    }
  }
  return cfg;
});

http.interceptors.response.use(
  (r) => {
    endRuleRequest(r.config);
    return r;
  },
  (err) => {
    endRuleRequest(err?.config);
    if (err?.response?.status === 401) handleUnauthorized();
    return Promise.reject(err);
  },
);

function handleUnauthorized() {
  if (["/login", "/register"].includes(location.pathname)) return;
  writeStorage("viewer_token", null);
  writeStorage("viewer_user", null);
  const next = location.pathname + location.search + location.hash;
  location.href = `/login?next=${encodeURIComponent(next)}`;
}

export interface SearchMetadata {
  sourceCount: number;
  totalSources: number;
  sourceLimit: number;
}
export interface SearchResult extends SearchMetadata {
  items: BookResult[];
  errors: { message: string; originName?: string }[];
}
export type SearchEvent =
  | { event: "start"; data: SearchMetadata }
  | {
      event: "source";
      data: {
        index: number;
        completed: number;
        items: BookResult[];
        errors: SearchResult["errors"];
      };
    }
  | { event: "done"; data: SearchResult };

export function errMsg(e: unknown): string {
  const anyErr = e as { response?: { data?: { detail?: unknown } } };
  const d = anyErr?.response?.data?.detail;
  if (typeof d === "string") return d;
  if (Array.isArray(d)) {
    const first = d[0] as { msg?: string };
    return first?.msg ?? "请求失败";
  }
  if (e instanceof Error && e.message) return e.message;
  return "网络错误";
}

/* ----------------------------------------------------- media (媒体库插件) */
export type MediaKind = "comic" | "audio" | "video";

export interface MediaSource {
  id: number;
  sourceName: string;
  sourceKey: string;
  sourceFormat: "rss" | "book";
  mediaKind: MediaKind | null;
  sourceGroup: string;
  sourceComment: string;
  enabled: boolean;
  customOrder: number;
  hasIcon: boolean;
  detectedType?: number | null;
  createdAt?: string | null;
  updatedAt?: string | null;
}

export interface MediaImportResult {
  added: number;
  updated: number;
  skipped: number;
  warnings: string[];
  needsKind: boolean;
  undecided: { sourceFormat: string; sourceKey: string; sourceName: string }[];
}

export interface MediaCatalogItem {
  itemKey: string;
  itemUrl: string;
  title: string;
  creator: string;
  coverUrl: string;
  intro: string;
  latestUnit: string;
  totalUnits: number;
  tags: string[];
  sourceId: number;
  sourceName: string;
  mediaKind: MediaKind;
}

export interface MediaCatalogPageRes {
  items: MediaCatalogItem[];
  nextUrl: string | null;
  warning: string;
}

export interface MediaSort {
  name: string;
  url: string;
}

export interface MediaProgressDto {
  unitKey: string;
  unitIndex: number;
  unitTitle: string;
  positionMs: number;
  durationMs: number;
  pageIndex: number;
  pageCount: number;
  completed: boolean;
  legacyState: Record<string, unknown>;
  updatedAt: string | null;
}

export interface MediaLibraryItem {
  id: number;
  sourceId: number;
  sourceName: string;
  mediaKind: MediaKind;
  itemKey: string;
  itemUrl: string;
  title: string;
  creator: string;
  coverUrl: string;
  intro: string;
  tags: string[];
  latestUnit: string;
  totalUnits: number;
  hasUpdate: boolean;
  contentUpdatedAt?: string | null;
  createdAt?: string | null;
  lastViewedAt?: string | null;
  progress: MediaProgressDto | null;
}

export interface MediaOverview {
  counts: { comic: number; audio: number; video: number; total: number };
  recent: MediaLibraryItem[];
  updates: MediaLibraryItem[];
  recentlyAdded: MediaLibraryItem[];
}

export interface MediaUnit {
  unitKey: string;
  index: number;
  title: string;
  durationMs: number;
  locked: boolean;
}

export interface MediaResolveNative {
  mode: "native";
  kind: MediaKind;
  streams: { url: string; quality: string; mime: string; headers?: Record<string, string> }[];
  subtitles: { url: string; lang: string }[];
  posterUrl: string;
  lyrics: string;
  warning: string;
  images?: { url: string; headers?: Record<string, string> }[];
  readingDirection?: string;
  nextUnitKey?: string;
}

export type MediaResolveResult = MediaResolveNative | { mode: "legacy"; kind: MediaKind };

export interface MediaLegacyDoc {
  html: string;
  iframeKey: string;
  warning: string;
  restore: Record<string, unknown>;
}

/* ------------------------------------------------------------------ auth */
export const api = {
  /** 后端连通性自检（公开、无鉴权、轻量）：读不到即视为离线。 */
  health: async () => {
    const r = await http.get("/health");
    return r.data as {
      status: string;
      app?: string;
      plugins?: Record<string, boolean>;
      permissions?: Record<string, boolean>;
    };
  },
  login: async (username: string, password: string) => {
    const r = await http.post<{ token: string; user: UserPublic }>("/auth/login", {
      username,
      password,
    });
    return r.data;
  },
  register: async (username: string, password: string, display_name = "") => {
    const r = await http.post<{ token: string; user: UserPublic }>("/auth/register", {
      username,
      password,
      display_name,
    });
    return r.data;
  },
  me: async () => (await http.get<UserPublic>("/auth/me")).data,
  updateProfile: async (
    patch: Partial<Pick<UserPublic, "display_name" | "email" | "bio" | "avatar_hue">>,
  ) => {
    return (await http.patch<UserPublic>("/auth/me/profile", patch)).data;
  },
  changePassword: async (old_password: string, new_password: string) => {
    return (
      await http.post<{ ok: boolean; token: string }>("/auth/me/password", {
        old_password,
        new_password,
      })
    ).data;
  },

  /* ------------------------------------------------------------- admin */
  dashboard: async () => (await http.get<DashboardSummary>("/dashboard")).data,

  usersList: async (keyword = "", page = 1, size = 20, active?: boolean) => {
    const r = await http.get("/users", { params: { keyword, page, size, active } });
    return r.data as { total: number; items: UserPublic[] };
  },
  userCreate: async (body: Record<string, unknown>) => {
    const r = await http.post("/users", body);
    return r.data as UserPublic;
  },
  userUpdate: async (id: number, patch: Record<string, unknown>) => {
    const r = await http.patch(`/users/${id}`, patch);
    return r.data as UserPublic;
  },
  userDelete: async (id: number) => {
    await http.delete(`/users/${id}`);
  },
  usersSetActive: async (ids: number[], active: boolean) =>
    (await http.post<{ updated: number; active: boolean }>("/users/batch-active", { ids, active }))
      .data,
  usersDelete: async (ids: number[]) =>
    (await http.post<{ deleted: number }>("/users/batch-delete", { ids })).data,
  userResetPassword: async (id: number, new_password: string) => {
    await http.post(`/users/${id}/reset-password`, { new_password });
  },

  rolesList: async () => {
    const r = await http.get("/roles");
    return r.data as { items: RoleItem[] };
  },
  roleCreate: async (
    b: Pick<RoleItem, "name" | "description"> & {
      permissions: string[];
    },
  ) => (await http.post<RoleItem>("/roles", b)).data,
  roleUpdate: async (
    id: number,
    b: Pick<RoleItem, "name" | "description"> & {
      permissions: string[];
    },
  ) => (await http.patch<RoleItem>(`/roles/${id}`, b)).data,
  roleDelete: async (id: number) => {
    await http.delete(`/roles/${id}`);
  },
  rolesDelete: async (ids: number[]) =>
    (await http.post<{ deleted: number }>("/roles/batch-delete", { ids })).data,
  permCatalog: async () => (await http.get<PermissionCatalog>("/roles/permissions/catalog")).data,

  pluginsList: async () => {
    const r = await http.get("/plugins");
    return r.data as { items: PluginItem[] };
  },
  pluginToggle: async (name: string, enabled: boolean) => {
    const r = await http.post(`/plugins/${name}/toggle`, { enabled });
    applyCapabilities(r.data);
    return r.data as { note?: string | null };
  },
  pluginInstall: async (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    const r = await http.post<{
      ok: boolean;
      name: string;
      title?: string;
      version?: string;
      kind?: PluginItem["kind"];
      note?: string;
    }>("/plugins/install", fd, { timeout: 120_000 });
    return r.data;
  },
  pluginUi: async (name: string) =>
    (await http.get<PluginUiPayload>(`/plugins/${encodeURIComponent(name)}/ui`)).data,
  pluginUiRequest: async (apiBase: string | null, method: string, path: string, body?: unknown) => {
    const verb = method.toUpperCase();
    if (!apiBase || !/^\/[a-z0-9-]+$/i.test(apiBase)) {
      throw new Error("该插件没有可调用的 API");
    }
    if (!/^\/(?!\/)[a-z0-9_./?=&%:+-]*$/i.test(path) || path.includes("..")) {
      throw new Error("插件请求路径无效");
    }
    if (!["GET", "POST", "PUT", "PATCH", "DELETE"].includes(verb)) {
      throw new Error("插件请求方法无效");
    }
    return (
      await http.request({
        url: apiBase + path,
        method: verb,
        data: body,
      })
    ).data;
  },

  /* ----------------------------------------------- custom protocol bridge */
  protocolResolve: async (uri: string) =>
    (await http.post<ProtocolAction>("/protocol-bridge/resolve", { uri })).data,
  protocolSourcesPreview: async (src: string) =>
    (await http.post<SourceImportPreview>("/protocol-legado/preview/sources", { src })).data,
  protocolExecute: async (action: ProtocolAction, data?: string) => {
    if (!action.executePath.startsWith("/api/")) {
      throw new Error("协议插件返回了无效执行地址");
    }
    const path = action.executePath.slice(4);
    return (
      await http.post<ProtocolImportResult>(path, {
        ...action.payload,
        ...(data === undefined ? {} : { data }),
      })
    ).data;
  },
  /* ------------------------------------------------- legado 书源登录 */
  verificationPending: async () =>
    (await http.get<{ items: RuleVerification[] }>("/webview/verifications")).data,
  verificationSubmit: async (id: string, code?: string, cancel = false) => {
    await http.post(`/webview/verifications/${id}`, { code, cancel });
  },
  webviewOpen: async (sourceUrl: string, url?: string) =>
    (await http.post<WebViewSession>("/webview/sessions", { source_url: sourceUrl, url })).data,
  webviewFrame: async (id: string) =>
    (
      await http.get<{ image: string; url: string; title: string; loading?: boolean }>(
        `/webview/sessions/${id}/frame`,
      )
    ).data,
  webviewInput: async (id: string, event: WebViewInput) => {
    await http.post(`/webview/sessions/${id}/input`, event);
  },
  webviewClose: async (id: string) => {
    await http.delete(`/webview/sessions/${id}`);
  },
  legadoBrowserStart: async (sourceUrl: string, targetUrl = "") =>
    (
      await http.post<BrowserLoginSession>(
        "/legado/login/browser/start",
        {
          source_url: sourceUrl,
          target_url: targetUrl,
        },
        { timeout: 0 },
      )
    ).data,
  legadoBrowserFrame: async (sessionId: string, signal?: AbortSignal) =>
    (
      await http.get<Blob>("/legado/login/browser/frame", {
        params: { session_id: sessionId },
        responseType: "blob",
        signal,
      })
    ).data,
  legadoBrowserInput: async (sessionId: string, action: Record<string, unknown>) =>
    (
      await http.post<{ ok: boolean; url: string }>("/legado/login/browser/input", {
        session_id: sessionId,
        action,
      })
    ).data,
  legadoBrowserSync: async (sessionId: string) =>
    (
      await http.post<{ ok: boolean; cookieDomains: number }>("/legado/login/browser/sync", {
        session_id: sessionId,
      })
    ).data,
  legadoBrowserClose: async (sessionId: string) => {
    await http.post("/legado/login/browser/close", { session_id: sessionId });
  },
  legadoLoginForm: async (sourceUrl: string) => {
    const r = await http.get<LoginForm>(
      `/legado/login/form?source_url=${encodeURIComponent(sourceUrl)}`,
    );
    return r.data;
  },
  /** 保存登录信息并执行书源 login() JS；values 传 null 清除登录信息。 */
  legadoLoginSubmit: async (sourceUrl: string, values: Record<string, string> | null) => {
    const r = await http.post<LoginRunResult>("/legado/login/submit", {
      source_url: sourceUrl,
      values,
    });
    return r.data;
  },
  /** 执行登录页按钮动作（行名或动作 JS/URL）。 */
  legadoLoginAction: async (sourceUrl: string, key: string, longClick = false) => {
    const r = await http.post<LoginRunResult>("/legado/login/action", {
      source_url: sourceUrl,
      key,
      long_click: longClick,
    });
    return r.data;
  },
  /** 手工写入站点 Cookie（Web 模式登录；cookie 空串=清除）。 */
  legadoLoginCookie: async (sourceUrl: string, cookie: string, url = "") => {
    const r = await http.post<{ ok: boolean; cookie: string; domain: string }>(
      "/legado/login/cookie",
      { source_url: sourceUrl, cookie, url },
    );
    return r.data;
  },
  /** 清除登录头与该源域名 Cookie。 */
  legadoLoginHeaderRemove: async (sourceUrl: string) => {
    await http.post("/legado/login/header/remove", { source_url: sourceUrl });
  },
  /** 退出登录（清除登录表单数据）。 */
  legadoLoginInfoRemove: async (sourceUrl: string) => {
    await http.post("/legado/login/info/remove", { source_url: sourceUrl });
  },

  /* --------------------------------------------------- RSS subscriptions */
  rssSources: async () => {
    const r = await http.get<{ items: RssSource[]; groups: string[] }>("/rss/sources");
    return r.data;
  },
  rssImport: async (body: { data?: string; url?: string }) => {
    const r = await http.post<{ added: number; updated: number; skipped: number }>(
      "/rss/sources/import",
      body,
    );
    return r.data;
  },
  rssDelete: async (ids: number[]) => {
    await http.post("/rss/sources/delete", { ids });
  },
  rssToggle: async (id: number) => {
    return (await http.post<{ enabled: boolean }>(`/rss/sources/${id}/toggle`)).data;
  },
  rssSetEnabled: async (ids: number[], enabled: boolean) => {
    return (
      await http.post<{ updated: number; enabled: boolean }>("/rss/sources/batch-enabled", {
        ids,
        enabled,
      })
    ).data;
  },
  rssSorts: async (sourceUrl: string) => {
    return (
      await http.get<{ items: RssSort[] }>("/rss/sorts", {
        params: { source_url: sourceUrl },
      })
    ).data;
  },
  rssArticles: async (params: {
    sourceUrl: string;
    sortName?: string;
    sortUrl?: string;
    page?: number;
    searchKey?: string;
  }) => {
    const r = await http.get<{ items: RssArticle[]; nextUrl: string | null; warning: string }>(
      "/rss/articles",
      {
        params: {
          source_url: params.sourceUrl,
          sort_name: params.sortName ?? "",
          sort_url: params.sortUrl ?? "",
          page: params.page ?? 1,
          search_key: params.searchKey ?? "",
        },
      },
    );
    return r.data;
  },
  rssArticleContent: async (id: number) =>
    (await http.get<RssArticleContent>(`/rss/articles/${id}/content`)).data,
  rssMarkRead: async (id: number) => {
    await http.post(`/rss/articles/${id}/read`);
  },
  rssToggleFavorite: async (id: number) =>
    (await http.post<{ favorite: boolean }>(`/rss/articles/${id}/favorite`)).data,
  rssFavorites: async () => (await http.get<{ items: RssArticle[] }>("/rss/favorites")).data,

  /* ------------------------------------------------------------ books */
  sourcesList: async () => {
    const r = await http.get("/books/sources");
    return r.data as { items: SourceRow[]; groups: string[] };
  },
  enginesList: async () => {
    const r = await http.get("/books/engines");
    return r.data as { items: EngineInfo[] };
  },
  sourcesImport: async (body: { data?: string; url?: string; engine?: string }) => {
    const r = await http.post<{
      added: number;
      updated: number;
      skipped: number;
    }>("/books/sources/import", body);
    return r.data;
  },
  sourcesPreview: async (body: { data?: string; url?: string; engine?: string }) =>
    (await http.post<SourceImportPreview>("/books/sources/preview", body)).data,
  sourcesDelete: async (ids: number[]) => {
    await http.post("/books/sources/delete", { ids });
  },
  sourceToggle: async (id: number) => {
    const r = await http.post(`/books/sources/${id}/toggle`, {});
    return r.data as { enabled: boolean };
  },
  sourcesSetEnabled: async (ids: number[], enabled: boolean) => {
    const r = await http.post("/books/sources/batch-enabled", { ids, enabled });
    return r.data as { updated: number; enabled: boolean };
  },
  searchBooks: async (
    key: string,
    page: number,
    sourceIds?: number[],
    signal?: AbortSignal,
  ): Promise<{
    items: BookResult[];
    errors: { message: string; originName?: string }[];
    sourceCount?: number;
    totalSources?: number;
    sourceLimit?: number;
  }> => {
    const r = await http.post(
      "/books/search",
      {
        key,
        page,
        source_ids: sourceIds,
      },
      { signal },
    );
    return r.data;
  },
  searchBooksStream: async (
    key: string,
    page: number,
    sourceIds: number[] | undefined,
    signal: AbortSignal,
    receive: (event: SearchEvent) => void,
  ) => {
    const request = {};
    const token = readStorage("viewer_token");
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
    };
    if (token) headers.Authorization = `Bearer ${token}`;
    if (token && interactionEnabled) {
      headers["X-Viewer-Interaction"] = interactionClient;
      beginRuleRequest(request);
    }
    try {
      const response = await fetch("/api/books/search/stream", {
        method: "POST",
        headers,
        signal,
        body: JSON.stringify({ key, page, source_ids: sourceIds }),
      });
      if (response.status === 401) handleUnauthorized();
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(
          typeof data.detail === "string" ? data.detail : `搜索失败（HTTP ${response.status}）`,
        );
      }
      await readSSE(response, (event, data) => {
        if (["start", "source", "done"].includes(event)) receive({ event, data } as SearchEvent);
      });
    } finally {
      endRuleRequest(request);
    }
  },
  bookInfo: async (sourceUrl: string, bookUrl: string, name = "", author = "", cover = "") => {
    const params = new URLSearchParams({
      source_url: sourceUrl,
      book_url: bookUrl,
      name,
      author,
      cover,
    });
    const r = await http.get(`/books/info?${params.toString()}`);
    return r.data as BookResult & { tocUrl: string };
  },
  /** 单个书源信息 + 规则快照（详情页"源规则/书源"展示用）。 */
  sourceInfo: async (sourceUrl: string) => {
    const r = await http.get<SourceInfo>(
      `/books/source?source_url=${encodeURIComponent(sourceUrl)}`,
    );
    return r.data;
  },
  /** 本地书库概览。 */
  localBookImport: async (file: File, onProgress?: (percent: number) => void) => {
    const data = new FormData();
    data.append("file", file);
    const result = await http.post<LocalBookImportResult>("/books/library/import", data, {
      timeout: 0,
      onUploadProgress: (event) => {
        if (event.total) onProgress?.(Math.round((event.loaded / event.total) * 100));
      },
    });
    return result.data;
  },
  library: async () => {
    const r = await http.get<{
      chapters: number;
      images: number;
      covers: number;
      booksTotal: number;
      books: Array<{
        sourceUrl: string;
        bookUrl: string;
        name: string;
        author: string;
        coverUrl: string;
        intro: string;
        storedChapters: number;
        totalChapters: number;
      }>;
    }>("/books/library");
    return r.data;
  },
  /** 一键预下载整本到本地书库（后台）。 */
  libraryDownload: async (body: {
    sourceUrl: string;
    bookUrl: string;
    name?: string;
    author?: string;
    cover?: string;
    concurrency?: number | null;
  }) => {
    const r = await http.post<{
      status: string;
      done: number;
      total: number;
      error: string;
    }>("/books/library/download", body);
    return r.data;
  },
  /** 预下载作业进度。 */
  libraryDownloadStatus: async () => {
    const r = await http.get<{
      jobs: Array<{
        key: string;
        sourceUrl: string;
        bookUrl: string;
        name: string;
        status: string;
        total: number;
        done: number;
        current: string;
        error: string;
      }>;
    }>("/books/library/download/status");
    return r.data;
  },
  /** 清除某本书的所有已下载章节。 */
  libraryClear: async (sourceUrl: string, bookUrl: string) => {
    const params = new URLSearchParams({ source_url: sourceUrl, book_url: bookUrl });
    const r = await http.delete<{ deleted: number }>(`/books/library?${params.toString()}`);
    return r.data;
  },
  exploreKinds: async (sourceUrl: string, signal?: AbortSignal) => {
    const params = new URLSearchParams({ source_url: sourceUrl });
    const r = await http.get(`/books/explore/kinds?${params.toString()}`, { signal });
    return r.data as { items: ExploreKind[]; values: Record<string, string> };
  },
  /**
   * 执行发现页控件的 action（服务端求值书源 JS）。
   * value 是 select/toggle/text 的新值，会先写入 infoMap 再执行 action。
   */
  exploreKindAction: async (
    sourceUrl: string,
    kind: ExploreKind,
    value?: string | null,
    signal?: AbortSignal,
  ): Promise<ExploreActionResult> => {
    const r = await http.post<ExploreActionResult>(
      "/books/explore/action",
      {
        source_url: sourceUrl,
        kind,
        value: value ?? null,
      },
      { signal },
    );
    return r.data;
  },
  exploreBooks: async (sourceUrl: string, url: string, page: number, signal?: AbortSignal) => {
    const params = new URLSearchParams({ source_url: sourceUrl, url, page: String(page) });
    const r = await http.get(`/books/explore?${params.toString()}`, { signal });
    return r.data as { items: BookResult[] };
  },
  chaptersCached: async (sourceUrl: string, bookUrl: string, fallback = true) => {
    const params = new URLSearchParams({
      source_url: sourceUrl,
      book_url: bookUrl,
      fallback: String(fallback),
    });
    const r = await http.get(`/books/chapters?${params.toString()}`);
    return r.data as { chapters: Chapter[]; cached: boolean };
  },
  toc: async (sourceUrl: string, tocUrl: string, bookUrl = "", name = "") => {
    const params = new URLSearchParams({
      source_url: sourceUrl,
      toc_url: tocUrl,
      book_url: bookUrl,
      name,
    });
    const r = await http.get(`/books/toc?${params.toString()}`);
    return r.data as { chapters: Chapter[]; cached: boolean };
  },
  content: async (
    sourceUrl: string,
    url: string,
    base: string,
    title: string,
    name = "",
    bookUrl = "",
    nextChapterUrl = "",
    isVolume = false,
  ) => {
    const params = new URLSearchParams({
      source_url: sourceUrl,
      url,
      base,
      title,
      name,
      book_url: bookUrl,
      next_chapter_url: nextChapterUrl,
      // 缓存键的一部分：与预取接口传的 isVolume 保持一致，否则命中不了
      is_volume: String(isVolume),
    });
    const r = await http.get<{
      content: string;
      imageStyle?: string;
      cached?: boolean;
    }>(`/books/content?${params.toString()}`);
    return r.data;
  },
  shelf: async (sort: ShelfSort = "added", order: ShelfOrder = "desc") => {
    const r = await http.get("/books/shelf", { params: { sort, order } });
    return r.data as { items: ShelfEntry[] };
  },
  shelfAdd: async (e: Omit<ShelfEntry, "id" | "progress">) => {
    const r = await http.post("/books/shelf", e);
    return r.data as { id: number };
  },
  shelfRemove: async (id: number) => {
    await http.delete(`/books/shelf/${id}`);
  },
  shelfRefreshToc: async (id: number) => {
    const r = await http.post(`/books/shelf/${id}/refresh-toc`, {});
    return r.data as { ok: boolean; message?: string };
  },
  progressGet: async (bookUrl: string) => {
    const params = new URLSearchParams({ book_url: bookUrl });
    const r = await http.get(`/books/progress?${params.toString()}`);
    return r.data as {
      progress: {
        chapterIndex: number;
        chapterTitle: string;
        offset: number;
        updatedAt: string | null;
        mode?: "" | "scroll" | "paged";
        ratio?: number | null;
      } | null;
    };
  },
  saveProgress: async (
    bookUrl: string,
    chapterIndex: number,
    chapterTitle: string,
    offset = 0,
    location?: { mode: "scroll" | "paged"; ratio: number },
  ) => {
    await http.post("/books/progress", {
      bookUrl,
      chapterIndex,
      chapterTitle,
      offset,
      ...location,
    });
  },

  /* ------------------------------------------------------- book short id */
  resolveBook: async (b: Omit<BookRef, "id">) => {
    const r = await http.post<BookRef>("/books/resolve", b);
    return r.data;
  },
  bookRef: async (id: number) => {
    const r = await http.get<BookRef>(`/books/refs/${id}`);
    return r.data;
  },
  /** 按 来源+书籍地址 查缓存档案（详情页即时渲染用，不现场请求书源）。 */
  bookProfile: async (sourceUrl: string, bookUrl: string) => {
    const params = new URLSearchParams({
      source_url: sourceUrl,
      book_url: bookUrl,
    });
    const r = await http.get<(BookRef & { found: true }) | { found: false }>(
      `/books/profile?${params.toString()}`,
    );
    return r.data;
  },
  /** 目录缓存未命中时，排队一次后台抓取（阅读器轮询直到完成）。 */
  chaptersRefresh: async (sourceUrl: string, bookUrl: string) => {
    const r = await http.post<{ ok: boolean; message?: string }>("/books/chapters/refresh", {
      source_url: sourceUrl,
      book_url: bookUrl,
    });
    return r.data;
  },
  tocStatus: async (sourceUrl: string, bookUrl: string) => {
    const params = new URLSearchParams({
      source_url: sourceUrl,
      book_url: bookUrl,
    });
    const r = await http.get<{ status: string; error: string; chapters: number }>(
      `/books/toc-status?${params.toString()}`,
    );
    return r.data;
  },
  prefetchContent: async (sourceUrl: string, items: PrefetchItem[]) => {
    if (!items.length) return { queued: 0 };
    const r = await http.post<{ queued: number }>(
      "/books/content/prefetch",
      { source_url: sourceUrl, items },
      { timeout: 15_000 },
    );
    return r.data;
  },

  /* --------------------------------------------------- replace rules */
  replaceList: async () => {
    const r = await http.get("/books/replace");
    return r.data as { items: ReplaceRuleItem[] };
  },
  replaceImport: async (data: string) => {
    const r = await http.post<{ imported: number }>("/books/replace/import", { data });
    return r.data;
  },
  replaceUpdate: async (id: number, patch: Partial<ReplaceRuleItem>) => {
    await http.put(`/books/replace/${id}`, patch);
  },
  replaceToggle: async (id: number) => {
    const r = await http.post(`/books/replace/${id}/toggle`, {});
    return r.data as { ok: boolean; isActive: boolean };
  },
  replaceDelete: async (ids: number[]) => {
    await http.post("/books/replace/delete", { ids });
  },
  replaceTest: async (text: string, bookName = "", sourceUrl = "") => {
    const r = await http.post<{ content: string; applied: string[] }>("/books/replace/test", {
      text,
      bookName,
      sourceUrl,
    });
    return r.data;
  },

  /* ------------------------------------------------- purify (正文净化) */
  purifyCatalog: async () => {
    const r = await http.get("/purify/catalog");
    return r.data as { items: PurifyCatalogItem[] };
  },
  purifyInstallPreset: async (key: string) => {
    const r = await http.post<{
      ok: boolean;
      installed: boolean;
      packId?: number;
      rules?: number;
      note?: string;
    }>("/purify/presets/install", { key });
    return r.data;
  },
  purifyPacks: async () => {
    const r = await http.get("/purify/packs");
    return r.data as { items: PurifyPack[] };
  },
  purifyCreatePack: async (name: string, description = "") => {
    const r = await http.post<{ ok: boolean; id: number }>("/purify/packs/create", {
      name,
      description,
    });
    return r.data;
  },
  /** 导入 legado 替换规则 JSON 为一个净化规则包（粘贴）。 */
  purifyImportPack: async (data: string, name = "") => {
    const r = await http.post<{ ok: boolean; packId: number; imported: number }>(
      "/purify/packs/import",
      { data, name },
    );
    return r.data;
  },
  /** 从 URL 拉取规则 JSON 导入为一个净化规则包。 */
  purifyImportUrl: async (url: string, name = "") => {
    const r = await http.post<{ ok: boolean; packId: number; imported: number }>(
      "/purify/packs/import-url",
      { url, name },
    );
    return r.data;
  },
  /** 上传规则 JSON 文件导入为一个净化规则包。 */
  purifyImportFile: async (file: File, name = "") => {
    const fd = new FormData();
    fd.append("file", file);
    if (name) fd.append("name", name);
    const r = await http.post<{ ok: boolean; packId: number; imported: number }>(
      "/purify/packs/import-file",
      fd,
      { timeout: 60_000 },
    );
    return r.data;
  },
  purifyUpdatePack: async (
    id: number,
    patch: Partial<Pick<PurifyPack, "name" | "description" | "enabled" | "order">>,
  ) => {
    await http.put(`/purify/packs/${id}`, patch);
  },
  purifyTogglePack: async (id: number) => {
    const r = await http.post(`/purify/packs/${id}/toggle`, {});
    return r.data as { ok: boolean; enabled: boolean };
  },
  purifyDeletePack: async (id: number) => {
    await http.delete(`/purify/packs/${id}`);
  },
  purifyRules: async (packId: number) => {
    const r = await http.get(`/purify/packs/${packId}/rules`);
    return r.data as { items: PurifyRuleItem[] };
  },
  purifyAddRule: async (
    packId: number,
    body: Omit<PurifyRuleItem, "id" | "packId" | "isActive">,
  ) => {
    const r = await http.post<{ ok: boolean; id: number }>(`/purify/packs/${packId}/rules`, body);
    return r.data;
  },
  purifyUpdateRule: async (id: number, patch: Partial<PurifyRuleItem>) => {
    await http.put(`/purify/rules/${id}`, patch);
  },
  purifyToggleRule: async (id: number) => {
    const r = await http.post(`/purify/rules/${id}/toggle`, {});
    return r.data as { ok: boolean; isActive: boolean };
  },
  purifyDeleteRules: async (ids: number[]) => {
    await http.post("/purify/rules/delete", { ids });
  },
  purifyTest: async (text: string, bookName = "", sourceUrl = "") => {
    const r = await http.post<{
      content: string;
      applied: string[];
      fingerprint: string;
    }>("/purify/test", { text, bookName, sourceUrl });
    return r.data;
  },
  purifyContent: async (
    sourceUrl: string,
    url: string,
    bookUrl = "",
    title = "",
    base = "",
    name = "",
  ) => {
    const params = new URLSearchParams({
      source_url: sourceUrl,
      url,
      book_url: bookUrl,
      title,
      base,
      name,
    });
    const r = await http.get<{ content: string; cached: boolean; purified: boolean }>(
      `/purify/content?${params.toString()}`,
    );
    return r.data;
  },
  purifyCacheStats: async () => {
    const r = await http.get("/purify/cache/stats");
    return r.data as PurifyCacheStats;
  },
  purifyClearCache: async (sourceUrl = "", bookUrl = "") => {
    const params = new URLSearchParams({ source_url: sourceUrl, book_url: bookUrl });
    const r = await http.delete<{ deleted: number }>(`/purify/cache?${params.toString()}`);
    return r.data;
  },

  /* ------------------------------------------------- home (首页插件) */
  homeSummary: async () => {
    const r = await http.get<HomeSummary>("/home/summary");
    return r.data;
  },
  homeHeartbeat: async (bookUrl: string, sourceUrl: string, seconds: number) => {
    await http.post("/home/heartbeat", { bookUrl, sourceUrl, seconds });
  },
  homeDaily: async (days = 14) => {
    const r = await http.get<{ items: DailyPoint[] }>("/home/daily", {
      params: { days },
    });
    return r.data.items;
  },

  /* ------------------------------------------------ webdav (备份插件) */
  webdavGetConfig: async () => {
    const r = await http.get<WebDavConfigInfo>("/webdav/config");
    return r.data;
  },
  webdavSaveConfig: async (body: {
    url: string;
    username: string;
    password?: string;
    directory: string;
    autoBackup: boolean;
    enabled: boolean;
  }) => {
    const r = await http.put<{ ok: boolean } & WebDavConfigInfo>("/webdav/config", body);
    return r.data;
  },
  webdavTest: async () => {
    const r = await http.post<{ ok: boolean }>("/webdav/test");
    return r.data;
  },
  webdavBackup: async () => {
    const r = await http.post<{
      ok?: boolean;
      file: string;
      shelf: number;
      progress: number;
      readingStats: number;
    }>("/webdav/backup");
    return r.data;
  },
  webdavBackups: async () => {
    const r = await http.get<{ items: WebDavBackupItem[] }>("/webdav/backups");
    return r.data.items;
  },
  webdavRestore: async (file: string) => {
    const r = await http.post<{
      ok: boolean;
      shelfAdded: number;
      shelfUpdated: number;
      progressUpdated: number;
      statsMerged: number;
    }>("/webdav/restore", { file });
    return r.data;
  },
  webdavDeleteBackup: async (name: string) => {
    await http.delete(`/webdav/backups/${encodeURIComponent(name)}`);
  },

  /* ------------------------------------------- webdav 服务端（legado 同步） */
  webdavGetServer: async () => {
    const r = await http.get<WebDavServerInfo>("/webdav/server");
    return r.data;
  },
  webdavSaveServer: async (enabled: boolean) => {
    const r = await http.put<{ ok: boolean; enabled: boolean }>("/webdav/server", { enabled });
    return r.data;
  },
  webdavResetServerSecret: async () => {
    const r = await http.post<{ ok: boolean; secret: string }>("/webdav/server/secret");
    return r.data.secret;
  },
  webdavServerPending: async () => {
    const r = await http.get<{ items: WebDavPendingItem[]; total: number }>(
      "/webdav/server/pending",
    );
    return r.data;
  },

  /* ------------------------------------------- legado 备份同步（外部服务器） */
  webdavLegadoGet: async () => {
    const r = await http.get<WebDavConfigInfo>("/webdav/legado");
    return r.data;
  },
  webdavLegadoSave: async (body: { enabled: boolean; directory: string }) => {
    const r = await http.put<{ ok: boolean } & WebDavConfigInfo>("/webdav/legado", body);
    return r.data;
  },
  webdavLegadoSync: async (direction: "both" | "pull" | "push") => {
    const r = await http.post<WebDavLegadoResult>("/webdav/legado/sync", {
      direction,
    });
    return r.data;
  },
  webdavLegadoImport: async () => {
    const r = await http.post<WebDavLegadoImportResult>("/webdav/legado/import");
    return r.data;
  },

  /* ------------------------------------------------------------ JS 引擎 */
  // eslint-disable-next-line no-console
  jsEngines: async () => {
    const r = await http.get<JsEngines>("/js/engines");
    return r.data;
  },

  /* ------------------------------------------------------------ media */
  mediaSources: async (kind?: string) => {
    const r = await http.get<{ items: MediaSource[] }>("/media/sources", {
      params: kind ? { kind } : {},
    });
    return r.data.items;
  },
  mediaImportSources: async (body: { data?: string; mediaKind?: string; url?: string }) => {
    const r = await http.post<MediaImportResult>("/media/sources/import", body);
    return r.data;
  },
  mediaDeleteSources: async (ids: number[]) => {
    const r = await http.post<{ deleted: number }>("/media/sources/delete", { ids });
    return r.data;
  },
  mediaToggleSource: async (id: number) => {
    const r = await http.post<{ enabled: boolean }>(`/media/sources/${id}/toggle`);
    return r.data;
  },
  mediaSetSourcesEnabled: async (ids: number[], enabled: boolean) => {
    const r = await http.post<{ updated: number; enabled: boolean }>(
      "/media/sources/batch-enabled",
      { ids, enabled },
    );
    return r.data;
  },
  mediaSetSourceKind: async (id: number, mediaKind: string) => {
    const r = await http.post<{ id: number; mediaKind: string }>(`/media/sources/${id}/kind`, {
      mediaKind,
    });
    return r.data;
  },
  mediaExportSources: async (ids?: number[]) => {
    const params = new URLSearchParams();
    (ids || []).forEach((id) => params.append("ids", String(id)));
    const qs = params.toString();
    const r = await http.get<object[]>(`/media/sources/export?${qs}`);
    return r.data as Record<string, unknown>[];
  },
  mediaCatalogSorts: async (sourceId: number) => {
    const r = await http.get<{ items: MediaSort[] }>("/media/catalog/sorts", {
      params: { sourceId },
    });
    return r.data.items;
  },
  mediaCatalogPage: async (sourceId: number, sort: MediaSort, page: number) => {
    const r = await http.get<MediaCatalogPageRes>("/media/catalog", {
      params: { sourceId, sortName: sort.name, sortUrl: sort.url, page },
    });
    return r.data;
  },
  mediaCatalogSearch: async (sourceId: number, keyword: string, page: number) => {
    const r = await http.get<MediaCatalogPageRes>("/media/catalog/search", {
      params: { sourceId, keyword, page },
    });
    return r.data;
  },
  mediaCatalogDetail: async (sourceId: number, itemKey: string, itemUrl: string) => {
    const r = await http.get<MediaCatalogItem>("/media/catalog/detail", {
      params: { sourceId, itemKey, itemUrl },
    });
    return r.data;
  },
  mediaOverview: async () => {
    const r = await http.get<MediaOverview>("/media/overview");
    return r.data;
  },
  mediaLibrary: async (opts?: { kind?: MediaKind | ""; sort?: string; order?: string }) => {
    const r = await http.get<{ items: MediaLibraryItem[] }>("/media/library", {
      params: {
        kind: opts?.kind || "",
        sort: opts?.sort || "added",
        order: opts?.order || "desc",
      },
    });
    return r.data.items;
  },
  mediaLibraryAdd: async (body: {
    sourceId: number;
    item: Record<string, unknown>;
    mediaKind?: string;
  }) => {
    const r = await http.post<{ id: number; existed: boolean }>("/media/library", body);
    return r.data;
  },
  mediaLibraryGet: async (id: number) => {
    const r = await http.get<MediaLibraryItem>(`/media/library/${id}`);
    return r.data;
  },
  mediaLibraryDelete: async (id: number) => {
    const r = await http.delete<{ deleted: number }>(`/media/library/${id}`);
    return r.data;
  },
  mediaLibraryRefresh: async (id: number) => {
    const r = await http.post<{ changed: boolean; units: number }>(`/media/library/${id}/refresh`);
    return r.data;
  },
  mediaLibraryUnits: async (id: number) => {
    const r = await http.get<{ items: MediaUnit[] }>(`/media/library/${id}/units`);
    return r.data.items;
  },
  mediaResolve: async (id: number, unitKey: string) => {
    const r = await http.post<MediaResolveResult>(
      `/media/library/${id}/units/${encodeURIComponent(unitKey)}/resolve`,
    );
    return r.data;
  },
  mediaProgressGet: async (id: number) => {
    const r = await http.get<{ progress: MediaProgressDto | null }>(
      `/media/library/${id}/progress`,
    );
    return r.data.progress;
  },
  mediaProgressPut: async (id: number, body: Partial<MediaProgressDto>) => {
    const r = await http.put<{ progress: MediaProgressDto }>(`/media/library/${id}/progress`, body);
    return r.data.progress;
  },
  mediaLegacyDoc: async (id: number, opts?: { itemKey?: string; itemUrl?: string }) => {
    const r = await http.post<MediaLegacyDoc>(`/media/library/${id}/legacy-document`, opts || {});
    return r.data;
  },
};

export function coverProxyUrl(url: string): string {
  const token = localStorage.getItem("viewer_token") ?? "";
  return `/api/books/cover?url=${encodeURIComponent(url)}&token=${encodeURIComponent(token)}`;
}
