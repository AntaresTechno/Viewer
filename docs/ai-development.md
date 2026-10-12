# AI 开发导航

本页提供任务定位和现行边界。先读仓库根目录 [AGENTS.md](../AGENTS.md)，再按任务选择下面的入口，
最后以实际代码和可执行测试核实行为。日期报告用于追溯证据，不能替代当前回归。

## 快速定位

| 任务 | 首先阅读的代码 | 契约文档 |
| --- | --- | --- |
| 启动、依赖、构建、诊断 | `viewer.py`、`backend/app/core/config.py`、依赖锁与前端 package.json | [安装](getting-started.md)、[配置](configuration.md)、[运维](operations.md) |
| 应用装配、生命周期 | `backend/app/main.py`、`backend/app/plugins/registry.py`、`availability.py` | [架构](architecture.md)、[插件](plugins.md) |
| 认证、用户、角色、权限 | `backend/app/core/deps.py`、`security.py`、`plugins/auth`、`users`、`roles`；`frontend/src/stores/auth.ts` | [API 与权限](api-and-permissions.md) |
| 搜索、章节、书架、下载 | `backend/app/plugins/books/plugin.py`；`services/search.py`、`chapter_state.py`、`toc_queue.py` | [来源与引擎](sources-and-engines.md)、[搜索流](api-and-permissions.md#渐进搜索) |
| 任务取消、缓存、网络复用 | `services/background.py`、`rule_work.py`、`content_cache.py`、`image_cache.py`、`http_clients.py`；`legado_rule/net.py` | [架构](architecture.md#任务与事务边界)、[迭代记录](efficiency-compatibility-2026-10-11.md) |
| URL、规则、JS/Java 兼容 | `backend/app/legado_rule`；先定位 AnalyzeUrl / AnalyzeRule / js_bridge / java_runtime | [引擎兼容性](legado-engine-compatibility.md) |
| 来源登录、人工验证、浏览器 | `services/rule_interaction.py`、`source_browser.py`、`legado_browser_host.py`；`plugins/webview`、`legado_rule/browser_host.py` | [引擎兼容性](legado-engine-compatibility.md)、[API 与权限](api-and-permissions.md) |
| 媒体解析、代理、播放 | `backend/app/plugins/media`；`frontend/src/composables/useMediaPlayback.ts`、`utils/mediaStream.ts` | [来源与引擎](sources-and-engines.md) |
| 小说、漫画阅读器 | `frontend/src/pages/ReaderPage.vue`、`pages/media/ComicReaderPage.vue`、`composables/useComicReader.ts`、`utils/reading.ts` | [阅读器](阅读器使用与验证.md) |
| 前端请求和竞态 | `frontend/src/api/client.ts`、`utils/sse.ts`、`composables/useRequestGate.ts`、`services/ruleInteraction.ts` | [代码约定](coding-conventions.md)、[API 与权限](api-and-permissions.md) |
| 主题、共享样式、管理界面 | `frontend/src/theme`、`styles`、`components/admin`、`services/adminNavigation.ts` | [主题说明](../frontend/src/theme/README.md) |
| RSS、WebDAV、系统协议 | `backend/app/plugins/rss`、`webdav`、`protocol_bridge`、`protocol_legado` | [协议](protocols.md)、[插件](plugins.md) |

表中 `services/` 指 `backend/app/services/`；Python 模块名及表内目录均以仓库根目录为基准。
按领域查找同名或相邻的 `backend/tests/test_*.py` 和 `frontend/tests/*.test.mjs`，不要只靠搜索网页判断项目实现。

## 编辑顺序

1. 查看 Git 状态及当前分支，保留已有未提交修改；本轮用户明确要求的分支优先。
2. 阅读领域入口、相关测试和契约文档，确认共享状态、权限及调用方。
3. 在既有边界内实施最小完整改动。异步入口、后台任务与线程必须明确各自的资源所有权。
4. 执行格式检查、针对性回归和必要的构建；广泛修改时运行隔离全量测试。
5. 更新相应现行文档，记录实测条件和限制，检查差异后按用户要求提交。

## 不可混淆的状态

| 状态 | 当前约定 |
| --- | --- |
| 来源登录、持久 Cookie、在线缓存 | 服务器共享；临时 Cookie 只属于单次请求及重定向链 |
| 书架、阅读/播放进度 | 通过用户归属隔离 |
| 章节 variableMap / 标题 | 章节服务写回数据库，后台使用独立会话和独立上下文 |
| 内存抓取、预取 | 按事件循环隔离；共享任务不会因一个等待者取消而终止 |
| 搜索流结果 | 逐源完成可先展示；最终按原来源顺序聚合并截取最多 200 条 |
| 排队与同步工作 | 取消停止排队及后续请求；同步线程退出前继续占并发预算 |
| 插件启停 | 同时涉及 API、UI、后台可用性；新安装路由仍需重启装配 |
| 原始回放证据 | 原样保存规则/响应/哈希；只在确认上游契约差异后修通用引擎 |

## 工具和验收入口

依赖准备、格式修复/检查、单元测试和构建命令统一记录在[代码约定](coding-conventions.md#验证命令)，
不要在 AI 文档复制另一套会漂移的命令。CI 在 `.github/workflows/validation.yml` 中执行格式和回归检查。

`backend/scripts/pytest_isolated.py` 隔离来源状态；`replay_compatibility.py` 禁止 HTTP 并回放冻结输入；
`frontend/tests/run_browser_regressions.py` 使用独立 Vite、本地 SSE/Range 服务和模拟 API。
真实 Chromium 使用 `VIEWER_TEST_BROWSER_PATH`，WebView 集成使用 `VIEWER_TEST_WEBVIEW=1`，
线上来源使用 `VIEWER_TEST_LIVE_SOURCES=1`。缺少环境时明确标记跳过，不写成通过。

## 资料边界

- `docs/*.md` 描述现行实现；`docs/*日期*.json` 和交付记录只描述对应实测。
- `backend/tests/fixtures/compatibility-replay.json` 是冻结最小回归输入，不等同线上失败页面归档或 Android 差分验收。
- `legado-with-MD3-main/`、`reader-dev-legacy/` 是忽略的本地上游参考，干净克隆可能不存在。
  不新增对它们、个人绝对路径、私有书源快照的生产依赖。
- `backend/data/`、`.env`、`.cache/`、`.pnpm-store/`、`.tmp*/`、构建输出均属运行或本机数据，不提交。
- 本轮格式化覆盖项目 Python 和前端源码/测试/配置。规则桥接中内嵌或独立的兼容运行时 JS、原始夹具和历史证据
  保留各自契约，不由前端格式脚本批量改写。
