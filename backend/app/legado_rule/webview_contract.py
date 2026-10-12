"""BackstageWebView evaluation values shared by synchronous/async hosts."""

from .exceptions import RuleError

INITIAL_WAIT_MS = 1000
RETRY_WAIT_MS = 1000
MAX_EVALUATIONS = 32


def evaluation_request(code: str, remaining_ms: float) -> dict:
    if remaining_ms <= 0:
        raise RuleError("WebView JS 执行超时")
    return {
        "expression": code,
        "returnByValue": True,
        "awaitPromise": False,
        "timeout": remaining_ms,
    }


def evaluation_result(response: dict):
    if response.get("exceptionDetails"):
        detail = response["exceptionDetails"]
        message = detail.get("exception", {}).get("description") or detail.get(
            "text", "JS 执行失败"
        )
        raise RuleError(f"WebView JS 执行失败: {message}")
    return response.get("result", {}).get("value")
