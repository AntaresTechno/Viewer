# 配置参考

后端使用 Pydantic Settings。所有设置都可通过带 `VIEWER_` 前缀的环境变量覆盖；按仓库脚本从 `backend` 启动时，可将变量写入 `backend/.env`。

## 推荐的生产配置

```dotenv
VIEWER_SECRET_KEY=替换为长期固定的高强度随机值
VIEWER_FIRST_ADMIN_USERNAME=admin
VIEWER_FIRST_ADMIN_PASSWORD=替换为首次初始化密码
VIEWER_DATABASE_URL=sqlite+aiosqlite:///./data/viewer.db
VIEWER_TOKEN_EXPIRE_MINUTES=20160
VIEWER_REQUEST_TIMEOUT=15
VIEWER_JS_AJAX_TIMEOUT=45
```

`VIEWER_SECRET_KEY` 未设置时每次进程启动都会生成新值，因此已有 JWT 会全部失效。生产部署必须固定该值并限制 `.env` 的读取权限。

## 通用设置

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `VIEWER_APP_NAME` | `Viewer` | 应用名称 |
| `VIEWER_SECRET_KEY` | 每次启动随机生成 | JWT 签名密钥 |
| `VIEWER_TOKEN_ALGORITHM` | `HS256` | JWT 算法 |
| `VIEWER_TOKEN_EXPIRE_MINUTES` | `20160` | 登录令牌有效期，单位分钟 |
| `VIEWER_DATABASE_URL` | `backend/data/viewer.db` 对应的异步 SQLite URL | SQLAlchemy 异步数据库地址 |
| `VIEWER_FIRST_ADMIN_USERNAME` | `admin` | 空数据库的首个管理员用户名 |
| `VIEWER_FIRST_ADMIN_PASSWORD` | `view123456` | 空数据库的首个管理员密码 |
| `VIEWER_REQUEST_TIMEOUT` | `15` | 常规网络请求超时，单位秒 |
| `VIEWER_JS_AJAX_TIMEOUT` | `45` | 书源 JavaScript 网络桥超时，单位秒 |
| `VIEWER_DEFAULT_USER_AGENT` | Chrome 风格 UA | 远程书源请求默认 User-Agent |

## 书源浏览器

登录认证和规则 WebView 默认使用独立开源 Chromium，首次启动浏览器时自动从 Chromium 官方快照源下载，缓存于 `backend/data/chromium`。后续启动复用缓存，不调用本机 Chrome/Edge。默认 UA 保留实际浏览器版本与系统信息，并将 `HeadlessChrome` 标识改为普通 `Chrome`；书源显式设置的 WebView UA 仍优先。保存登录状态时同时保存浏览器 UA，供后续书源请求使用。

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `VIEWER_BROWSER_EXECUTABLE_PATH` | 空 | 指定已有浏览器程序；设置后跳过自动下载 |
| `VIEWER_BROWSER_DOWNLOAD_BASE_URL` | `https://storage.googleapis.com/chromium-browser-snapshots` | 官方 Chromium 构建源；可替换为具有相同目录结构的镜像 |
| `VIEWER_BROWSER_DOWNLOAD_TIMEOUT` | `600` | 首次下载超时，单位秒 |
| `VIEWER_BROWSER_REVISION` | 空 | 可选指定数字构建编号；缺失时报错，不回退其他缓存版本 |
| `VIEWER_BROWSER_LOGIN_HEADLESS` | `false` | 登录浏览器是否无窗口运行；仍可操作页面内浏览器画面 |
| `VIEWER_BROWSER_SESSION_MINUTES` | `15` | 登录会话有效期，单位分钟 |
| `VIEWER_BROWSER_RENDER_TIMEOUT` | `30` | 规则 WebView 页面渲染超时，单位秒 |
| `VIEWER_BROWSER_CDP_URL` | 空 | 使用已运行的认证浏览器 CDP 服务，跳过本地下载与启动 |
| `VIEWER_BROWSER_HEADLESS_CDP_URL` | 空 | 规则 WebView 使用的独立 CDP 服务 |
| `VIEWER_BROWSER_NOVNC_URL` | 空 | 已部署 noVNC 的认证桌面入口 |

自动下载支持 Windows x64/ARM64、macOS x64/ARM64 和 Linux x64。其他平台可指定浏览器路径或 CDP 服务。Linux 须预先安装 Chromium 运行库；无桌面环境时开启 `VIEWER_BROWSER_LOGIN_HEADLESS`。如需更新缓存版本，停止后端后移走 `backend/data/chromium`，下次打开浏览器将重新下载。

