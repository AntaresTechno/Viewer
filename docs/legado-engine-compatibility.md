# Legado 引擎兼容性（2026-10-07）

2026-10-09 UI/UX 与新抽样更新：修复 `java.htmlFormat`，将 Jsoup 解析结果建模为 Document，并补齐共享 DOM 的节点创建、文本追加、移动及替换。重新采集 200 个原始书源，同批两次完整无代理检测；最终 18 个阅读样本链路通过，2 个正文通过但详情报错，仍有 9 个规则/执行错误。后端 677 项通过、1 项跳过，前端 53 项通过及构建通过；搜索、发现、验证码及真实详情目录已通过浏览器实操。契约边界、全部失败及证据见 [本轮报告](UIUX优化与yckceo200复测-2026-10-09.md)。下文旧轮次保留各自冻结结果。

2026-10-09 人工验证码更新：`java.getVerificationCode` 已接入 Chromium WebView 图片输入窗口，支持当前前端操作等待、原脚本恢复、Cookie 同步、取消和超时；后台抽检不会启动交互窗口。使用条件、隔离及边界见 [人工验证码说明](人工验证码Chromium交互-2026-10-09.md)。后端验证 673 项通过、1 项跳过，前端 53 项通过及构建通过；以下直连抽检保留修复该能力之前的冻结结果。

2026-10-09 直连复测更新：补齐省略终点的目录区间、Jsoup 1.16.2 `Parser.unescapeEntities`、Hutool `SymmetricCrypto`/`DES` 声明成员及 `SecretKey` 继承，规范化请求头值。使用新种子从 yckceo 官方镜像采集 200 个原始阅读书源，同批修复前后共 400 次检测均强制程序级直连；后端验证 667 项通过、1 项因缺少本地实源 fixture 跳过，已启用真实 Chromium。图片验证码人工输入和未声明的 Java 成员仍有缺口，线上可读数量不等于契约覆盖率。逐源结果、修复依据与未解决问题见 [直连抽检与修复报告](yckceo200直连复测与修复-2026-10-09.md)。

2026-10-09 继续完善：新增 RSA KeyFactory/Signature 与密钥规范、Android TextUtils 常用成员，以及共享 Jsoup DOM、嵌套选择器、节点类型传递和目录排序契约；修复时间毫秒与请求选项解析。`startBrowser/startBrowserAwait` 已接到显式宿主验证接口，默认宿主仍要求人工登录，尚未提供完整交互式验证窗口。同一批 200 个原始书源及 yckceo 10 源的最终复测、已实现 API 和剩余边界见 [兼容层完善报告](兼容层完善与200书源复测-2026-10-09.md)。下面历史测试结果不覆盖本次新增能力。

dev3 更新：Java 类调用已迁移到显式注册的 Python/QuickJS 桥，包含构造器和方法重载、会话对象句柄、数组引用及 Java 异常。无需 JVM，也不能加载任意 Java 类；已注册成员及实测边界见 [无 JVM 桥接报告](dev3无JVM桥接与书源实测-2026-10-09.md)。

基准是本仓库 `legado-with-MD3-main` 中的 AnalyzeRule、AnalyzeUrl、WebBook、JsExtensions 和 BackstageWebView 源码。Viewer 采用 Python、QuickJS、lxml/jsonpath-ng 与 Chromium，实现对应规则契约；没有运行原版 Android 引擎，也没有取得全量等价认证。

2026-10-09 更新：已移除站点降级适配和跨域会话复制，补齐 Java 原语、缓存、列表与 URL 对象契约，拆出显式浏览器宿主接口。当前实测结果、规范检查及未实现能力见 [最新审查报告](Legado兼容层审查与书源实测-2026-10-09.md)。下面保留 2026-10-07 的历史验证范围。

## 本次补齐

