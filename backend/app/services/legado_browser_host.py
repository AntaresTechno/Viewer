"""Viewer implementation of the rule engine's browser port."""

from dataclasses import replace

from ..legado_rule.net import StrResponse


class ViewerBrowserHost:
    def request_verification_code(self, image_url, *, source, base_url):
        from ..legado_rule.analyze_url import AnalyzeUrl
        from ..legado_rule.exceptions import RuleError
        from .rule_interaction import interaction

        scope = interaction.get()
        if scope is None or not scope.active():
            raise RuleError("图片验证码需要在有权限的前端操作中人工输入")
        if not self.enabled():
            raise RuleError("图片验证码需要启用 WebView 插件")
        from ..plugins.webview.service import WebViewError, service

        spec = AnalyzeUrl(image_url, base_url=base_url, source=source).spec()
        scope.waiting.set()
        try:
            return service.submit(
                service._verification_code(
                    scope, spec, str(source.get("bookSourceName") or "书源")
                )
            ).result()
        except WebViewError as exc:
            raise RuleError(str(exc)) from exc
        finally:
            scope.waiting.clear()

    def request_verification(
        self, url, title, *, source, html=None, wait=False, refetch=True
    ):
        from ..legado_rule.exceptions import RuleError

        # Background source rules cannot complete human verification. Keep this
        # an explicit host capability request rather than a successful no-op.
        raise RuleError("需要书源登录验证，请在书源登录入口完成验证: " + title)

    def enabled(self) -> bool:
        from ..plugins.registry import plugin_enabled

        return plugin_enabled("webview")

    def render_request(
        self, spec, timeout=None, *, html=None, content_web_js="", source_regex=""
    ):
        if not self.enabled():
            return StrResponse(
                spec.url, "", status=0, error="该 URL 需要启用 WebView 插件"
            )
        if source_regex or content_web_js or spec.web_view_delay_time:
            from .source_browser import render_webview

            return render_webview(
                spec.url,
                method=spec.method,
                headers=spec.headers,
                body=spec.body,
                html=html or "",
                js=spec.web_js or content_web_js,
                source_regex=source_regex,
                delay_time=spec.web_view_delay_time,
                cookie_jar=spec.cookie_jar,
                timeout=timeout * 1000 if timeout else None,
            )
        from ..plugins.webview.service import service

        return service.render_sync(spec, timeout, html=html)

    def render_inline(self, url, **options):
        source_key = options.pop("source_key", url)
        if not self.enabled():
            return StrResponse(url, "", status=0, error="该规则需要启用 WebView 插件")
        # DOM rule callbacks/sniffing require the BackstageWebView object bridge.
        extended = any(
            options.get(key)
            for key in (
                "rule_bridge",
                "source_regex",
                "override_url_regex",
                "delay_time",
                "cache_first",
            )
        )
        if extended:
            from .source_browser import render_webview

            return render_webview(url, **options)
        from ..legado_rule.analyze_url import AnalyzeUrl

        spec = replace(
            AnalyzeUrl(url or "https://legado.invalid/").spec(),
            web_view=True,
            web_js=options.get("js") or "",
            headers=options.get("headers") or {},
            cookie_jar=options.get("cookie_jar", True),
            source_key=source_key,
        )
        timeout = options.get("timeout")
        return self.render_request(
            spec, timeout / 1000 if timeout else None, html=options.get("html") or None
        )


def configure_legado_host():
    from ..legado_rule.browser_host import configure_browser_host

    configure_browser_host(ViewerBrowserHost())