## 解析与并发

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `VIEWER_TOC_PAGE_LIMIT` | `40` | 目录连续翻页上限 |
| `VIEWER_CONTENT_PAGE_LIMIT` | `30` | 正文连续翻页上限 |
| `VIEWER_SEARCH_PER_SOURCE_LIMIT` | `20` | 每个书源的搜索结果上限 |
| `VIEWER_PARSER_CONCURRENCY` | `4` | 解析器多页并发上限 |
| `VIEWER_SEARCH_CONCURRENCY` | `6` | 单请求跨书源搜索并发数 |
| `VIEWER_SEARCH_GLOBAL_CONCURRENCY` | `12` | 全进程普通搜索并发上限；取消的同步线程退出前继续占用预算 |
| `VIEWER_PREFETCH_CONCURRENCY` | `3` | 阅读器正文预取并发数 |
| `VIEWER_LIBRARY_DOWNLOAD_CONCURRENCY` | `4` | 整书下载章节并发数 |
| `VIEWER_REPLACE_REGEX_TIMEOUT` | `5` | 单条净化正则超时，单位秒 |
| `VIEWER_IMAGE_CACHE_MB` | `300` | 图片磁盘缓存容量上限，单位 MiB |
| `VIEWER_MEDIA_ALLOW_PRIVATE` | `[]` | 媒体资源代理允许访问的私网 CIDR 列表；回环、链路本地和元数据地址始终禁止 |
| `VIEWER_MEDIA_TLS_INSECURE_HOSTS` | `[]` | 媒体代理跳过证书校验的精确主机名列表；默认全部校验，每次重定向独立判断 |

并发值过高会提高远端站点压力，也可能触发限流；优先逐项调整并观察日志。

媒体代理最多跟随 5 次重定向，每一跳都检查目标地址。只有确实需要兼容的媒体主机才应加入证书例外，例如 `VIEWER_MEDIA_TLS_INSECURE_HOSTS=["media.example.com"]`；该例外不会放行私网地址，也不会影响规则引擎的网络设置。

## WebView

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `VIEWER_WEBVIEW_TIMEOUT` | `45` | 单次渲染或打开页面的总超时，单位秒，至少 1 |
| `VIEWER_WEBVIEW_CONCURRENCY` | `3` | 同时进行的无头渲染数，至少 1 |
| `VIEWER_WEBVIEW_MAX_SESSIONS` | `4` | 同时打开的登录 / 验证会话数，至少 1 |
| `VIEWER_WEBVIEW_SESSION_TTL` | `600` | 会话无操作过期时间，单位秒，至少 30 |
| `VIEWER_WEBVIEW_RENDER_WAIT_MS` | `500` | 普通 WebView 请求在 DOM 就绪后等待页面脚本的时间，单位毫秒 |

插件复用书源浏览器的 `VIEWER_BROWSER_EXECUTABLE_PATH`、下载镜像和项目 Chromium 缓存，无需另外安装 Playwright 自带的浏览器。插件中的交互会话与普通渲染始终使用无头浏览器；上方 CDP 与可见窗口配置用于主线的独立登录浏览器及兼容渲染器。

MD3 的内容 `webJs`、`sourceRegex`、`webViewDelayTime` 和 `java.webViewGetSource` / `java.webViewGetOverrideUrl` 沿用主线的兼容渲染器及浏览器配置，保留完整匹配的资源嗅探、导航拦截与脚本等待语义。

## 定时刷新

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `VIEWER_DAILY_REFRESH_ENABLED` | `true` | 是否启动每日刷新任务 |
| `VIEWER_DAILY_REFRESH_HOUR` | `4` | 按服务器本地时间执行的小时，范围会收敛到 0–23 |
| `VIEWER_DAILY_REFRESH_CATCH_UP` | `true` | 当天尚未执行时，启动后补跑一次 |

任务会刷新书架目录与媒体库，并为开启自动备份的用户执行 WebDAV 备份。最后运行日期保存在数据库的 `app_kv` 表中。

## 列表配置

列表类型使用 JSON：

```dotenv
VIEWER_CORS_ORIGINS=["https://reader.example.com"]
```

Cookie 按公共后缀列表确定可注册域名，同域子域共享。跨域登录必须由书源使用 `cookie.setCookie` 等公开桥接口显式处理；引擎不再自动复制会话 Cookie。
