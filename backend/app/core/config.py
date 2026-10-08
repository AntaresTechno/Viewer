"""Application settings."""
from __future__ import annotations

import secrets
from pathlib import Path

from pydantic_settings import BaseSettings
from pydantic import Field

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent


class Settings(BaseSettings):
    app_name: str = "Viewer"
    secret_key: str = secrets.token_hex(32)
    token_algorithm: str = "HS256"
    token_expire_minutes: int = 60 * 24 * 14  # 14 days
    database_url: str = f"sqlite+aiosqlite:///{BACKEND_DIR / 'data' / 'viewer.db'}"
    first_admin_username: str = "admin"
    first_admin_password: str = "view123456"
    cors_origins: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3080",
        "http://127.0.0.1:3080",
    ]
    request_timeout: float = 15.0
    webview_timeout: float = Field(default=45.0, ge=1, allow_inf_nan=False)
    webview_concurrency: int = Field(default=3, ge=1)
    webview_max_sessions: int = Field(default=4, ge=1)
    webview_session_ttl: float = Field(default=600.0, ge=30, allow_inf_nan=False)
    webview_render_wait_ms: int = Field(default=500, ge=0)
    browser_cdp_url: str = ""
    browser_novnc_url: str = ""
    browser_headless_cdp_url: str = ""
    browser_executable_path: str = ""
    browser_download_base_url: str = "https://storage.googleapis.com/chromium-browser-snapshots"
    browser_download_timeout: float = 600.0
    browser_login_headless: bool = False
    browser_session_minutes: int = 15
    browser_render_timeout: float = 30.0
    # JS 层 java.ajax / java.connect 的请求超时（秒）。legado 的 ajax 没有
    # 超时（阻塞直到响应），书源的登录/签名/预热端点往往很慢（番茄书源发现页
    # 的 sg.91loli.cc/api/sign 在默认 15s 请求超时内读不到响应而报
    # "The read operation timed out"），因此 JS 桥内请求给一个更宽的独立默认。
    js_ajax_timeout: float = 45.0
    default_user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    )
    toc_page_limit: int = 40          # nextTocUrl 最大翻页次数
    content_page_limit: int = 30      # nextContentUrl 最大翻页次数
    search_per_source_limit: int = 20
    image_cache_mb: int = 300         # 图片磁盘缓存上限（LRU 逐出）
    media_allow_private: list[str] = []  # 媒体代理允许的私网 CIDR，默认禁止
    media_tls_insecure_hosts: list[str] = []  # 仅这些媒体主机跳过 TLS 证书校验
    replace_regex_timeout: float = 5.0  # 单条净化规则正则执行超时

    # ---- 跨域单点登录会话镜像 ----
    # 某些账号体系把同一个会话 Cookie（默认 key: sessionid）同时下发到多个域名
    # （如「番茄/头条系」的 fanqienovel.com 与 snssdk.com）。此处用「域名分组」
    # 声明：写任一组成员域名的 sessionid 时自动镜像到组内兄弟域名，一份登录态
    # 全局可用。可再加分组覆盖其它同源的跨域 SSO；清空（[]）即关闭该行为。
    # 书源还可通过 extra.sessionSsoGroup 对该源单独覆盖/关闭。
    session_sso_groups: list[list[str]] = [
        ["snssdk.com", "fanqienovel.com"],
    ]

    # ---- 并发控制（"可调线程"） ----
    parser_concurrency: int = 4        # 解析器目录/正文多页并行的最大并发请求数
    search_concurrency: int = 6        # 跨源搜索同时请求的书源数
    prefetch_concurrency: int = 3      # 阅读器内容预取的最大并发请求数
    library_download_concurrency: int = 4  # 整本预下载的最大并发章节数

    # ---- 每日自动更新（拉取书架全部书籍的最新目录） ----
    daily_refresh_enabled: bool = True
    daily_refresh_hour: int = 4        # 每天几点运行（服务器本地时间）
    # 重启后若当天还没跑过，则补跑一次（默认开）
    daily_refresh_catch_up: bool = True

    model_config = {"env_prefix": "VIEWER_", "env_file": ".env", "extra": "ignore"}


settings = Settings()
DATA_DIR = BACKEND_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)
