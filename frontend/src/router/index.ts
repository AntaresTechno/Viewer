import { createRouter, createWebHistory } from "vue-router";
import { useAuth } from "@/stores/auth";
import { routePluginAvailable } from "@/services/pluginAvailability";
import { adminHome } from "@/services/adminNavigation";

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: "/login", component: () => import("@/pages/LoginPage.vue") },
    { path: "/register", component: () => import("@/pages/RegisterPage.vue") },
    {
      path: "/",
      component: () => import("@/layouts/AppShell.vue"),
      children: [
        // 打开网站默认进书架；「首页」是侧栏里的独立选项卡 /home
        { path: "", redirect: "/shelf" },
        { path: "home", component: () => import("@/pages/HomePage.vue") },
        { path: "shelf", component: () => import("@/pages/ShelfPage.vue") },
        { path: "rss", component: () => import("@/pages/RssPage.vue"), meta: { plugin: "rss" } },
        {
          path: "search",
          component: () => import("@/pages/SearchPage.vue"),
          meta: { title: "搜索" },
        },
        {
          path: "explore",
          component: () => import("@/pages/ExplorePage.vue"),
          meta: { title: "发现" },
        },
        { path: "library", component: () => import("@/pages/LocalLibraryPage.vue") },
        {
          path: "/protocol",
          meta: { plugin: "protocol_bridge" },
          component: () => import("@/pages/ProtocolPage.vue"),
        },
        {
          path: "/protocol/:scheme/:host/:action",
          meta: { plugin: "protocol_bridge" },
          component: () => import("@/pages/ProtocolPage.vue"),
        },
        {
          path: "book/:bookUrl",
          component: () => import("@/pages/BookPage.vue"),
          props: true,
        },
        {
          // 详情页短链：由 book_refs 缓存档案直接渲染（不再拼超长 query）
          path: "book/ref/:refId",
          component: () => import("@/pages/BookPage.vue"),
          props: true,
        },
        {
          path: "replace",
          component: () => import("@/pages/ReplaceRulesPage.vue"),
        },
        {
          // 正文净化插件：规则包 / 缓存 / 测试
          path: "purify",
          meta: { plugin: "content_purify" },
          component: () => import("@/pages/PurifyPage.vue"),
        },
        {
          // WebDAV 备份插件：配置 / 备份 / 恢复
          path: "webdav",
          meta: { plugin: "webdav" },
          component: () => import("@/pages/WebDavPage.vue"),
        },
        { path: "me", component: () => import("@/pages/MePage.vue") },
        {
          path: "admin",
          meta: { title: "管理概览", permission: "dashboard.read" },
          component: () => import("@/pages/admin/DashboardPage.vue"),
        },
        {
          path: "admin/users",
          meta: { title: "用户管理", permission: "users.read" },
          component: () => import("@/pages/admin/UsersPage.vue"),
        },
        {
          path: "admin/roles",
          meta: { title: "权限组", permission: "roles.read" },
          component: () => import("@/pages/admin/RolesPage.vue"),
        },
        {
          path: "admin/plugins",
          meta: { title: "组件管理", superuser: true },
          component: () => import("@/pages/admin/PluginsPage.vue"),
        },
        {
          path: "admin/plugins/:name",
          meta: { pluginUi: true, superuser: true, title: "组件详情" },
          component: () => import("@/pages/admin/PluginUiPage.vue"),
          props: true,
        },
        {
          path: "admin/sources",
          meta: { title: "书源管理", permission: "books.sources.manage" },
          component: () => import("@/pages/admin/SourcesPage.vue"),
        },
        {
          path: "admin/rss-sources",
          meta: { plugin: "rss", permission: "rss.manage", title: "订阅源管理" },
          component: () => import("@/pages/admin/RssSourcesPage.vue"),
        },
        {
          path: "admin/media-sources",
          meta: { plugin: "media", permission: "media.sources.manage", title: "媒体源管理" },
          component: () => import("@/pages/admin/MediaSourcesPage.vue"),
        },
        // ---- 媒体库 ----------------------------------------------------
        {
          path: "media",
          meta: { plugin: "media" },
          component: () => import("@/pages/media/MediaOverviewPage.vue"),
        },
        {
          path: "media/:kind",
          meta: { plugin: "media" },
          component: () => import("@/pages/media/MediaLibraryPage.vue"),
          props: true,
        },
        {
          path: "media/discover",
          redirect: (to) => ({ path: "/explore", query: { ...to.query, tab: "media" } }),
        },
        {
          path: "media/detail/:id",
          meta: { plugin: "media" },
          component: () => import("@/pages/media/MediaDetailPage.vue"),
          props: true,
        },
        {
          path: "media/play/:id",
          meta: { plugin: "media" },
          component: () => import("@/pages/media/MediaPlayerPage.vue"),
          props: true,
        },
      ],
    },
    {
      path: "/media/comic-read/:id",
      meta: { plugin: "media" },
      component: () => import("@/pages/media/ComicReaderPage.vue"),
      props: true,
    },
    {
      // 阅读器独立页：不套 AppShell，沉浸式全屏
      path: "/reader",
      component: () => import("@/pages/ReaderPage.vue"),
    },
    { path: "/:pathMatch(.*)*", redirect: "/" },
  ],
});

router.beforeEach(async (to) => {
  const auth = useAuth();
  const openPaths = ["/login", "/register"];
  if (!auth.isLoggedIn && !openPaths.includes(to.path)) {
    return { path: "/login", query: to.fullPath !== "/" ? { next: to.fullPath } : {} };
  }
  if (auth.isLoggedIn && openPaths.includes(to.path)) return "/";
  if (auth.isLoggedIn) {
    await auth.refreshCapabilities();
    if (to.path === "/admin" || to.path.startsWith("/admin/")) {
      await auth.refreshMe();
      if (
        (to.meta.superuser && !auth.isSuperuser) ||
        (typeof to.meta.permission === "string" && !auth.can(to.meta.permission))
      ) {
        const fallback = adminHome((key) => auth.can(key), auth.isSuperuser);
        return fallback && fallback !== to.path ? fallback : "/me";
      }
    }
    if (!routePluginAvailable(to.meta, to.params.name))
      return to.meta.pluginUi ? "/admin/plugins" : "/shelf";
  }
});

router.afterEach((to, _from, failure) => {
  if (!failure) document.title = `${to.meta.title || "阅读"} · Viewer`;
});

export default router;