| 能力 | 对齐行为 | 验证 |
| --- | --- | --- |
| `@webjs:` | 载入原始页面；`window.result` 是前一阶段的 JSON 字符串；字符串、字符串列表、对象、对象列表分别恢复结果 | 四种规则 API、原始 DOM/前置结果分离、真实 Chromium |
| 浏览器对象桥 | 显式 `@webjs` 求值阶段注入同步 source/java/cache 方法；变量写入实际源状态；内存 result 按调用隔离 | DOM 与 source.put/get、java.getString 的往返 |
| 正文浏览器参数 | URL 启用 WebView 时使用 `ruleContent.webJs/sourceRegex`；URL `webJs` 优先；与 MD3 一样，正文后续分页使用其自身 URL 参数 | 参数优先级、普通 HTTP 源不强制启用浏览器 |
| 资源嗅探 | `webViewGetSource` 正则完整匹配请求 URL；`webViewGetOverrideUrl` 匹配导航；返回第一个命中地址 | 延迟 fetch、多个资源、导航中止、无匹配超时 |
| 浏览器时间行为 | 初始等待 1000 + delayTime 毫秒；null/undefined 重试但不重载；CPU 循环通过 CDP 执行超时终止 | 延迟 DOM、无限循环及下一次调用恢复 |
| URL 二进制请求 | 非空 type 优先使用 HTTP 字节并返回十六进制字符串，跳过浏览器与 bodyJs | 二进制优先级 |
| 请求重载 | ajax/connect/get/head/post 显式超时参数以毫秒传入、内部转换为秒；connect 支持 JSON 请求头 | 五类脚本调用及 URL 上下文 |
| 批量请求 | ajaxAll/ajaxTestAll 并发执行，保留输入顺序，支持 skipRateLimit；先在所属线程展开脚本 URL | 双请求 barrier、顺序、限速参数、jsLib URL |
| 字体对象 | queryTTF/queryBase64TTF 返回可调用 QueryTTF 外观；字形方法、映射 Map 和 replaceFont 对象参数可用 | 无系统字体依赖的最小 TTF 夹具 |
| 文件与字节数组 | getFile 的 exists/length/path 方法；readFile、strToBytes、hexDecodeToByteArray 与归档字节 API 恢复 JS 数组；字符集参数不丢失 | 文件、GBK 往返、字节值、路径边界 |
| 异步入口 | 小说副文/标题/净化、RSS URL/列表/正文、媒体结构化规则在工作线程运行 | 检查浏览器回调不处于 asyncio 事件循环；RSS 安全 HTML 边界保持 |
| HTML 段落边界 | `html/all` 集合输出按 Jsoup `Elements.outerHtml()` 以换行分隔元素，避免去广告正则跨段误删正文 | 紧凑 HTML、广告段过滤、听笔趣阁两章实测 |
| Jsoup 属性值 | 支持 `meta[property=og:description]` 等未加引号的冒号值及 URL 前缀值 | OG 元数据与 URL 前缀测试、刚够小说详情实测 |
| `###` 首匹配提取 | 先提取第一个正则匹配，再在匹配片段内替换；无匹配返回空串，非法正则/替换回退 replacement | 数字章节 ID、失败分支测试、看书小说正文实测 |

浏览器规则始终使用独立上下文，不借用用户认证浏览器或打开有头窗口。同步对象桥使用当前页面中由 Playwright 拦截的随机路径，没有新建对外监听服务。普通 Java webView 调用沿用源请求头、登录头与 Cookie 开关。

新增契约测试位于 `backend/tests/test_webview_rules.py`、`backend/tests/test_java_tool_objects.py`。其中真实浏览器测试通过 `VIEWER_TEST_BROWSER_PATH` 指定本地 Chromium，未配置时会跳过，不能把跳过视为验证成功。测试仅使用本地 HTTP/HTML、隔离状态和临时数据库。

2026-10-07 补齐及线上实测修复后验证：受影响的 26 个测试文件共 **335 项通过，无跳过**，包括上述两个新测试文件、规则/请求/变量/加密测试、RSS 与媒体适配、发现与登录及真实 Chromium 检查。该记录不是 MD3 原引擎执行的全量差分结果。

## 仍有边界

- QuickJS 的 Rhino 方言补偿与 JavaImporter/Packages 只覆盖已实现的对象，不能加载任意 Java/Android 类。复杂作用域、Java 正则、Jsoup、Jayway JSONPath 的全部边界尚未完成差分测试。
- startBrowser/startBrowserAwait 的完整交互式页面验证和 Android 页面跳转尚未自动接到脚本调用链。图片验证码输入已接入当前前端请求；后台任务仍不可等待人工输入。现有源认证浏览器仍由用户在登录界面显式打开。
- `cacheFirst` 参数可以传入，但独立浏览器上下文未提供 MD3 的持久 WebView HTTP 缓存。浏览器渲染、POST 请求指纹和 Android WebView 内核也不保证逐字节一致。
- 导航嗅探当前覆盖 Chromium 可路由的 HTTP(S) 请求，Android 自定义协议跳转尚未对齐。
- ajaxTestAll 返回可读取的响应对象，但原版所有网络异常分类码尚未逐项对齐；默认超时策略仍由 Viewer 配置决定。
- getFile 目前提供 exists/length/getPath/getAbsolutePath/toString，未暴露 java.io.File 的全部方法；RAR/7z 工具依赖可选库与外部解压程序。
- 主题/阅读配置和部分宿主交互仍是默认值或日志行为；购买动作、事件回调没有完整宿主流程。

线上抽测结果见 [书源详情、目录与正文实测](书源详情目录正文实测-2026-10-07.md)。后续兼容性判断仍应使用同一输入、同一模拟响应在两边执行的差分证据。接口数量、上述测试通过率与真实书源站点可用率是不同指标。
