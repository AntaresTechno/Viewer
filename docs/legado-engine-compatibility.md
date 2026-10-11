# Legado 引擎兼容性

基准是本仓库 `legado-with-MD3-main` 中的 AnalyzeRule、AnalyzeUrl、WebBook、JsExtensions 和 BackstageWebView 源码。Viewer 采用 Python、QuickJS、lxml/jsonpath-ng 与 Chromium，实现对应规则契约；没有运行原版 Android 引擎，也没有取得全量等价认证。

Java 类调用由 Python/QuickJS 显式注册桥分派，支持构造器、方法重载、会话对象句柄、数组引用与 Java 异常。Jsoup 共享 DOM 支持节点创建、文本追加、移动与替换；密码和密钥工具包含已注册的 RSA、Hutool 与对称加密成员。

`java.getVerificationCode` 可在当前前端请求中等待验证码输入并恢复脚本，支持取消和超时；后台抽检不会等待人工交互。

## 已实现契约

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

## 仍有边界

- QuickJS 的 Rhino 方言补偿与 JavaImporter/Packages 只覆盖已实现的对象，不能加载任意 Java/Android 类。复杂作用域、Java 正则、Jsoup、Jayway JSONPath 的全部边界尚未完成差分测试。
- startBrowser/startBrowserAwait 的完整交互式页面验证和 Android 页面跳转尚未自动接到脚本调用链。图片验证码输入已接入当前前端请求；后台任务仍不可等待人工输入。现有源认证浏览器仍由用户在登录界面显式打开。
- `cacheFirst` 参数可以传入，但独立浏览器上下文未提供 MD3 的持久 WebView HTTP 缓存。浏览器渲染、POST 请求指纹和 Android WebView 内核也不保证逐字节一致。
- 导航嗅探当前覆盖 Chromium 可路由的 HTTP(S) 请求，Android 自定义协议跳转尚未对齐。
- ajaxTestAll 返回可读取的响应对象，但原版所有网络异常分类码尚未逐项对齐；默认超时策略仍由 Viewer 配置决定。
- getFile 目前提供 exists/length/getPath/getAbsolutePath/toString，未暴露 java.io.File 的全部方法；RAR/7z 工具依赖可选库与外部解压程序。
- 主题/阅读配置和部分宿主交互仍是默认值或日志行为；购买动作、事件回调没有完整宿主流程。

兼容性判断应使用相同输入与模拟响应进行差分测试；历史线上检测保留为 JSON 记录，不能作为当前站点可用性的保证。
